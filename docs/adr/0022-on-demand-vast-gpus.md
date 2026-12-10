# 0022 — On-demand Vast.ai GPUs (2 × RTX 3090) replace the A40 cluster

- Status: Accepted (owner approval of the Vast plan, 2026-12-10)
- Date: 2026-12-10
- Tasks: T3.1a, T3.1b, T5.4, T6.2a, T6.2b, T6.3, T6.5, T7.2, T7.3 (and the GPU-infra stream A1–A5)
- Supersedes, in part: [ADR-0018](0018-single-ollama-server.md) items 1, 5 and 7 (the server on `cairo-s101lp`, its
  start script and the SSH tunnel) and [ADR-0019](0019-local-model-storage-small-disk.md) items 1, 2, 5 and 7 (models
  on the cluster disk, the owner's start script, the small-disk swap rule, cluster scripts over SSH); the generator part
  of D451. Kept: one Ollama server for both GPUs, the two lane settings, the `llm-proxy` allow-list as the
  generator/judge separation, the native API (D219), one judge `gemma3:12b`, the data root on the VM disk (ADR-0019
  item 6)
- Decisions: D1500–D1507

## Context

The A40 cluster is gone. Nothing that needs a re-run was lost: no baseline, judge cache, run or backup existed; the
models are re-pullable. Every A40 timing, VRAM and budget number (D653, D655, D1286, D1289) has to be measured again.
The owner approved on-demand **Vast.ai** instances with **2 × RTX 3090** (24 GiB each) on a fixed budget of about
13 instance-hours, with these binding corrections: the loader keeps the image's own startup, `bge-m3` is a third
resident model, every call finishes well inside Cloudflare's 100 s window, the public instance port is authenticated
on every route, and idle instances are destroyed after 10 minutes.

## Decision

1. **Instances.** At most **one** instance at a time, created from the owner's private template `pruefstand-gpu`
   (image `vastai/ollama` pinned by digest, Jupyter launch mode, 100 GB disk), found by the controller's offer
   search (2 × `RTX_3090`, European country, `inet_down ≥ 1000`, `inet_up ≥ 500`, `reliability ≥ 0.95`, cheapest
   by price plus model-pull cost) and **destroyed, never stopped**, when its work is done (D1505). An instance is
   disposable: models, logs and outputs on it are lost with it, so everything that matters is copied to the VM data
   root before the destroy.
2. **Serving.** The image's one Ollama server on `127.0.0.1:11434` serves both GPUs
   (`OLLAMA_MAX_LOADED_MODELS=3`, `OLLAMA_NUM_PARALLEL=4`, `OLLAMA_KEEP_ALIVE=-1`, `OLLAMA_FLASH_ATTENTION=1`,
   `OLLAMA_KV_CACHE_TYPE=q8_0`; D1504). Only the image's Caddy on port **21434** is reachable from outside (port 11434 is never
   mapped). `WEB_PASSWORD` is **per instance**: the controller generates a fresh one on every create and passes
   it as instance env, overriding the account value (D1514). Caddy lets a request through to Ollama with **any** of: `Authorization: Bearer <WEB_PASSWORD>` (what
   Prüfstand sends, only in that header, never as `?token=`), `Bearer <OPEN_BUTTON_TOKEN>` (generated and known by
   Vast), `?token=<either>`, the `<label>_auth_token` cookie, or basic auth as user `vastai` with `WEB_PASSWORD`
   (D1502, D1508). Caddy prints `WEB_PASSWORD` in its own startup log, so only `/var/log/ollama.log` and Prüfstand
   outputs are ever copied off an instance. The image's portal can open Cloudflare quick tunnels
   (`*.trycloudflare.com`) to the same port; the template leaves the portal port unmapped and the instance's
   watchdog stops any quick tunnel it finds (D1508).
3. **Reach.** A **dedicated** Cloudflare tunnel, used only for the Vast GPU instances (the image's `cloudflared`,
   `CF_TUNNEL_TOKEN` account variable), publishes `http://localhost:21434` under the owner's hostname, so a stolen
   tunnel token can impersonate only the GPU endpoint (D1513, D1514). The VM never uses the instance's public IP; the host's
   public 21434 mapping exists but is bearer-protected like the tunnel (proved on the first instance).
   - `llm-proxy` (candidate path) forwards to `https://$PRUEFSTAND_GPU_TUNNEL_HOST` and adds the bearer itself
     (A4); the candidate never sees the token. The orchestrator reads the current instance's bearer from the
     controller's `gpu/instance-secret.json` at the start of each attempt and passes it into the proxy's env
     (D1514); the controller never restarts containers.
   - Trusted VM-side callers (judge, bench, index) keep `OLLAMA_GPU0_URL` / `OLLAMA_GPU1_URL` =
     `http://127.0.0.1:11434`, now served by the controller's loopback forwarder, which adds the bearer (A5). Code
     and `endpoints.yaml` stay unchanged.
4. **On-start loader** (D1505, correction 1): the template's on-start field downloads `infra/gpu/vast/onstart.sh`
   at a pinned commit, verifies its SHA-256, starts it in the background and, as its **last** line, `exec`s the
   image's own startup, so Caddy, Ollama and `cloudflared` start as without an on-start script.
5. **Controller** (VM systemd service, `infra/gpu/vast/`, A5): creates, readies, health-checks and destroys the
   instance, keeps a budget floor of **EUR 3.00** (it creates nothing below it and alerts), a host blacklist and a
   job queue, and alerts in one issue "GPU controller" in the private repo, never with hostnames, IPs, tokens or
   the domain. Ready means: tunnel and `/api/version` answer with the bearer, the block's catalogue models are
   pulled with the catalogue digests, the three resident models are fully in VRAM, and a request without the token
   is rejected, and the **rogue-connector check** passes: through the Cloudflare API (read-only token) the
   dedicated tunnel has exactly one distinct connector and every connection's `origin_ip` is the instance's public
   IP; checked at READY, before each block and every 10 min. A mismatch stops, destroys, alerts and marks "rotate
   tunnel token"; a failed API call fails closed (stop + alert), destroying only after 2 consecutive failures
   (D1514). If the judge's pulled digest differs from the catalogue digest, the controller stops before any
   judged work and reports (owner decision 2026-12-10).
6. **Controller state file (interface, consumed by the orchestrator and workflows, B2).** The controller writes
   `$PRUEFSTAND_DATA_ROOT/gpu/controller.json` (override: `PRUEFSTAND_GPU_STATE`) atomically (temporary file +
   rename in the same directory), readable by group `pruefstand`, with exactly
   `{"state": "IDLE|CREATING|BOOTING|PULLING|READY|RUNNING|DRAINING|DESTROYING|BREAKER", "updated_at": "<ISO-8601 UTC>"}`,
   refreshing `updated_at` at least every 5 min in every state while it runs. Readers count the GPU as **online**
   only when `state` is `READY` or `RUNNING` and `updated_at` is less than 10 min old; a missing, unreadable or
   stale file means offline. The file never holds hostnames, IPs, instance IDs or tokens: the public heartbeat
   derives `gpu_online` from it. Recorded in `interfaces.md` §1.5.
7. **Watchdog on the instance.** The VM sends an authenticated `GET /api/version` every minute; job requests count
   as heartbeats too. With no authenticated request in the Ollama log for **20 min**, the instance destroys itself
   with its own `CONTAINER_API_KEY` / `CONTAINER_ID` (D1505).
8. **Models.** `models.yaml` gains the `hf.co` bake-off candidates (D1506). The q8_0 generator stays the catalogue's
   standard entry only until the bake-off freezes one candidate (its own decision file and PR, which also changes
   `rag.gpu.yaml`, the fingerprints and the catalogue VRAM/disk budgets for 24 GiB cards). The judge stays
   `gemma3:12b` at its digest.
9. **Time per call** (D1503): planning window 100 s; `num_predict` caps and in-flight limits (generator ≤ 3 and
   judge ≤ 4 concurrent requests, enforced on the VM) keep every call under 90 s; a request running 95 s is stuck.
   Measured on the first instance.
10. **First-instance proofs** (before any gate work; script in A5, instance-side list in `infra/gpu/vast/README.md`):
    Caddy, Ollama and the named-tunnel `cloudflared` run; no quick tunnel runs (`get-all-quick-tunnels` is `[]`, no
    `cloudflared --url`), or one would reject a request without a credential; through the tunnel **and** on the
    host's public 21434: no credential, a wrong Bearer, a wrong `?token=`, a wrong cookie and basic auth
    `vastai:<wrong>` are each rejected and `Bearer <WEB_PASSWORD>` (the per-instance value) is accepted, while
    the account-level value is rejected (the instance env override works); the Cloudflare `origin_ip` equals the
    Vast public IP (NAT would be reported before any relaxing); 11434 is closed; the Cloudflare
    timeout and the longest real calls are measured; the controller's log copy holds only `ollama.log` (never the
    Caddy or boot logs); watchdog: (a) with the VM heartbeats paused, nothing in the image calls Ollama's `/api/*`
    on 127.0.0.1 by itself, (b) one run with a short `PRUEFSTAND_WATCHDOG_IDLE_S` shows `CONTAINER_API_KEY` can
    destroy the instance, (c) the log path `/var/log/ollama.log` and the GIN line format match `onstart.sh`.
    The controller enforces a boot timeout, because a refused loader starts no watchdog.

11. **Data on rented hosts** (owner decision 2026-12-10, D1513 in its own PR): any host passing the filters;
    synthetic private docs, canaries and held-out data may be processed there, real data never. `LLMPolicy` treats
    the instance as local provider `ollama` (reached only through the VM forwarder and the `llm-proxy`). The tunnel
    token is rotated at once after any blacklisted or suspicious host, and the tunnel token and the canaries are
    rotated at the end of the project.

## Alternatives considered

| Option | Why not |
| --- | --- |
| Stop instead of destroy between blocks | A stopped instance still bills storage and may not restart on the same host; destroy + re-pull is cheaper at 13 h |
| `OPEN_BUTTON_TOKEN` as the bearer | Generated by Vast, cannot be set (HTTP 400); `WEB_PASSWORD` can |
| Token in the template | A private template is usable by anyone with its URL; account variables are not visible there |
| One account-level `WEB_PASSWORD` for all instances | A host that reads it keeps a credential valid on every later instance; per-instance values die with the instance |
| Rogue-connector check by a nonce on an unauthenticated path | Caddy proxies its no-auth paths to Ollama, so it needs a shim in the data path; probabilistic; the CF API check is deterministic |
| Reach the instance by its public IP | Changes per instance and needs per-host firewalling; the tunnel gives one stable hostname |
| Streaming to dodge the Cloudflare timeout | Cloudflare buffers Ollama's NDJSON stream, so it does not help |
| Two Ollama servers pinned by `CUDA_VISIBLE_DEVICES` | Only if the first instance shows wrong placement (needs an amendment) |
| Keep the q8_0 generator | 30 GB does not fit one 24 GiB card next to its KV cache |

## Consequences

- Positive: no persistent GPU host to maintain; any healthy offer works; money is spent only while work runs.
- Negative: every instance pulls about 27 GB of models (bandwidth cost, ~10 min); timings and VRAM must be
  re-measured; a third party (Vast, Cloudflare) sits on the path, so the bearer token and the destroy rule are the
  security and cost boundary.
- The night window does not apply to on-demand instances; nightlies stay disabled until funded (owner decision).
- `infra/cluster/**`, `deploy-cluster-bin.sh`, `install-cluster-wrapper.sh`, `pruefstand-tunnel.service` and the
  `health.sh`/`switch-mode.sh` cluster paths are dead; their removal and the doc rewrite (`gpu-cluster.md`,
  runbook, CLAUDE.md machine table) are follow-ups (B3).
