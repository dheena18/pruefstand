#!/usr/bin/env bash
# smoke_deployed_local.sh: run apps/dashboard/e2e/smoke.deployed.spec.ts against local Pages assemblies (T8.5 S4,
# "Tests to write first" row of smoke.deployed.spec.ts). Builds the populated and empty fixture sets with
# NEXT_BASE_PATH=/pruefstand, builds the docs, assembles each case with assemble_pages_site.sh, serves it with
# serve_under_base.sh on port 4176 and checks the outcome:
#   populated              -> pass
#   populated without de/  -> fail
#   build-id mismatch      -> fail with "Pages still serves an older build" (BUILD_ID_TIMEOUT_S=5)
#   empty set              -> pass, run checks skipped with the UI13-17 annotation
#   --placeholder          -> pass with PLACEHOLDER=1 (only / and /docs/)
# env SKIP_BUILD=1 reuses existing .sets/{populated,empty}-bp and site/. Prints `du -sb` of out/ and _pages/.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
app="$root/apps/dashboard"
work="$app/.sets/_deployed"
port=4176
sha="$(git -C "$root" rev-parse HEAD)"
build_id="$sha-4242"

if [ "${SKIP_BUILD:-0}" != "1" ]; then
  NEXT_BASE_PATH=/pruefstand "$root/scripts/dashboard/build_set.sh" populated --out populated-bp
  NEXT_BASE_PATH=/pruefstand "$root/scripts/dashboard/build_set.sh" empty --out empty-bp
  (cd "$root" && make docs)
fi
rm -rf "$work"
mkdir -p "$work"

# <name> <source set|--placeholder>: dashboard copy with BUILD.json, then the assembled _pages
assemble() {
  local name=$1 src=$2 dash="$work/$1-out"
  if [ "$src" = "--placeholder" ]; then
    dash=--placeholder
  else
    cp -a "$app/.sets/$src" "$dash"
    rm -f "$dash/serve.json"
    printf '{"data_sha": "%s", "deploy_run_id": 4242, "git_sha": "%s"}\n' "$(printf '0%.0s' {1..40})" "$sha" \
      > "$dash/BUILD.json"
    du -sb "$dash"
  fi
  BUILD_ID="$build_id" "$root/scripts/deploy/assemble_pages_site.sh" "$dash" "$root/site" "$work/$name"
}

# <name> <expect pass|fail> <grep pattern or -> [env...]
run_case() {
  local name=$1 expect=$2 pattern=$3
  shift 3
  "$root/scripts/dashboard/serve_under_base.sh" "$work/$name" /pruefstand "$work/_serve-$name" "$port" \
    > "$work/serve-$name.log" 2>&1 &
  local server=$!
  for _ in $(seq 1 50); do curl -fsS -o /dev/null "http://localhost:$port/pruefstand/build-id.txt" && break; sleep 0.2; done
  local status=0
  (cd "$app" && env BASE_URL="http://localhost:$port/pruefstand" EXPECTED_BUILD_ID="$build_id" "$@" \
    pnpm exec playwright test -c playwright.deployed.config.ts) > "$work/$name.log" 2>&1 || status=$?
  kill "$server" 2>/dev/null || true
  wait "$server" 2>/dev/null || true
  local got=pass
  [ "$status" -eq 0 ] || got=fail
  if [ "$got" != "$expect" ]; then
    echo "FAIL $name: expected $expect, got $got (log $work/$name.log)"; tail -40 "$work/$name.log"; return 1
  fi
  if [ "$pattern" != "-" ] && ! grep -q "$pattern" "$work/$name.log" "$app/test-results-deployed/summary.md" 2>/dev/null; then
    echo "FAIL $name: '$pattern' not found (log $work/$name.log)"; return 1
  fi
  echo "ok   $name: $got"
}

assemble populated populated-bp
assemble no-de populated-bp && rm -rf "$work/no-de/de"
assemble empty empty-bp
assemble placeholder --placeholder

run_case populated pass "run checked"
run_case no-de fail -
cp -a "$work/populated" "$work/mismatch" && printf '%s\n' "$sha-1" > "$work/mismatch/build-id.txt"
run_case mismatch fail "Pages still serves an older build" BUILD_ID_TIMEOUT_S=5
run_case empty pass "UI13-17"
run_case placeholder pass "placeholder deploy" PLACEHOLDER=1
du -sb "$work/populated"
