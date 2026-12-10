#!/usr/bin/env bash
# Instance side of ADR-0022 (D1505 b): the self-destroy watchdog of a Vast GPU instance. Started in
# the background by the template's on-start loader (loader.sh), at a pinned commit and SHA-256.
#
# The VM sends an authenticated GET /api/version every minute and job requests count too. Caddy
# lets only requests with the bearer token (or another valid Vast credential) through to Ollama,
# so the matching lines of the Ollama log are the heartbeat. /api/tags (the image's own boot
# probe) and Caddy's no-auth paths never count. With no heartbeat for IDLE_S seconds (20 min;
# the clock starts at boot, so an instance the controller lost is caught too) the instance
# destroys itself: DELETE <api>/instances/$CONTAINER_ID/ with its own CONTAINER_API_KEY. The key
# reaches curl on stdin (-K -), never in argv or this script's output. A refused destroy is
# retried every tick until it is accepted. Destroy, never stop (stop keeps billing storage).
#
# Settings (env; the template sets none, the defaults are production): PRUEFSTAND_WATCHDOG_IDLE_S
# (1200), PRUEFSTAND_WATCHDOG_TICK_S (60), PRUEFSTAND_OLLAMA_LOG (/var/log/ollama.log, the
# image's clean Ollama log), PRUEFSTAND_WATCHDOG_DIR, PRUEFSTAND_VAST_API.
# Exit: 0 destroy accepted; 2 CONTAINER_ID / CONTAINER_API_KEY missing or malformed (nothing called).
set -uo pipefail
set +x  # a trace would show the key
idle_s="${PRUEFSTAND_WATCHDOG_IDLE_S:-1200}"
tick_s="${PRUEFSTAND_WATCHDOG_TICK_S:-60}"
log="${PRUEFSTAND_OLLAMA_LOG:-/var/log/ollama.log}"
state="${PRUEFSTAND_WATCHDOG_DIR:-/var/lib/pruefstand-watchdog}"
api="${PRUEFSTAND_VAST_API:-https://console.vast.ai/api/v0}"
heartbeat_re='\| +(GET|POST) +"/api/(version|chat|embed|show|ps|pull|generate)"'

say() { printf '%s watchdog: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1"; }

[[ "${CONTAINER_ID:-}" =~ ^[0-9]+$ ]] || { say "CONTAINER_ID missing or not numeric: no watchdog"; exit 2; }
[[ "${CONTAINER_API_KEY:-}" =~ ^[A-Za-z0-9._-]+$ ]] \
  || { say "CONTAINER_API_KEY missing or malformed: no watchdog"; exit 2; }

mkdir -p "$state"
seen="$state/last_heartbeat"
mark() { date +%s > "$seen.tmp" && mv -f "$seen.tmp" "$seen"; }
mark

follow() {  # one heartbeat mark per matching log line; tail -F survives the image's log rotation
  exec > /dev/null 2>&1
  exec 3< <(exec tail -n 0 -F "$log")
  echo "$!" > "$state/tail.pid"
  while IFS= read -r line <&3; do
    if [[ "$line" =~ $heartbeat_re ]]; then mark; fi
  done
}
follow &
follower=$!
stop_follow() { kill "$(cat "$state/tail.pid" 2>/dev/null)" "$follower" 2>/dev/null; }
trap 'stop_follow; exit 143' TERM INT

destroy() {  # prints the HTTP status; 2xx = accepted
  printf 'header = "Authorization: Bearer %s"\n' "$CONTAINER_API_KEY" \
    | curl -sS -K - -X DELETE -o /dev/null -w '%{http_code}' --max-time 30 \
      "$api/instances/$CONTAINER_ID/" 2>/dev/null || true
}

say "started: idle limit ${idle_s}s, tick ${tick_s}s"
while :; do
  sleep "$tick_s"
  last="$(cat "$seen" 2>/dev/null || echo 0)"
  quiet=$(( $(date +%s) - last ))
  (( quiet >= idle_s )) || continue
  code="$(destroy)"
  if [[ "$code" =~ ^2[0-9][0-9]$ ]]; then
    say "no heartbeat for ${quiet}s: destroy accepted (HTTP $code)"
    stop_follow
    exit 0
  fi
  say "no heartbeat for ${quiet}s: destroy refused (HTTP ${code:-none}), retrying"
done
