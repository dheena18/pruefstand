#!/usr/bin/env bash
# runner-env-keys.sh [--vast] [file] (D1267, D1281, D1507): append PRUEFSTAND_NONCE_KEY,
# PRUEFSTAND_CANDIDATE_API_KEY and QDRANT_READ_ONLY_API_KEY to the runner's env file when they are missing;
# never prints a value, never changes an existing line.
# --vast (ADR-0022) also asks, with hidden prompts on the terminal, for each of VAST_API_KEY,
# PRUEFSTAND_GPU_TUNNEL_HOST, VAST_TEMPLATE_ID, PRUEFSTAND_CF_API_TOKEN (Cloudflare Tunnel read only),
# PRUEFSTAND_CF_ACCOUNT_ID, PRUEFSTAND_CF_TUNNEL_ID and PRUEFSTAND_ALERT_TOKEN that is missing (D1507,
# D1514; the GPU bearer is per instance, written by the controller, never here); all answers are checked before anything is written (exit 2, file
# unchanged, the value never shown). --vast also adds PRUEFSTAND_DATA_ROOT=/mnt/pruefstand (the VM data
# root, ADR-0019) when it is missing, without a prompt: the GPU controller refuses to start without it.
# RUNNER_ENV_TTY overrides /dev/tty (tests only).
# Owner, on the VM, as the file's owner (the script is read from stdin):
#   sudo -u pruefstand bash -s -- /home/pruefstand/runner.env < infra/gate-executor/host/runner-env-keys.sh
#   sudo -u pruefstand bash -s -- --vast /home/pruefstand/runner.env < infra/gate-executor/host/runner-env-keys.sh
# Each value is `openssl rand -hex 32` (docs/ops/secrets.md), written straight from openssl into the file.
# A missing file is created with mode 0600. Refused (exit 2, file unchanged): a symlink, a file owned by
# another user or not writable, a mode other than 600, a line longer than 8192 bytes, a key present with an
# empty value (empty, blank, "" or '', also before a trailing comment): remove that line by hand, then run
# again. Only lines that start an assignment count, never a line inside an open value. Exit 0: all keys
# present.
set -euo pipefail
set +x  # a trace would show the values
export LC_ALL=C

vast=0
if [ "${1:-}" = --vast ]; then vast=1; shift; fi
file="${1:-/home/pruefstand/runner.env}"
# QDRANT_READ_ONLY_API_KEY: the executor Qdrant's read-only key (compose.executor.yml), the only Qdrant key the
# candidate gets, as its QDRANT_API_KEY (D1098).
keys=(PRUEFSTAND_NONCE_KEY PRUEFSTAND_CANDIDATE_API_KEY QDRANT_READ_ONLY_API_KEY)
die() { echo "runner-env-keys: $1" >&2; exit 2; }
# Entered by the owner (D1507); the shapes keep runner.env parsing trivial and catch paste errors.
vast_keys=(VAST_API_KEY PRUEFSTAND_GPU_TUNNEL_HOST VAST_TEMPLATE_ID PRUEFSTAND_CF_API_TOKEN
  PRUEFSTAND_CF_ACCOUNT_ID PRUEFSTAND_CF_TUNNEL_ID PRUEFSTAND_ALERT_TOKEN)
DATA_ROOT_DEFAULT=/mnt/pruefstand
HOST_RE='^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?[.])+[a-z]([a-z0-9-]{0,61}[a-z0-9])?$'
bad_value() {  # $1 key, $2 value; prints why the value is refused (never the value), or nothing
  case "$1" in
    VAST_API_KEY) [[ "$2" =~ ^[A-Za-z0-9_-]{32,128}$ ]] || echo "not a Vast API key (32-128 of A-Z a-z 0-9 _ -)" ;;
    PRUEFSTAND_CF_API_TOKEN) [[ "$2" =~ ^[A-Za-z0-9_-]{40,64}$ ]] || echo "not a Cloudflare API token (40-64 of A-Z a-z 0-9 _ -)" ;;
    PRUEFSTAND_CF_ACCOUNT_ID) [[ "$2" =~ ^[0-9a-f]{32}$ ]] || echo "not a Cloudflare account id (32 lowercase hex)" ;;
    PRUEFSTAND_CF_TUNNEL_ID)
      [[ "$2" =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]] || echo "not a tunnel id (lowercase UUID)" ;;
    PRUEFSTAND_ALERT_TOKEN)
      [[ "$2" =~ ^github_pat_[A-Za-z0-9_]{60,120}$ ]] || echo "not a fine-grained GitHub token (github_pat_...)" ;;
    PRUEFSTAND_GPU_TUNNEL_HOST)
      if ! [[ "$2" =~ $HOST_RE ]] || [ "${#2}" -gt 253 ]; then
        echo "not a lowercase host name (no scheme, path, port or IP)"
      elif [[ "$2" == *.trycloudflare.com ]]; then
        echo "a quick-tunnel host is not the named tunnel (D1508)"
      fi ;;
    VAST_TEMPLATE_ID) [[ "$2" =~ ^[0-9a-f]{32}$ ]] || echo "not a template hash (32 lowercase hex)" ;;
  esac
}

# --- quote scanner (same code in runner-env-names.sh and runner-env-keys.sh, checked by a test; the
# scripts run from stdin, so they cannot source a shared file). Rules, as for a systemd EnvironmentFile:
# a value that STARTS with " , ' or $' is quoted ("..." and $'...' honour backslash escapes, '...' does
# not) and may span lines; adjacent quoted parts continue it; text after the closing quote is ignored.
# Any other value is unquoted: it ends at the end of the line (quotes inside it are literal), an unquoted
# comment starts at whitespace + '#', and a trailing backslash continues it on the next line.
# State in $st: "" (no open value), dq, sq, ansi (open quoted value), cont (backslash continuation).
# $content is the text of a value that ended on its line; it is only tested for blankness, never shown.
MAX_LINE=8192
close_quoted() {  # $1 text, $2 start index; st is dq|sq|ansi; sets st ("" when closed) and pos
  local s="$1" i="$2" n=${#1} c
  while [ "$i" -lt "$n" ]; do
    c="${s:i:1}"
    if [ "$st" != sq ] && [ "$c" = "\\" ]; then
      i=$((i + 2))
      continue
    fi
    if { [ "$st" = dq ] && [ "$c" = '"' ]; } || { [ "$st" != dq ] && [ "$c" = "'" ]; }; then
      st=""
      pos=$((i + 1))
      return 0
    fi
    content+="$c"
    i=$((i + 1))
  done
  pos=$n
}
unquoted() {  # $1 text of an unquoted value (or its continuation line)
  local s=" $1" tail
  s="${s%%[[:space:]]#*}"
  s="${s# }"
  s="${s%"${s##*[![:space:]]}"}"
  tail="${s##*[!\\]}"
  [ "$s" = "$tail" ] && tail="$s"
  if [ $(( ${#tail} % 2 )) -eq 1 ]; then st=cont; else st=""; fi
  content+="$s"
}
start_value() {  # $1 the text after NAME=
  local s="$1"
  content=""
  st=""
  s="${s#"${s%%[![:space:]]*}"}"
  while :; do
    case "$s" in
      "\$'"*) st=ansi; close_quoted "$s" 2 ;;
      '"'*) st=dq; close_quoted "$s" 1 ;;
      "'"*) st=sq; close_quoted "$s" 1 ;;
      *) unquoted "$s"; return 0 ;;
    esac
    [ -z "$st" ] || return 0
    s="${s:pos}"
    case "$s" in '"'* | "'"* | "\$'"*) ;; *) return 0 ;; esac
  done
}
continue_value() {  # $1 a line read while a value is open
  local s="$1"
  case "$st" in
    cont) st=""; unquoted "$s" ;;
    *)
      close_quoted "$s" 0
      if [ -z "$st" ]; then
        s="${s:pos}"
        case "$s" in '"'* | "'"* | "\$'"*) start_value "$s" ;; esac
      fi ;;
  esac
}
is_blank() {  # $content is empty or whitespace only
  [ -z "${content//[[:space:]]/}" ]
}
ASSIGN='^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$'
# --- end of quote scanner

[ ! -L "$file" ] || die "$file is a symlink: refused"
if [ ! -e "$file" ]; then
  (umask 077 && : > "$file")
fi
[ -f "$file" ] || die "$file is not a regular file"
[ -O "$file" ] || die "$file is not owned by $(id -un): run as its owner"
[ -w "$file" ] || die "$file is not writable (mode $(stat -c %a "$file")): chmod 600 it, then run again"
mode="$(stat -c %a "$file")"
[ "$mode" = 600 ] || die "$file has mode $mode, expected 600: refused"
command -v openssl >/dev/null || die "openssl is missing"

state() {  # prints missing | empty | set for key $1 (names and blankness only), or fails on a long line
  local key="$1" line result="missing" number=0
  st=""
  while IFS= read -r line || [ -n "$line" ]; do
    number=$((number + 1))
    [ "${#line}" -le "$MAX_LINE" ] || { echo "toolong:$number"; return 0; }
    if [ -n "$st" ]; then
      continue_value "$line"
      continue
    fi
    [[ "$line" =~ $ASSIGN ]] || continue
    local name="${BASH_REMATCH[2]}"
    start_value "${BASH_REMATCH[3]}"
    if [ "$name" = "$key" ]; then
      if [ -z "$st" ] && is_blank; then result="empty"; else result="set"; fi
    fi
  done < "$file"
  echo "$result"
}

checked=("${keys[@]}")
[ "$vast" = 0 ] || checked+=("${vast_keys[@]}" PRUEFSTAND_DATA_ROOT)
for key in "${checked[@]}"; do
  found="$(state "$key")"
  case "$found" in
    toolong:*) die "line ${found#toolong:} is longer than $MAX_LINE bytes: refused" ;;
    empty) die "$key is present with an empty value: remove that line, then run again" ;;
  esac
done
append_line() {  # $1 = the complete NAME=value line; keeps the file ending in a newline
  if [ -s "$file" ] && [ -n "$(tail -c 1 "$file")" ]; then
    printf '\n' >> "$file"
  fi
  printf '%s\n' "$1" >> "$file"
}
declare -A entered=()
if [ "$vast" = 1 ]; then
  for key in "${vast_keys[@]}"; do
    [ "$(state "$key")" = set ] && continue
    if [ -z "${tty_open:-}" ]; then
      { exec 3< "${RUNNER_ENV_TTY:-/dev/tty}"; } 2>/dev/null || die "--vast needs a terminal for the hidden prompts"
      tty_open=1
    fi
    printf '%s (input hidden): ' "$key" >&2
    IFS= read -rs -u 3 value || die "$key: no value entered"
    printf '\n' >&2
    why="$(bad_value "$key" "$value")"
    [ -z "$why" ] || die "$key: $why: nothing written"
    entered[$key]="$value"
  done
  value=""
fi
for key in "${vast_keys[@]}"; do
  [ "$vast" = 1 ] || break
  if [ -z "${entered[$key]+x}" ]; then
    echo "$key: present, kept"
    continue
  fi
  append_line "$key=${entered[$key]}"
  echo "$key: added"
done
if [ "$vast" = 1 ]; then
  if [ "$(state PRUEFSTAND_DATA_ROOT)" = set ]; then
    echo "PRUEFSTAND_DATA_ROOT: present, kept"
  else
    append_line "PRUEFSTAND_DATA_ROOT=$DATA_ROOT_DEFAULT"
    echo "PRUEFSTAND_DATA_ROOT: added"
  fi
fi
for key in "${keys[@]}"; do
  if [ "$(state "$key")" = set ]; then
    echo "$key: present, kept"
    continue
  fi
  if [ -s "$file" ] && [ -n "$(tail -c 1 "$file")" ]; then
    printf '\n' >> "$file"
  fi
  { printf '%s=' "$key"; openssl rand -hex 32; } >> "$file"
  echo "$key: added"
done
chmod 600 "$file"
