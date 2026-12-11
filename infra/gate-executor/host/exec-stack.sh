#!/usr/bin/env bash
# exec-stack.sh <docker compose args…> (A4, D1510): the ONE way to run `docker compose` on the executor stack
# (infra/gate-executor/compose.executor.yml, project pruefstand-exec, D1089), as user pruefstand.
# It exports PRUEFSTAND_UID/PRUEFSTAND_GID from `id -u`/`id -g` on every call, so the llm-proxy runs as the
# owner of the controller's 0600 bearer file ($PRUEFSTAND_DATA_ROOT/gpu/secret/instance-secret.json); with
# the compose default 10001 the proxy could not read it and would answer every call with 502 "bearer file
# unreadable: uid mismatch". Runs only as user pruefstand (`id -un`), never root.
#
# It reads no file: the caller supplies the compose file's required values in the environment. `sudo` resets
# the environment, so start the stack from the public checkout ($PRUEFSTAND_MAIN_DIR) like this:
#   sudo -u pruefstand bash -c 'set -a; . ~/runner.env; set +a; cd "$PRUEFSTAND_MAIN_DIR" &&
#     LLM_PROXY_POLICY="$(uv run --no-sync python -c "import json,sys,yaml; m={e[\"tag\"]: e for e in
#       yaml.safe_load(open(\"infra/gpu/models.yaml\"))[\"models\"]}; print(json.dumps({t: m[t] for t in
#       sys.argv[1:]}))" GENERATOR_TAG bge-m3)" \
#     infra/gate-executor/host/exec-stack.sh up -d'
# Replace GENERATOR_TAG with the run's generator tag from infra/gpu/models.yaml.
# runner.env provides QDRANT_API_KEY, QDRANT_READ_ONLY_API_KEY, PRUEFSTAND_HOME, PRUEFSTAND_CANDIDATE_API_KEY,
# PRUEFSTAND_DATA_ROOT and PRUEFSTAND_GPU_TUNNEL_HOST; LLM_PROXY_POLICY is the run's generator + embedding
# entries of infra/gpu/models.yaml (`{tag: catalogue entry}`, never a judge; D1061), which the
# orchestrator will write per job. `down` needs the same environment (compose interpolates the whole file).
# Exit: the compose exit code; 2 refused (not pruefstand, or root); 64 usage.
set -euo pipefail

[ "$#" -ge 1 ] || { echo "usage: exec-stack.sh <docker compose args…>" >&2; exit 64; }
uid="$(id -u)"
gid="$(id -g)"
[ "$uid" != "0" ] && [ "$(id -un)" = "pruefstand" ] ||
  { echo "exec-stack: run as user pruefstand (sudo -u pruefstand), never root" >&2; exit 2; }
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
export PRUEFSTAND_UID="$uid" PRUEFSTAND_GID="$gid"
exec docker compose -p pruefstand-exec -f "$here/../compose.executor.yml" "$@"
