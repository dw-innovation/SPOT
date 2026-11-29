#!/usr/bin/env bash
# Writes the two site blocks of the demo with the visitors' passwords as hashes, validates the whole Caddyfile and reloads
# Caddy (a reload, never a restart). It asks for each password twice and shows nothing; only the hashes are written, into
# the untracked `spot.caddy` in the front door's Caddy directory. The two internal logins (monitor dashboard, analytics) are read from
# the env files and written as base64, never printed. Run it again to change a password; it keeps the old file if the new
# one does not validate.
#
#   set-spot-password.sh --caddy-dir <front-door-caddy-dir> --container <front-door-container> \
#       --monitor-env <deploy-root>/spot-monitor/monitor.env --demo-env <deploy-root>/spot-demo/.env
# For a test without prompts: SPOT_PASSWORD and STATUS_PASSWORD in the environment.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CADDY_DIR=""; CONTAINER=""; MONITOR_ENV=""; DEMO_ENV=""; HASH_IMAGE="caddy:2.11.7"; CADDYFILE="/etc/caddy/Caddyfile"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --caddy-dir) CADDY_DIR="$2"; shift 2 ;;
    --container) CONTAINER="$2"; shift 2 ;;
    --monitor-env) MONITOR_ENV="$2"; shift 2 ;;
    --demo-env) DEMO_ENV="$2"; shift 2 ;;
    --caddyfile) CADDYFILE="$2"; shift 2 ;;
    *) echo "unknown argument $1" >&2; exit 2 ;;
  esac
done
for v in CADDY_DIR CONTAINER MONITOR_ENV DEMO_ENV; do [[ -n "${!v}" ]] || { echo "missing --${v,,}" >&2; exit 2; }; done

ask() {  # ask <label>: the password, asked twice, nothing shown
  local a b
  while true; do
    read -rsp "$1 password: " a; echo >&2
    read -rsp "$1 password again: " b; echo >&2
    [[ -n "$a" && "$a" == "$b" ]] && { printf '%s' "$a"; return; }
    echo "they differ or are empty, again" >&2
  done
}
hash() { printf '%s\n' "$1" | docker run --rm -i "$HASH_IMAGE" sh -c 'read -r p; caddy hash-password --plaintext "$p"'; }
envval() { grep -E "^$2=" "$1" | head -1 | cut -d= -f2- ; }
b64() { printf '%s' "$1" | base64 -w0; }

SPOT_PASSWORD="${SPOT_PASSWORD:-$(ask 'Demo (spot)')}"
STATUS_PASSWORD="${STATUS_PASSWORD:-$(ask 'Status and analytics (status)')}"
spot_hash=$(hash "$SPOT_PASSWORD"); status_hash=$(hash "$STATUS_PASSWORD")
analytics_auth=$(envval "$DEMO_ENV" ANALYTICS_INTERNAL_AUTH)
status_auth="$(envval "$MONITOR_ENV" MONITOR_DASHBOARD_USER):$(envval "$MONITOR_ENV" MONITOR_DASHBOARD_PASSWORD)"
[[ "$analytics_auth" == *?:?* && "$status_auth" == *?:?* ]] || { echo "the internal logins are not set in the env files" >&2; exit 1; }

target="$CADDY_DIR/spot.caddy"; new="$target.new"; old="$target.old"
umask 077
python3 - "$HERE/spot.caddy.example" "$new" "$spot_hash" "$status_hash" "$(b64 "$analytics_auth")" "$(b64 "$status_auth")" <<'PY'
import sys
src, dst, spot, status, analytics, monitor = sys.argv[1:]
text = open(src).read()
for key, value in (("__SPOT_HASH__", spot), ("__STATUS_HASH__", status), ("__ANALYTICS_AUTH_B64__", analytics), ("__STATUS_AUTH_B64__", monitor)):
    text = text.replace(key, value)
open(dst, "w").write(text)
PY
[[ ! -f "$target" ]] || cp -p "$target" "$old"
mv "$new" "$target"
if docker exec "$CONTAINER" caddy validate --config "$CADDYFILE" >/dev/null 2>&1; then
  docker exec "$CONTAINER" caddy reload --config "$CADDYFILE" >/dev/null 2>&1
  echo "[set-spot-password] validated and reloaded" >&2
else
  echo "[set-spot-password] the new file does not validate: the old one is back, Caddy was not touched" >&2
  if [[ -f "$old" ]]; then mv "$old" "$target"; else rm -f "$target"; fi
  exit 1
fi
