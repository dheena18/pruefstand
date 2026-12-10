#!/usr/bin/env bash
# exec-stack.sh <docker compose args…> (A4, D1510): the ONE way to run `docker compose` on the executor stack
# (infra/gate-executor/compose.executor.yml, project pruefstand-exec, D1089), as user pruefstand.
# It exports PRUEFSTAND_UID/PRUEFSTAND_GID from `id -u`/`id -g` on every call, so the llm-proxy runs as the
# owner of the controller's 0600 bearer file ($PRUEFSTAND_DATA_ROOT/gpu/secret/instance-secret.json); with
# the compose default 10001 the proxy could not read it and would answer every call with 502 "bearer file
# unreadable: uid mismatch". Refuses root (the proxy refuses uid 0 as well).
# Example: sudo -u pruefstand infra/gate-executor/host/exec-stack.sh up -d
# Exit: the compose exit code; 2 refused (root); 64 usage.
set -euo pipefail

[ "$#" -ge 1 ] || { echo "usage: exec-stack.sh <docker compose args…>" >&2; exit 64; }
uid="$(id -u)"
gid="$(id -g)"
[ "$uid" != "0" ] || { echo "exec-stack: run as user pruefstand, never root" >&2; exit 2; }
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
export PRUEFSTAND_UID="$uid" PRUEFSTAND_GID="$gid"
exec docker compose -p pruefstand-exec -f "$here/../compose.executor.yml" "$@"
