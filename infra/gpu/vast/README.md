# Vast GPU instance side (ADR-0022)

Owner path (`scripts/merge_paths.py`). Decisions: D1502–D1505, D1508.

| File | Runs where | What |
| --- | --- | --- |
| `loader.sh` | the template's on-start field, pasted verbatim | checks `LOADER_COMMIT` / `LOADER_SHA256`, downloads `onstart.sh` at that commit to `/opt/pruefstand/`, verifies it, starts it in the background, then `exec`s the image's own startup `/opt/instance-tools/bin/entrypoint.sh` (last line) |
| `onstart.sh` | on the instance, background | self-destroy watchdog: no authenticated Ollama request for 20 min → `DELETE /api/v0/instances/$CONTAINER_ID/` with `CONTAINER_API_KEY` |

Template env values (owner, after this PR merges; the lead sends the exact line):

```bash
LOADER_COMMIT=<the merge commit of this PR, 40 hex>
LOADER_SHA256=$(git show "$LOADER_COMMIT:infra/gpu/vast/onstart.sh" | sha256sum | cut -c1-64)
```

First-instance proof 1 (D1505 c): Caddy, Ollama and `cloudflared` all run
(`supervisorctl status`), and `/var/log/pruefstand-onstart.log` shows `watchdog: started`.
Copy only `/var/log/ollama.log` and Prüfstand outputs off an instance: Caddy prints the password
in its own startup log (D1508).
