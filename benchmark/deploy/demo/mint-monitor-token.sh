#!/usr/bin/env bash
# Prints the monitor's read-only token (scope monitor, 90 days), signed with SERVICE_TOKEN_SECRET of .env, using the
# monitor image's own service_auth.py. The token goes straight into monitor.env (the line MONITOR_TOKEN=); do not paste it
# anywhere else. Usage: ./mint-monitor-token.sh >> /dev/null; or let it write the line:  ./mint-monitor-token.sh --write ../monitor/monitor.env
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# images.env beside this script (the server's <deploy-root>/spot-demo) or one folder up (deploy/ on the build machine)
IMAGES_ENV="$HERE/images.env"; [[ -f "$IMAGES_ENV" ]] || IMAGES_ENV="$HERE/../images.env"
set -a; . "$HERE/.env"; . "$IMAGES_ENV"; set +a
token=$(docker run --rm -e SERVICE_TOKEN_SECRET --entrypoint python "spot-demo/monitor:$TAG_MONITOR" e2e/service_auth.py mint --sub monitor --scope monitor --days 90)
if [[ "${1:-}" == --write ]]; then
  file="${2:?the monitor.env to write}"
  python3 - "$file" "$token" <<'PY'
import sys
path, token = sys.argv[1:]
lines = open(path).read().splitlines()
out, done = [], False
for line in lines:
    if line.startswith("MONITOR_TOKEN="):
        line, done = "MONITOR_TOKEN=" + token, True
    out.append(line)
if not done:
    out.append("MONITOR_TOKEN=" + token)
open(path, "w").write("\n".join(out) + "\n")
PY
  echo "[mint-monitor-token] written to $file (90 days)" >&2
else
  printf '%s\n' "$token"
fi
