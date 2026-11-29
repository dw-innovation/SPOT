#!/usr/bin/env bash
# Sets the visitors' two passwords (the demo, and status with analytics) and writes the demo's site blocks. The passwords
# are kept as bcrypt hashes only, in the password page's secrets file (`<gate-dir>/secrets/gate.secrets`, with the cookie
# key; see ../gate); the site blocks go to the untracked `spot.caddy` in the front door's Caddy directory and hold the two internal
# logins (monitor dashboard, analytics: read from the env files, written as base64, never printed), no password hash.
# It asks for each password twice and shows nothing. Then it validates the whole Caddyfile and reloads Caddy (a reload,
# never a restart); if the new site blocks do not validate, the old files are put back and Caddy is not touched.
#
#   set-spot-password.sh --caddy-dir <front-door-caddy-dir> --container <front-door-container> --gate-dir <deploy-root>/spot-gate \
#       --monitor-env <deploy-root>/spot-monitor/monitor.env --demo-env <deploy-root>/spot-demo/.env
# Keep the passwords as they are, taking their hashes from an earlier spot.caddy (the one with Caddy's basic_auth):
#       ... --hashes-from <front-door-caddy-dir>/spot.caddy.before-gate
# Keep them from the gate's own secrets file (only the site blocks are written again): --hashes-from <gate-dir>/secrets/gate.secrets
# For a test without prompts: SPOT_PASSWORD and STATUS_PASSWORD in the environment.
# A new password ends the visitors' cookies of that site (the hash is part of what the cookie signs).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CADDY_DIR=""; CONTAINER=""; GATE_DIR=""; MONITOR_ENV=""; DEMO_ENV=""; HASHES_FROM=""
HASH_IMAGE="caddy:2.11.7"; CADDYFILE="/etc/caddy/Caddyfile"; GATE_UID=10001
while [[ $# -gt 0 ]]; do
  case "$1" in
    --caddy-dir) CADDY_DIR="$2"; shift 2 ;;
    --container) CONTAINER="$2"; shift 2 ;;
    --gate-dir) GATE_DIR="$2"; shift 2 ;;
    --monitor-env) MONITOR_ENV="$2"; shift 2 ;;
    --demo-env) DEMO_ENV="$2"; shift 2 ;;
    --hashes-from) HASHES_FROM="$2"; shift 2 ;;
    --caddyfile) CADDYFILE="$2"; shift 2 ;;
    --gate-uid) GATE_UID="$2"; shift 2 ;;
    *) echo "unknown argument $1" >&2; exit 2 ;;
  esac
done
for v in CADDY_DIR CONTAINER GATE_DIR MONITOR_ENV DEMO_ENV; do [[ -n "${!v}" ]] || { echo "missing --${v,,}" >&2; exit 2; }; done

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
is_bcrypt() { [[ "$1" =~ ^\$2[aby]\$[0-9]{2}\$[./A-Za-z0-9]{53}$ ]]; }

secrets_dir="$GATE_DIR/secrets"; secrets="$secrets_dir/gate.secrets"
if [[ -n "$HASHES_FROM" ]]; then
  [[ -r "$HASHES_FROM" ]] || { echo "cannot read $HASHES_FROM" >&2; exit 1; }
  if grep -Eq '^[[:space:]]*basic_auth[[:space:]]*\{' "$HASHES_FROM"; then
    # an earlier spot.caddy: the hash in the first basic_auth is the demo's, the one in the second the status page's
    mapfile -t found < <(awk '/^[[:space:]]*basic_auth[[:space:]]*\{/ {getline; print $2}' "$HASHES_FROM")
  else
    # the gate's secrets file: one `site hash` line per site
    mapfile -t found < <(awk '$1 == "spot" {print $2}' "$HASHES_FROM"; awk '$1 == "status" {print $2}' "$HASHES_FROM")
  fi
  [[ ${#found[@]} -eq 2 ]] || { echo "expected two hashes in $HASHES_FROM, found ${#found[@]}" >&2; exit 1; }
  spot_hash="${found[0]}"; status_hash="${found[1]}"
else
  SPOT_PASSWORD="${SPOT_PASSWORD:-$(ask 'Demo (spot)')}"
  STATUS_PASSWORD="${STATUS_PASSWORD:-$(ask 'Status and analytics (status)')}"
  spot_hash=$(hash "$SPOT_PASSWORD"); status_hash=$(hash "$STATUS_PASSWORD")
fi
is_bcrypt "$spot_hash" && is_bcrypt "$status_hash" || { echo "the password hashes are not bcrypt hashes" >&2; exit 1; }
cookie_secret=$( [[ -f "$secrets" ]] && awk '$1 == "secret" {print $2}' "$secrets" || true)
[[ ${#cookie_secret} -ge 32 ]] || cookie_secret=$(openssl rand -hex 32)

analytics_auth=$(envval "$DEMO_ENV" ANALYTICS_INTERNAL_AUTH)
status_auth="$(envval "$MONITOR_ENV" MONITOR_DASHBOARD_USER):$(envval "$MONITOR_ENV" MONITOR_DASHBOARD_PASSWORD)"
[[ "$analytics_auth" == *?:?* && "$status_auth" == *?:?* ]] || { echo "the internal logins are not set in the env files" >&2; exit 1; }

umask 077
# the gate's secrets: written next to the old one, then swapped in (the gate reads the file again when it changes)
mkdir -p "$secrets_dir"
printf 'secret %s\nspot %s\nstatus %s\n' "$cookie_secret" "$spot_hash" "$status_hash" > "$secrets.new"
[[ ! -f "$secrets" ]] || cp -p "$secrets" "$secrets.old"
chown "$GATE_UID:$GATE_UID" "$secrets_dir" "$secrets.new" 2>/dev/null || true
chmod 700 "$secrets_dir"; chmod 600 "$secrets.new"
mv "$secrets.new" "$secrets"

target="$CADDY_DIR/spot.caddy"; new="$target.new"; old="$target.old"
python3 - "$HERE/spot.caddy.example" "$new" "$(b64 "$analytics_auth")" "$(b64 "$status_auth")" <<'PY'
import sys
src, dst, analytics, monitor = sys.argv[1:]
text = open(src).read()
for key, value in (("__ANALYTICS_AUTH_B64__", analytics), ("__STATUS_AUTH_B64__", monitor)):
    text = text.replace(key, value)
assert "__" not in "".join(line for line in text.splitlines() if not line.lstrip().startswith("#")), "a placeholder is left"
open(dst, "w").write(text)
PY
[[ ! -f "$target" ]] || cp -p "$target" "$old"
mv "$new" "$target"
if docker exec "$CONTAINER" caddy validate --config "$CADDYFILE" >/dev/null 2>&1; then
  docker exec "$CONTAINER" caddy reload --config "$CADDYFILE" >/dev/null 2>&1
  echo "[set-spot-password] validated and reloaded" >&2
else
  echo "[set-spot-password] the new site blocks do not validate: the old files are back, Caddy was not touched" >&2
  if [[ -f "$old" ]]; then mv "$old" "$target"; else rm -f "$target"; fi
  if [[ -f "$secrets.old" ]]; then mv "$secrets.old" "$secrets"; fi
  exit 1
fi
