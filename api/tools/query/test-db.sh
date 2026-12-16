#!/usr/bin/env bash
# A throw-away PostGIS server for the DB-backed tests (app/tests/pg_fixture.py).
#
#   scripts/test-db.sh up      start it (data in memory; gone when it stops) and print the URL
#   scripts/test-db.sh url     print the URL to put into QUERY_API_TEST_DB
#   scripts/test-db.sh down    stop and remove it
#
# Settings: TEST_DB_PORT (default 55434), TEST_DB_CONTAINER (default spot-query-api-test-db),
# TEST_DB_IMAGE (default postgis/postgis:16-3.4), TEST_DB_NETWORK=host to use the host network
# where published ports cannot be reached from the host.
set -euo pipefail

PORT="${TEST_DB_PORT:-55434}"
NAME="${TEST_DB_CONTAINER:-spot-query-api-test-db}"
IMAGE="${TEST_DB_IMAGE:-postgis/postgis:16-3.4}"
PASSWORD=test
URL="postgresql://postgres:${PASSWORD}@127.0.0.1:${PORT}/postgres"

case "${1:-}" in
  up)
    # on the host network the server listens on the host's loopback only; behind -p it must
    # listen on the container's own address, which Docker forwards to (not its loopback)
    if [[ "${TEST_DB_NETWORK:-}" == host ]]; then
      network=(--network host)
      listen=127.0.0.1
    else
      network=(-p "127.0.0.1:${PORT}:${PORT}")
      listen='*'
    fi
    docker run -d --rm --name "$NAME" "${network[@]}" --tmpfs /var/lib/postgresql/data \
      -e POSTGRES_PASSWORD="$PASSWORD" "$IMAGE" \
      -c port="$PORT" -c listen_addresses="$listen" -c fsync=off >/dev/null
    for _ in $(seq 60); do
      if docker exec "$NAME" pg_isready -h 127.0.0.1 -p "$PORT" -U postgres >/dev/null 2>&1 \
         && docker exec "$NAME" psql -h 127.0.0.1 -p "$PORT" -U postgres -tAc 'SELECT 1' >/dev/null 2>&1; then
        echo "$URL"
        exit 0
      fi
      sleep 1
    done
    echo "the test database did not start; see: docker logs $NAME" >&2
    exit 1
    ;;
  url) echo "$URL" ;;
  down) docker rm -f "$NAME" >/dev/null 2>&1 || true ;;
  *) sed -n '2,11p' "$0"; exit 2 ;;
esac
