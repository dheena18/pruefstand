# llm-proxy

The candidate's only route to the one Ollama server (T6.2a S4b; D206, D242, D252, ADR-0018; contract:
`docs/architecture/interfaces.md` §1.5). Trusted, stdlib only, built on the VM from the private executor checkout.

- `llm_proxy_upstream.py`: upstream checks and the forward call (D1510, D1514): `https://<dns-name>` needs
  `LLM_PROXY_BEARER_FILE` (the controller's per-instance bearer, re-read per request), sent only as
  `Authorization: Bearer …` (never `?token=`, never logged); no host / no file → 503 "gpu offline"; a file its uid cannot read → 502 "bearer file unreadable: uid mismatch" (start the stack with `host/exec-stack.sh`); upstream
  401/403 → 502; 95 s timeout; at most 3 generator calls in flight; every request sends
  `User-Agent: pruefstand-controller/<VERSION>` (a copy pinned to `vast.http_json.USER_AGENT` by a test).
- `llm_proxy_policy.py`: pure rules (allow-list, bearer key, option policy, reload detection).
- `llm_proxy_json.py`: strict JSON reading (D1070): no duplicate or case/NFKC-colliding keys, no NaN, exact
  top-level keys per route, ASCII-only output.
- `llm_proxy.py`: bounded threaded HTTP server (30 s client timeout, 32 connections, D1072); no env proxy, no redirects (D1073); `GET /api/tags` answered from the policy (D1071); reserve `/health` slots for loopback peers only and at most 16 connections per other peer (D1078); `0.0.0.0:11500` inside the container; upstream only
  `LLM_PROXY_UPSTREAM` (default `http://172.17.0.1:11434`; compose: the https Vast tunnel, ADR-0022); `GET /health` →
  `{"model_reloads", "upstream_errors", "requests"}`; logs method and path only.

Environment (rows in `docs/ops/secrets.md`): `PRUEFSTAND_CANDIDATE_API_KEY` (required), `LLM_PROXY_POLICY` (JSON
`{tag: {"role", "options", "option_bounds"}}` for the run's generator + embedding tags, written by the orchestrator
from `infra/gpu/models.yaml`; a judge tag refuses to start), `LLM_PROXY_UPSTREAM`, `LLM_PROXY_BEARER_FILE` (https only).

Thinking is always off (CLAUDE.md §5, D95): `POST /api/chat` is forwarded with `think: false` whatever the
candidate sends, absent included (D1076); `/api/embed` is unchanged.

Option policy: `num_ctx` = catalogue value; `keep_alive` and every other load-time or unknown key dropped;
`temperature`, `top_p`, `num_predict` pass inside the catalogue `option_bounds` (else 403
`option out of bounds: <key>`); `seed` passes when it is an integer; missing keys get the catalogue default; a key
without bounds keeps the default (D1060).

Tests: `uv run pytest infra/gate-executor/llm-proxy/tests -q` (pure policy on the real catalogue, the server against
a local recording upstream, static compose/Dockerfile checks). The live checks from a candidate container are T6.2a's
`[GPU] [DOCKER]` Done-when items.

Reading `/health` (D1078): the reserve slots serve only trusted peers (default loopback). The orchestrator must
read `/health` with `docker exec` inside the `llm-proxy` container (loopback) or from an address listed in
`trusted_peers`. A request from the VM host reaches the container from the `gate-net` gateway address and counts as
untrusted: it gets a normal slot only while the cap is not full.

