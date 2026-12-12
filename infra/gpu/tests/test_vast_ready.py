"""Ready check of a new instance (ADR-0022 items 5/8, D1504, D1506, D1512): no network."""

from typing import Any

import gpu_catalogue as cat
import pytest
from vast.ready import (
    AnonymousAccessError,
    DigestMismatchError,
    JudgeDigestError,
    ReadyError,
    ServeSet,
    StoppingError,
    TunnelHttpError,
    check_auth,
    check_digests,
    check_placement,
    models_present,
    preload,
    pull_all,
)

GEN = "hf.co/unsloth/Qwen3.8-27B-GGUF:UD-Q4_K_M"
SERVE = ServeSet(generator=GEN, judge="gemma3:12b", embed="bge-m3")


def _digest(tag: str) -> str:
    return str(cat.by_tag(tag)["digest"])


class Ollama:
    """Scripted Ollama replies; records each call."""

    def __init__(self, replies: dict[tuple[str, str], list[tuple[int, Any]]]) -> None:
        self.replies = replies
        self.calls: list[tuple[str, str, Any]] = []

    def __call__(self, method: str, path: str, body: Any) -> tuple[int, Any]:
        self.calls.append((method, path, body))
        queue = self.replies[(method, path)]
        return queue.pop(0) if len(queue) > 1 else queue[0]


def _tags(*tags: str, judge_digest: str | None = None) -> dict[str, Any]:
    models = []
    for tag in tags:
        digest = judge_digest if tag == "gemma3:12b" and judge_digest else _digest(tag)
        models.append({"name": cat.normalise(tag), "digest": digest})
    return {"models": models}


def test_auth_needs_the_bearer_to_pass_and_no_token_to_fail() -> None:
    authed = Ollama({("GET", "/api/version"): [(200, {"version": "0.13.0"})]})
    anon = Ollama({("GET", "/api/version"): [(401, None)]})
    check_auth(authed, anon)
    with pytest.raises(AnonymousAccessError, match="ready:auth-anon: served without a token"):
        check_auth(authed, Ollama({("GET", "/api/version"): [(200, {"version": "x"})]}))
    with pytest.raises(ReadyError, match="ready:auth: HTTP 401"):
        check_auth(Ollama({("GET", "/api/version"): [(401, None)]}), anon)


def test_pull_repeats_through_tunnel_timeouts_until_listed() -> None:
    ollama = Ollama(
        {
            ("GET", "/api/tags"): [
                (200, _tags()),
                (200, _tags()),
                (200, _tags(GEN)),
                (200, _tags(GEN)),
                (200, _tags(GEN, "gemma3:12b")),
                (200, _tags(GEN, "gemma3:12b")),
                (200, _tags(GEN, "gemma3:12b", "bge-m3")),
            ],
            ("POST", "/api/pull"): [(524, None), (200, {"status": "success"})],
        }
    )
    pull_all(ollama, SERVE, attempts=5)
    pulled = [c[2]["model"] for c in ollama.calls if c[1] == "/api/pull"]
    assert pulled[:2] == [GEN, GEN]
    assert set(pulled) == {GEN, "gemma3:12b", "bge-m3"}
    assert all(c[2]["stream"] is False for c in ollama.calls if c[1] == "/api/pull")


def test_pull_gives_up_after_the_attempts() -> None:
    ollama = Ollama({("GET", "/api/tags"): [(200, _tags())], ("POST", "/api/pull"): [(524, None)]})
    with pytest.raises(ReadyError, match="pull"):
        pull_all(ollama, SERVE, attempts=3)


def test_a_stop_ends_the_pull_between_attempts() -> None:
    ollama = Ollama({("GET", "/api/tags"): [(200, _tags())], ("POST", "/api/pull"): [(524, None)]})
    answers = iter([False, True])
    with pytest.raises(StoppingError, match="stopping"):
        pull_all(ollama, SERVE, attempts=40, stopping=lambda: next(answers))
    assert sum(c[1] == "/api/pull" for c in ollama.calls) == 1


def test_digests_match_the_catalogue() -> None:
    check_digests(
        Ollama({("GET", "/api/tags"): [(200, _tags(GEN, "gemma3:12b", "bge-m3"))]}), SERVE
    )


def test_a_different_judge_digest_stops_everything() -> None:
    tags = _tags(GEN, "gemma3:12b", "bge-m3", judge_digest="0" * 64)
    with pytest.raises(JudgeDigestError, match="STOP"):
        check_digests(Ollama({("GET", "/api/tags"): [(200, tags)]}), SERVE)


def test_a_different_generator_digest_is_refused() -> None:
    tags = _tags("gemma3:12b", "bge-m3")
    tags["models"].append({"name": GEN, "digest": "1" * 64})
    with pytest.raises(DigestMismatchError, match="digest") as err:  # BREAKER, never a retry
        check_digests(Ollama({("GET", "/api/tags"): [(200, tags)]}), SERVE)
    assert not isinstance(err.value, JudgeDigestError)


def test_preload_order_is_generator_then_judge_then_embed() -> None:
    ollama = Ollama(
        {("POST", "/api/generate"): [(200, {"done": True})], ("POST", "/api/embed"): [(200, {})]}
    )
    preload(ollama, SERVE)
    assert [(c[1], c[2]["model"]) for c in ollama.calls] == [
        ("/api/generate", GEN),
        ("/api/generate", "gemma3:12b"),
        ("/api/embed", "bge-m3"),
    ]
    assert ollama.calls[0][2]["options"]["num_ctx"] == 8192


def _ps(*rows: tuple[str, int, int]) -> dict[str, Any]:
    return {"models": [{"name": cat.normalise(t), "size": s, "size_vram": v} for t, s, v in rows]}


def test_placement_needs_all_three_fully_on_gpu() -> None:
    full = _ps((GEN, 20, 20), ("gemma3:12b", 10, 10), ("bge-m3", 2, 2))
    check_placement(Ollama({("GET", "/api/ps"): [(200, full)]}), SERVE)
    partial = _ps((GEN, 20, 18), ("gemma3:12b", 10, 10), ("bge-m3", 2, 2))
    with pytest.raises(ReadyError, match="not fully on the GPU"):
        check_placement(Ollama({("GET", "/api/ps"): [(200, partial)]}), SERVE)
    missing = _ps((GEN, 20, 20), ("gemma3:12b", 10, 10))
    with pytest.raises(ReadyError, match="not loaded: bge-m3"):
        check_placement(Ollama({("GET", "/api/ps"): [(200, missing)]}), SERVE)


def test_the_serve_set_must_have_the_right_roles() -> None:
    with pytest.raises(ReadyError, match="role"):
        ServeSet(generator="gemma3:12b", judge="gemma3:12b", embed="bge-m3").check()
    SERVE.check()


def test_hf_tags_with_upper_case_quant_names_resolve_in_the_catalogue() -> None:
    # regression: TAG_RE was lower-case only, so every hf.co candidate (D1506) failed closed
    assert cat.by_tag(GEN)["role"] == "generator"
    with pytest.raises(cat.UsageError):
        cat.by_tag("hf.co/x;rm")


def test_a_fresh_instance_lists_no_model_before_the_first_pull() -> None:
    empty = Ollama({("GET", "/api/tags"): [(200, {"models": []})], ("GET", "/api/ps"): [(200, {})]})
    assert models_present(empty) == []
    assert [c[1] for c in empty.calls] == ["/api/tags", "/api/ps"]


def test_any_listed_or_loaded_model_is_reported_by_a_safe_name() -> None:
    odd = {"name": "x\u001b[31m;rm -rf"}  # never echoed as is
    ollama = Ollama(
        {
            ("GET", "/api/tags"): [(200, {"models": [{"name": "llama3.2:1b"}, odd]})],
            ("GET", "/api/ps"): [(200, {"models": [{"name": "qwen3:0.6b"}]})],
        }
    )
    assert models_present(ollama) == ["<unprintable name>", "llama3.2:1b", "qwen3:0.6b"]


@pytest.mark.parametrize("path", ["/api/tags", "/api/ps"])
def test_an_unreadable_listing_is_not_taken_as_empty(path: str) -> None:
    replies: dict[tuple[str, str], list[tuple[int, Any]]] = {
        ("GET", "/api/tags"): [(200, {"models": []})],
        ("GET", "/api/ps"): [(200, {})],
    }
    replies[("GET", path)] = [(502, None)]
    with pytest.raises(ReadyError, match="ready:pre-pull: HTTP 502"):
        models_present(Ollama(replies))


@pytest.mark.parametrize(
    ("replies", "stage", "status"),
    [
        ({("GET", "/api/version"): [(403, None)]}, "ready:auth", 403),
        ({("GET", "/api/version"): [(530, None)]}, "ready:auth", 530),
        ({("GET", "/api/version"): [(0, None)]}, "ready:auth", 0),
    ],
)
def test_a_refused_bearer_is_a_tunnel_error_with_stage_and_status(
    replies: dict[tuple[str, str], list[tuple[int, Any]]], stage: str, status: int
) -> None:
    anon = Ollama({("GET", "/api/version"): [(401, None)]})
    with pytest.raises(TunnelHttpError) as err:
        check_auth(Ollama(replies), anon)
    assert (err.value.stage, err.value.status) == (stage, status)


def test_an_anonymous_200_is_a_host_fault_not_a_tunnel_error() -> None:
    authed = Ollama({("GET", "/api/version"): [(200, {})]})
    with pytest.raises(AnonymousAccessError) as err:
        check_auth(authed, Ollama({("GET", "/api/version"): [(200, {})]}))
    assert not isinstance(err.value, TunnelHttpError)
    assert str(err.value) == "ready:auth-anon: served without a token"


def test_another_anonymous_answer_is_a_tunnel_error() -> None:
    authed = Ollama({("GET", "/api/version"): [(200, {})]})
    with pytest.raises(TunnelHttpError) as err:
        check_auth(authed, Ollama({("GET", "/api/version"): [(530, None)]}))
    assert (err.value.stage, err.value.status) == ("ready:auth-anon", 530)


def test_an_http_error_on_the_listing_or_preload_is_a_tunnel_error() -> None:
    listing = Ollama({("GET", "/api/tags"): [(530, None)], ("GET", "/api/ps"): [(200, {})]})
    with pytest.raises(TunnelHttpError) as err:
        models_present(listing)
    assert (err.value.stage, err.value.status) == ("ready:pre-pull", 530)
    failing = Ollama(
        {("POST", "/api/generate"): [(524, None)], ("POST", "/api/embed"): [(200, {})]}
    )
    with pytest.raises(TunnelHttpError) as err:
        preload(failing, SERVE)
    assert (err.value.stage, err.value.status) == ("ready:preload", 524)
