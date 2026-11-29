#!/usr/bin/env bash
# After load-data.sh and before the first full start: replaces the throw-away password of the prepared PostGIS data
# (prepare-data.sh) with PG_PASSWORD of .env. Nothing is printed. Elasticsearch needs no step: its elastic user takes ES_PASSWORD
# as the bootstrap password at every start (the prepared index holds no password). Run from this folder:
#   ./set-passwords.sh        (starts db if it is not running)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"
set -a; . ./.env; set +a
# images.env beside this script (the server's <deploy-root>/spot-demo) or one folder up (deploy/ on the build machine)
IMAGES_ENV=images.env; [[ -f "$IMAGES_ENV" ]] || IMAGES_ENV=../images.env
DC=(docker compose --env-file .env --env-file "$IMAGES_ENV" -f compose.yaml)
"${DC[@]}" up -d --no-deps db
until "${DC[@]}" exec -T db pg_isready -q -U postgres; do sleep 2; done
# the role's password: over the container's local socket, which the image trusts
printf "ALTER ROLE postgres PASSWORD '%s';\n" "$PG_PASSWORD" | "${DC[@]}" exec -T db psql -U postgres -q
echo "[set-passwords] done" >&2
