"""``Judge`` and ``JudgePool``: one versioned German prompt in, one validated verdict out."""

import os
import re
from collections.abc import Mapping

from pruefstand.core.errors import ConfigError, JudgeInputTruncated
from pruefstand.core.models.judge import JudgeTask, JudgeVerdict
from pruefstand.core.models.llm import LLMRequest, LLMRole, Message
from pruefstand.core.models.run import is_tier2
from pruefstand.core.settings import PruefstandSettings
from pruefstand.judges.escaping import make_nonce, wrap
from pruefstand.judges.exact_tokens import ExactCounter, is_cut, load_counter
from pruefstand.judges.output import normalise, output_model, output_schema, spec_of
from pruefstand.judges.tokens import cut_signature, estimate_tokens, input_cap, judge_window
from pruefstand.llm.client import LLMClient
from pruefstand.llm.prompts import PromptRegistry

_UNSET = object()
JUDGE_MAX_TOKENS = (
    384  # = the catalogue num_predict of the judge; Ollama applies the catalogue value
)


def _nonce_key(given: bytes | None) -> bytes:
    if given is None:
        secret = PruefstandSettings().nonce_key
        given = secret.get_secret_value().encode("utf-8") if secret else b""
        if not given:
            msg = "PRUEFSTAND_NONCE_KEY is not set (HMAC key of the judge-prompt nonces)"
            raise ConfigError(msg)
        _require_strong(given)
    if not given:
        msg = "the judge nonce key is empty"
        raise ConfigError(msg)
    return given


CI_NONCE_KEY = "tier1-hosted-ci-nonce"
"""The fixed, public key of the hosted tier-1 job (informational judge); never valid in tier 2."""
_STRONG = re.compile(r"[0-9a-fA-F]{32,}")


def _require_strong(key: bytes) -> None:
    """In tier 2 (``a40``, ``vast``) the key must be 32+ hex chars and not the CI value."""
    if not is_tier2(os.environ.get("PRUEFSTAND_STACK", "")):
        return
    text = key.decode("utf-8", errors="replace")
    if text == CI_NONCE_KEY or _STRONG.fullmatch(text) is None:
        msg = "PRUEFSTAND_NONCE_KEY is weak or public: tier 2 needs 32+ hex chars (rand -hex 32)"
        raise ConfigError(msg)


class Judge:
    """One judge model behind a versioned prompt registry.

    Args:
        llm: The client of the judge's provider (policy, cache, retries, budget).
        model: The catalogue id (``ollama/<tag>``) or provider id of the judge; it is the
            ``judge_model`` of every verdict. A fallback answer (``LLMResponse.fallback``) reports
            ``resp.model`` instead: the provider-qualified id of the configured fallback model
            (``cfg.llm.fallback_judge``), for example ``github/openai/gpt-4.1-mini``.
        registry: Where the judge prompts are loaded from (``judges/prompts``).
        nonce_key: HMAC key of the block nonces; default ``PRUEFSTAND_NONCE_KEY``.

    Raises:
        ConfigError: No (or an empty) nonce key.
    """

    def __init__(
        self,
        llm: LLMClient,
        model: str,
        registry: PromptRegistry,
        *,
        nonce_key: bytes | None = None,
    ) -> None:
        self._llm = llm
        self._model = model
        self._registry = registry
        self._key = _nonce_key(nonce_key)
        self._cap: int | None = None  # read from the catalogue when first needed (D520)
        self._exact: ExactCounter | object | None = _UNSET

    @property
    def model(self) -> str:
        """The judge's model id."""
        return self._model

    @property
    def input_cap(self) -> int:
        """Largest rendered prompt in (estimated) tokens: context window minus 1 024 (X3.9)."""
        if self._cap is None:
            self._cap = input_cap(self._model)
        return self._cap

    def _check_not_cut(
        self, reported: int, messages: tuple[Message, ...], *, fallback: bool = False
    ) -> None:
        """Raise ``JudgeInputTruncated`` when the provider cut the prompt (two independent signs).

        Ollama cuts a prompt that does not fit ``num_ctx - num_predict`` without a word. (1) A
        report at or above the window means the provider saw more than fits. (2) A cut prompt is
        reported as about ``num_ctx / 2`` (the measured signature, ``cut_signature``), far below
        the window, so the first sign alone misses it. The local estimate is the pre-call guard;
        it is a heuristic, so these two signs are the backstop. A genuine prompt whose reported
        count is in the band is read as cut (candidate-side, worst-filled): a 17-token band,
        accepted and documented (D962). (3) With the exact tokenizer (``exact_tokens``), a report
        below 0.8 x the exact count of the prompt, less the fixed prefix a prompt cache may serve
        (D1010), is a cut as well; an exact count at or above the window is a cut by itself.
        Sign (3) is skipped for an answer of the fallback judge (another tokenizer).
        """
        window = judge_window(self._model)
        if window is not None and reported >= window:
            msg = f"the provider reported {reported} prompt tokens, the window leaves {window}"
            raise JudgeInputTruncated(msg, transient=False)
        band = cut_signature(self._model)
        if band is not None and band[0] <= reported <= band[1]:
            msg = (
                f"the provider reported {reported} prompt tokens, the signature of a cut prompt "
                f"(num_ctx / 2 = {band[0]}); the input did not fit"
            )
            raise JudgeInputTruncated(msg, transient=False)
        counter = None if fallback else self._counter()  # a fallback answers with another tokenizer
        if counter is not None:
            exact = counter.prompt(messages)
            prefix = counter.fixed_prefix(messages)
            if window is not None and is_cut(reported, exact, prefix, window):
                msg = (
                    f"the provider reported {reported} prompt tokens for a prompt of {exact} "
                    f"(exact count, {prefix} of them a cacheable prefix): the input was cut"
                )
                raise JudgeInputTruncated(msg, transient=False)

    @property
    def exact_available(self) -> bool:
        """Whether the judge's exact tokenizer is installed (sign (3) of ``_check_not_cut``)."""
        return self._counter() is not None

    def _counter(self) -> ExactCounter | None:
        if self._exact is _UNSET:
            self._exact = load_counter(self._model)
        return self._exact if isinstance(self._exact, ExactCounter) else None

    def prompt_tokens(self, task: JudgeTask) -> int:
        """Estimate the tokens of the prompt ``score`` would send for ``task``.

        Raises:
            ConfigError: Unknown metric or inputs that do not fit the prompt.
            PromptError: The prompt file is missing or malformed.
        """
        return sum(estimate_tokens(m.content) for m in self._render(task))

    def _render(self, task: JudgeTask) -> tuple[Message, ...]:
        spec = spec_of(task.metric)
        if set(task.inputs) != set(spec.variables):
            msg = f"{task.metric}: inputs {sorted(task.inputs)} must be {sorted(spec.variables)}"
            raise ConfigError(msg)
        if task.prompt_id != spec.prompt_id:
            msg = f"{task.metric}: prompt_id '{task.prompt_id}' must be '{spec.prompt_id}'"
            raise ConfigError(msg)
        template = self._registry.get(task.prompt_id, task.prompt_version)
        nonce = make_nonce(self._key, task.prompt_id, task.inputs)
        blocks = {name: wrap(name, text, nonce) for name, text in task.inputs.items()}
        return tuple(template.render(**blocks))

    async def score(self, task: JudgeTask) -> JudgeVerdict:
        """Render the prompt with nonce-wrapped inputs, ask the model and normalise the score.

        Args:
            task: Metric, prompt id and version, and the raw inputs.

        Returns:
            The verdict: normalised ``score``, ``reason``, ``raw_score``, ``judge_model`` and
            whether the answer came from the cache.

        Raises:
            ConfigError: Unknown metric, a prompt id that is not the metric's, or inputs that do not
                fit the prompt (no call is made).
            PromptError: The prompt file is missing or malformed.
            JudgeInputTruncated: The rendered prompt is over the input cap (no call is made; the
                metrics truncate before they ask), or the provider reported a cut prompt.
            LLMError: The answer is invalid or out of range after one repair.
            PolicyViolation: The provider policy refuses the call.
            QuotaExhausted: The free quota is used up and there is no fallback.
            BudgetExceeded: The call pushed the budget over a limit.
        """
        messages = self._render(task)
        if sum(estimate_tokens(m.content) for m in messages) > self.input_cap:
            msg = f"{task.metric}: the prompt is over the input cap of {self.input_cap} tokens"
            raise JudgeInputTruncated(msg, transient=False)  # candidate-side, like a cut input
        request = LLMRequest(
            role=LLMRole.JUDGE,
            model=self._model,
            messages=messages,
            temperature=0.0,
            max_tokens=JUDGE_MAX_TOKENS,
            prompt_id=task.prompt_id,
            prompt_version=task.prompt_version,
            response_format="json",
            json_schema=output_schema(task.metric),
        )
        out, resp = await self._llm.complete_json_meta(request, output_model(task.metric))
        self._check_not_cut(resp.usage.prompt_tokens, messages, fallback=resp.fallback)
        return JudgeVerdict(
            score=normalise(task.metric, out.score),
            reason=out.reason,
            raw_score=out.score,
            judge_model=resp.model if resp.fallback else self._model,
            cached=resp.cached,
        )


class JudgePool:
    """The judges of a run by metric; satisfies ``core.protocols.JudgePoolLike``.

    Args:
        judges: Judge by metric name, plus the default judge under the key ``default``.
        default: The key in ``judges`` of the judge that serves every metric without its own.

    Raises:
        ConfigError: ``default`` is not a key of ``judges``.
    """

    def __init__(self, judges: Mapping[str, Judge], default: str) -> None:
        if default not in judges:
            msg = f"default judge '{default}' is not in the pool ({sorted(judges)})"
            raise ConfigError(msg)
        self._judges = dict(judges)
        self._default = default

    def for_metric(self, metric: str) -> Judge:
        """Return the judge of ``metric``, else the default judge."""
        return self._judges.get(metric, self._judges[self._default])
