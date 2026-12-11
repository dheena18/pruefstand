# Template on-start field of `pruefstand-gpu` (ADR-0022, D1505). Paste this file VERBATIM into the
# template's on-start field; the owner sets LOADER_COMMIT and LOADER_SHA256 as template env values
# (README.md here says how they are computed). Vast stores the field as Vast's own on-start file in
# /root and runs it in Jupyter launch mode INSTEAD of the image's startup, so this loader:
#   1. refuses pins that are not exact lowercase hex (40 / 64 characters),
#   2. downloads onstart.sh at the pinned commit to its own directory (never the on-start file
#      itself, which the image's boot moves to /onstart.sh),
#   3. verifies its SHA-256 and stops (exit 1, nothing started) on a mismatch,
#   4. starts it in the background, then
#   5. exec's the image's own startup (its ENTRYPOINT) as the LAST line, so Caddy, Ollama and
#      cloudflared start exactly as without an on-start script.
# The VAST_IMAGE_STARTUP / PRUEFSTAND_* overrides exist for the CPU tests; the template never sets them.
set -eu
pin_ok() { case "$1" in *[!0-9a-f]*) return 1 ;; esac; [ "${#1}" -eq "$2" ]; }
pin_ok "${LOADER_COMMIT:-}" 40 || { echo "loader: LOADER_COMMIT must be 40 lowercase hex" >&2; exit 1; }
pin_ok "${LOADER_SHA256:-}" 64 || { echo "loader: LOADER_SHA256 must be 64 lowercase hex" >&2; exit 1; }
dir="${PRUEFSTAND_LOADER_DIR:-/opt/pruefstand}"
mkdir -p "$dir"
curl -fsSL --retry 3 --max-time 60 -o "$dir/onstart.sh" \
  "https://raw.githubusercontent.com/dheena18/pruefstand/${LOADER_COMMIT}/infra/gpu/vast/onstart.sh"
echo "${LOADER_SHA256}  $dir/onstart.sh" | sha256sum -c --status - \
  || { echo "loader: onstart.sh sha256 mismatch: refused" >&2; exit 1; }
nohup bash "$dir/onstart.sh" >> "${PRUEFSTAND_ONSTART_LOG:-/var/log/pruefstand-onstart.log}" 2>&1 < /dev/null &
exec "${VAST_IMAGE_STARTUP:-/opt/instance-tools/bin/entrypoint.sh}"
