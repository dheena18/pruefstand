#!/usr/bin/env bash
# standin.sh up|load|status|down [--purge] (B1, D1522): the CPU stand-in for the on-demand GPU, on the VM.
# One Ollama container on the CPU, bound to 127.0.0.1:<port> of standin.yaml (11434 + PORT_OFFSET, never 11434),
# serving every catalogue tag of models.yaml as a copy of a tiny model of the same role, so `make rehearse` can run
# a block before an instance is paid for. Owner and agents run it as their own user; it needs no GPU lock, no
# sudo and nothing under /var/lib/pruefstand or /home/pruefstand.
#   up      start the container (image pinned by digest; models in $STANDIN_DIR, default ~/.cache/pruefstand-standin)
#   load    pull the tiny models (digests checked), copy them to the catalogue tags and the sentinel, then check
#   status  the server version and the check (exit 1 while incomplete)
#   down    remove the container (--purge: also the model directory)
# Env: STANDIN_URL (default http://127.0.0.1:<port>; load/status/check work against any stand-in server),
#      STANDIN_DIR, PRUEFSTAND_PYTHON. Exit: 0 ok, 1 failure, 64 usage or a refused URL.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../../.." && pwd)"
PY="${PRUEFSTAND_PYTHON:-}"
if [ -z "$PY" ]; then
  if [ -x "$repo/.venv/bin/python" ]; then PY="$repo/.venv/bin/python"; else PY=python3; fi
fi
die() { echo "standin: $1" >&2; exit "${2:-1}"; }
plan() { "$PY" "$here/../standin_plan.py" "$@"; }
name=pruefstand-standin

port="$(plan config port)" || die "invalid standin.yaml" 64
url="${STANDIN_URL:-http://127.0.0.1:$port}"
case "$url" in
  http://127.0.0.1:11434* | http://localhost:11434* | *://*:11434/* | *://*:11434) die "refusing $url: port 11434 is the executor's model port" 64 ;;
  http://127.0.0.1:* | http://localhost:*) ;;
  *) die "refusing $url: the stand-in is loopback only" 64 ;;
esac

api() { # api <path> [json body] -> response body; 30 min for a pull
  if [ "$#" -eq 2 ]; then
    curl -fsS -m 1800 -H 'Content-Type: application/json' --data-binary "$2" "$url$1"
  else
    curl -fsS -m 10 "$url$1"
  fi
}

up() {
  local dir="${STANDIN_DIR:-$HOME/.cache/pruefstand-standin}"
  mkdir -p "$dir"
  docker run -d --name "$name" --restart no --user "$(id -u):$(id -g)" \
    --security-opt no-new-privileges --cap-drop ALL \
    -p "127.0.0.1:$port:11434" -v "$dir:/models" \
    -e OLLAMA_MODELS=/models -e HOME=/tmp -e OLLAMA_HOST=0.0.0.0:11434 \
    -e OLLAMA_MAX_LOADED_MODELS=3 -e OLLAMA_NUM_PARALLEL=4 -e OLLAMA_KEEP_ALIVE=-1 \
    -e OLLAMA_FLASH_ATTENTION=1 -e OLLAMA_KV_CACHE_TYPE=q8_0 \
    "$(plan config image)" serve >/dev/null
  for _ in $(seq 60); do api /api/version >/dev/null 2>&1 && { echo "standin: up on $url"; return 0; }; sleep 1; done
  die "no answer from $url after 60 s (docker logs $name)"
}

load() {
  local tag digest src dst
  while IFS=$'\t' read -r tag digest; do
    echo "standin: pull $tag"
    api /api/pull "$(jq -nc --arg m "$tag" '{model: $m, stream: false}')" >/dev/null
  done < <(plan pulls)
  while IFS=$'\t' read -r src dst; do
    api /api/copy "$(jq -nc --arg s "$src" --arg d "$dst" '{source: $s, destination: $d}')" >/dev/null
  done < <(plan copies)
  check
}

check() { api /api/tags | plan check; }

case "${1:-}" in
  up) up ;;
  load) load ;;
  status) echo "standin: $url version $(api /api/version | jq -r .version)"; check ;;
  down)
    docker rm -f "$name" >/dev/null 2>&1 || true
    if [ "${2:-}" = --purge ]; then rm -rf "${STANDIN_DIR:-$HOME/.cache/pruefstand-standin}"; fi
    echo "standin: down" ;;
  *) die "usage: standin.sh up|load|status|down [--purge]" 64 ;;
esac
