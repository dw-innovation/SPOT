#!/usr/bin/env bash
# After load-data.sh and before the first full start: replaces the throw-away passwords of the prepared PostGIS and
# Elasticsearch data (prepare-data.sh) with PG_PASSWORD and ES_PASSWORD of .env. Nothing is printed. Run from this folder:
#   ./set-passwords.sh        (starts db and es if they are not running)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"
PREP_PASSWORD="${PREP_PASSWORD:-spot-demo-prep-only}"
set -a; . ./.env; set +a
DC=(docker compose --env-file .env --env-file ../images.env -f compose.yaml)
"${DC[@]}" up -d --no-deps db es
until "${DC[@]}" exec -T db pg_isready -q -U postgres; do sleep 2; done
# the role's password: over the container's local socket, which the image trusts
printf "ALTER ROLE postgres PASSWORD '%s';\n" "$PG_PASSWORD" | "${DC[@]}" exec -T db psql -U postgres -q
until "${DC[@]}" exec -T es curl -sf -o /dev/null -u "elastic:$PREP_PASSWORD" http://127.0.0.1:9200/_cluster/health 2>/dev/null \
   || "${DC[@]}" exec -T es curl -sf -o /dev/null -u "elastic:$ES_PASSWORD" http://127.0.0.1:9200/_cluster/health 2>/dev/null; do sleep 3; done
if "${DC[@]}" exec -T es curl -sf -o /dev/null -u "elastic:$PREP_PASSWORD" http://127.0.0.1:9200/_cluster/health 2>/dev/null; then
  printf '{"password":"%s"}' "$ES_PASSWORD" | "${DC[@]}" exec -T es curl -sf -X POST -u "elastic:$PREP_PASSWORD" \
    -H 'Content-Type: application/json' -d @- http://127.0.0.1:9200/_security/user/elastic/_password >/dev/null
fi
"${DC[@]}" exec -T es curl -sf -o /dev/null -u "elastic:$ES_PASSWORD" http://127.0.0.1:9200/_cluster/health && echo "[set-passwords] done" >&2
