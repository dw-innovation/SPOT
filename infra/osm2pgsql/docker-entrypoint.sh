#!/bin/sh
# SPOT import. Connection settings come from the libpq variables PGHOST, PGPORT, PGUSER,
# PGPASSWORD and PGDATABASE (read by both osm2pgsql and psql).
#
#   (no arguments)   import $PBF_PATH (one or more files, separated by spaces) with
#                    $LUA_SCRIPT_PATH, then run $PLANET_SQL (the planet view and its indexes)
#   planet-sql       only run $PLANET_SQL and $SPEED_SQL
#   speed-sql        only run $SPEED_SQL (the indexes of the query API's speed work; again after
#                    a change of its list of name keys, or on a database imported without it)
#   anything else    osm2pgsql with these arguments, as before (e.g. --version, or -H ... -d ...)
set -eu

case "${1:-}" in
    "") ;;
    planet-sql) psql -v ON_ERROR_STOP=1 -q -f "$PLANET_SQL"
                if [ -n "${SPEED_SQL:-}" ]; then exec psql -v ON_ERROR_STOP=1 -q -f "$SPEED_SQL"; fi
                exit 0 ;;
    speed-sql) exec psql -v ON_ERROR_STOP=1 -q -f "${SPEED_SQL:-/sql/speed.sql}" ;;
    # A leading "osm2pgsql" is dropped: `image osm2pgsql --version` is `image --version`.
    osm2pgsql) shift; exec osm2pgsql "$@" ;;
    *) exec osm2pgsql "$@" ;;
esac

# The view depends on the tables that osm2pgsql drops and creates again.
psql -v ON_ERROR_STOP=1 -q -c 'DROP VIEW IF EXISTS planet'
# PBF_PATH may name several files: split it on purpose.
# shellcheck disable=SC2086
osm2pgsql --create --number-processes "$OSM2PGSQL_PROCESSES" --output flex --style "$LUA_SCRIPT_PATH" $PBF_PATH
psql -v ON_ERROR_STOP=1 -q -f "$PLANET_SQL"
# the indexes the query API's speed work uses (empty SPEED_SQL: none)
if [ -n "${SPEED_SQL:-}" ]; then
    psql -v ON_ERROR_STOP=1 -q -f "$SPEED_SQL"
fi
