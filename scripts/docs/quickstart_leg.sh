#!/usr/bin/env bash
# quickstart_leg.sh <quickstart.sh>: one leg of the ci.yml `quickstart` job (T9.2 S4), run INSIDE a fresh image
# (python:3.12-slim or ubuntu:24.04) started with `docker run --network host`, the Docker socket, the runner's
# docker CLI + compose plugin and uv mounted read-only, and the work dir mounted at the same path as on the host
# (compose bind mounts are resolved by the host daemon). Runs the script extracted from the README and asserts:
# exit codes 0 0 0 0 1 (the last gate is the bug run), "gate pass" then "gate fail" with a hard tenant_leak,
# report.html written, wall time < 1200 s (model download included). Prints the duration.
set -uo pipefail

script="${1:?usage: quickstart_leg.sh <quickstart.sh>}"
log="$PWD/quickstart.log"
start=$(date +%s)
export PATH="$HOME/.local/bin:$PATH"

bash "$script" > "$log" 2>&1
status=$?
cat "$log"
elapsed=$(( $(date +%s) - start ))
echo "quickstart wall time: ${elapsed} s"

fail() { echo "quickstart_leg: $*" >&2; exit 1; }
[ "$status" -eq 0 ] || fail "the extracted script itself exited $status"
grep -qx 'quickstart exit codes: 0 0 0 0 1' "$log" || fail "unexpected exit codes: $(grep 'quickstart exit codes' "$log")"
grep -q '^gate pass' "$log" || fail "no 'gate pass' line"
grep -q '^gate fail' "$log" || fail "no 'gate fail' line"
cd demo || fail "no demo directory"
bug_run=$(find runs -mindepth 1 -maxdepth 1 -type d | sort | tail -n 1)
grep -q 'tenant_leak' "$bug_run/gate.json" || fail "the bug run's gate.json has no tenant_leak"
pruefstand report --run "$bug_run" --format html || fail "report --format html failed"
[ -s "$bug_run/report.html" ] || fail "no report.html in $bug_run"
[ "$elapsed" -lt 1200 ] || fail "took ${elapsed} s, limit 1200 s"
echo "quickstart_leg: ok (PASS, then hard FAIL tenant_leak, ${elapsed} s)"
