#!/usr/bin/env bash
# rebuild_fixtures.sh: steps 2-5 of refresh_snapshot.sh on the committed fixtures/raw, offline (D1527).
# Re-gates F-T1 against F-BASE, runs derive.py, exports fixtures/populated and derives the rest. The
# ui.yml `fixtures` job runs it and fails on any diff, so committed fixtures never drift from the scripts.
# Needs jq, uv, node; no network.
set -euo pipefail

root="$(cd "$(dirname "$0")/../.." && pwd)"
fixtures="$root/apps/dashboard/fixtures"
raw="$fixtures/raw"
t1="$(jq -r '.roles["F-T1"]' "$raw/roles.json")"
base="$(jq -r '.roles["F-BASE"]' "$raw/roles.json")"
cd "$root"
uv run pruefstand gate --config "$raw/pruefstand.yaml" --candidate "$raw/$t1" --baseline "$raw/$base" || true
uv run python scripts/dashboard/derive.py
rm -rf "$fixtures/populated" "$fixtures/empty"
uv run pruefstand export-dashboard --runs "$raw" --out "$fixtures/populated"
node scripts/dashboard/derive_fixtures.mjs
node scripts/dashboard/check_fixture_states.mjs
