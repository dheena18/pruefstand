# Vast GPU instance side (ADR-0022)

Owner path (`scripts/merge_paths.py`). Decisions: D1502–D1505, D1508.

| File | Runs where | What |
| --- | --- | --- |
| `loader.sh` | the template's on-start field, pasted verbatim | checks `LOADER_COMMIT` / `LOADER_SHA256`, downloads `onstart.sh` at that commit to `/opt/pruefstand/`, verifies it, starts it in the background, then `exec`s the image's own startup `/opt/instance-tools/bin/entrypoint.sh` (last line) |
| `onstart.sh` | on the instance, background | self-destroy watchdog: no authenticated Ollama request for 20 min → `DELETE /api/v0/instances/$CONTAINER_ID/` with `CONTAINER_API_KEY` |

## Template `pruefstand-gpu` (private; owner creates it after this PR merges)

| Field | Value | Why |
| --- | --- | --- |
| Image | `vastai/ollama:0.40.21`, index digest `sha256:3f1ea5ec707665f12938ddf6fb6c4d7cb4fb1f0679fc2c00f6afc1e59233a3a7` (`@sha256:` if the field accepts it) | pinned image |
| Launch mode | Jupyter | the on-start field runs only in Jupyter/SSH mode |
| On-start | `loader.sh`, verbatim | D1505 c, D1508 |
| Ports | `-p 8080:8080 -p 21434:21434`; **not** 1111, 7860 or 11434 | 21434 = Caddy with the bearer (D1502); 1111 unmapped so nobody outside reaches the portal page that opens quick tunnels (D1508); 11434 never |
| `PORTAL_CONFIG` | `localhost:1111:11111:/:Instance Portal\|localhost:21434:11434:/:Ollama API\|localhost:8080:18080:/:Jupyter\|localhost:8080:8080:/terminals/1:Jupyter Terminal` | keeps "Instance Portal": the tunnel manager (named tunnel) stops without it |
| Env | `OLLAMA_MODEL` **unset** (Vast refuses an empty value; the proof accepts unset or empty and fails on any model name), `OLLAMA_MAX_LOADED_MODELS=3`, `OLLAMA_NUM_PARALLEL=4`, `OLLAMA_KEEP_ALIVE=-1`, `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0`, `LOADER_COMMIT`, `LOADER_SHA256` | 3 resident models: generator + judge + `bge-m3` (D1504, VRAM numbers there); 4 slots: the judge grades 4 calls in parallel (A40 plan, D1503 in-flight limits) and Ollama's default would be 1; `OLLAMA_HOST` stays unset (the image binds 127.0.0.1) |
| Tokens | none in the template; `WEB_PASSWORD` and `CF_TUNNEL_TOKEN` are **account** variables | a private template is usable by anyone with its URL (D1502) |
| Disk / visibility | **100 GB minimum** / private (the owner's template says 150 GB) | three generators + judge + `bge-m3` ≈ 77 GB. The controller's create request sets `disk: 100` (`DISK_GB` in `controller.py`, also the offer filter), and that value wins over the template's for every instance it creates |

Template env values `LOADER_COMMIT` / `LOADER_SHA256` (the lead sends the exact line after the merge):

```bash
LOADER_COMMIT=<the merge commit of this PR, 40 hex>
LOADER_SHA256=$(git show "$LOADER_COMMIT:infra/gpu/vast/onstart.sh" | sha256sum | cut -c1-64)
```

## Controller commands (VM, owner)

The controller CLI needs every runner.env value (`config_from_env` refuses to start without, for
example, `PRUEFSTAND_DATA_ROOT`, which `runner-env-keys.sh --vast` adds as `/mnt/pruefstand` when it
is missing). A bare `sudo -u pruefstand … controller_cli` has none of them. runner.env is parsed by
systemd's `EnvironmentFile=` rules, as in the unit, and never by bash `source`, which would run any
`$(…)` in a value (D1509). So each command runs as a transient unit with exactly the unit's user,
env file, directory, umask and interpreter (a test checks they match the unit file). Paste this once
per shell, then the commands:

```bash
gpu() {  # one controller_cli command as pruefstand, runner.env read by systemd like the unit
  sudo systemd-run --quiet --collect --pipe --wait --uid=pruefstand --gid=pruefstand \
    -p EnvironmentFile=/home/pruefstand/runner.env \
    -p WorkingDirectory=/home/pruefstand/pruefstand-main -p UMask=0027 \
    -E PYTHONPATH=/home/pruefstand/pruefstand-main/infra/gpu \
    /home/pruefstand/pruefstand-main/.venv/bin/python -m vast.controller_cli "$@"
}
gpu status
gpu keygen
gpu request 1
gpu proof
```

- `status`: exits 0 only while an instance is online.
- `keygen`: prints the controller's public key, once, for the Vast account.
- `request 1`: asks for block 1.
- `proof`: the instance-1 proofs once the controller says READY.

## Tunnel HTTP errors, boot timeout, User-Agent, alerts (D1511, D1512)

- Every controller request (Vast API, tunnel route, forwarder, alerts) sends the User-Agent
  `pruefstand-controller/<VERSION>` (`http_json.VERSION`); urllib's default one is refused by the
  CDN's browser check with HTTP 403.
- A non-200 on the tunnel route at the auth, pre-pull or preload stage, or 3 heartbeats in a row
  with no answer, a 4xx or a 520–530, destroys the instance **without** blacklisting the host and
  without counting toward BREAKER. The block stays not done; the alert names only the stage and the
  status code. Request the block again once the route is fixed.
- 3 heartbeats in a row with 502/503 restart Ollama; 3 more follow the ladder (recreate).
- An instance that answers `/api/version` without a token is BREAKER (template or host fault).
- The llm-proxy sends the same User-Agent (a test-pinned copy of the constant).
- The boot timeout is 25 min; a boot timeout still blacklists the host.
- Free pre-checks before every create and again before READY (D1514): the Vast account holds no
  `WEB_PASSWORD` (it would override the per-instance one), and the GPU tunnel's ingress is exactly
  the GPU hostname → `http://localhost:21434` (plain http, no path) plus the `http_status:404`
  catch-all, with no other route. A failure creates nothing (or stops before READY) with only the
  stage and a reason class in the alert.
- After `running`, PULLING waits up to 10 min (own timer) for the bearer `/api/version` to answer
  200 twice in a row, probing every 15 s; 0, 502, 503, 504 and 520–530 are start-up answers. No
  two 200s in time is the tunnel stop `ready:wait`, at the latest at the first tick after 11 min
  (one grace tick for a pending 200); 401/403 stop at once. Neither blacklists the host.
- Alerts go to exactly one open "GPU controller" issue, found through the REST issue list by exact
  title; its number is kept in `$PRUEFSTAND_DATA_ROOT/gpu/alert-issue.json`.

## No model before the first pull

The template leaves `OLLAMA_MODEL` unset. The image's startup script was not available to confirm
that an unset `OLLAMA_MODEL` pulls nothing, so the controller checks it instead. Right after the
auth check and before its first `/api/pull`, `/api/tags` and `/api/ps` must both be empty. Any model
there is the ready-check failure "unexpected model before the first pull (N listed)", and the
instance is destroyed. What was listed is kept in `$PRUEFSTAND_DATA_ROOT/gpu/pre-pull.json`, as
model names only, and `gpu proof` reports it as "no model before the first pull" (D1512).

## First-instance proofs (instance side; the VM-side script is A5)

1. Caddy, Ollama and the named-tunnel `cloudflared` all run (`supervisorctl status`), and
   `/var/log/pruefstand-onstart.log` shows `watchdog: started` (D1505 c).
2. No quick tunnel: `curl -s 127.0.0.1:11112/get-all-quick-tunnels` is `[]`; every `cloudflared`
   process in `ps -eo args` is the named tunnel (`tunnel run`), none has `--url`; the tunnel
   manager log has no `trycloudflare` line.
3. Auth, through the tunnel **and** on the host's public 21434: no credential, a wrong Bearer, a
   wrong `?token=`, a wrong `<label>_auth_token` cookie and basic auth `vastai:<wrong>` are all
   rejected; `Bearer <WEB_PASSWORD>` is accepted; port 11434 is closed from outside (D1502, D1508).
4. Watchdog: (a) with the VM heartbeats paused, nothing in the image calls Ollama's `/api/*` on
   127.0.0.1 by itself (`tail -F /var/log/ollama.log` stays quiet; such a caller would keep the
   instance alive forever); (b) one run with a short `PRUEFSTAND_WATCHDOG_IDLE_S` (started by
   hand from a Jupyter terminal) shows that `CONTAINER_API_KEY` can destroy the instance; (c) the
   log path `/var/log/ollama.log` and its `[GIN] … | 127.0.0.1 | GET "/api/version"` line format
   match `onstart.sh`.
5. The controller's log copy holds only `/var/log/ollama.log`, never a Caddy, supervisor, portal or
   boot log. A refused loader starts no watchdog, so the controller's boot timeout (A5) destroys it.
Copy only `/var/log/ollama.log` and Prüfstand outputs off an instance: Caddy prints the password
in its own startup log (D1508).
