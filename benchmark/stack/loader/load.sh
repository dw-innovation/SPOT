#!/bin/sh
# The SPOT loader (README.md). Connection settings come from the libpq variables PGHOST, PGPORT,
# PGUSER, PGPASSWORD and PGDATABASE (read by osm2pgsql and psql alike).
#
#   load [file.osm.pbf ...]   import the files (default: $PBF_PATH, several separated by spaces) into
#                             `planet` with spot_loader.lua, then sql/speed.sql, ANALYZE and the stamp
#   sql                       only sql/speed.sql and ANALYZE again (safe to repeat)
#   version                   the loader's version (a hash of its files, the SQL without its comment lines) and osm2pgsql's
#   osm2pgsql ...             osm2pgsql with these arguments
#
# Settings:
#   LOADER_PROCESSES   osm2pgsql's --number-processes (default 4)
#   LOADER_SLIM        auto (default): slim mode (--slim --drop, node locations on disk instead of in
#                      memory) when the input is larger than LOADER_SLIM_ABOVE_MB (default 2048); on; off
#   LOADER_CACHE_MB    osm2pgsql's --cache in slim mode (default 4096)
#   LOADER_FLAT_NODES  a file for the node locations in slim mode (--flat-nodes; worth it above about a
#                      third of the planet), on a volume with room for it
#   SPOT_LOADER_OTHER_RELATIONS   collection (default) or skip: relations that are no multipolygon,
#                      boundary, route or waterway (spot_loader.lua)
set -eu

HERE=/loader
FILES="load.sh spot_loader.lua sql/speed.sql"

# the SQL's comment lines are left out: a comment edit loads nothing again
loader_version() { (cd "$HERE" && { cat load.sh spot_loader.lua; grep -v '^[[:space:]]*--' sql/speed.sql; } | sha256sum | cut -c1-16); }

log() { printf '[loader] %s\n' "$*" >&2; }

run_sql() {
    log "speed indexes (sql/speed.sql) ..."
    psql -v ON_ERROR_STOP=1 -q -f "$HERE/sql/speed.sql"
    psql -v ON_ERROR_STOP=1 -q -c 'ANALYZE planet' -c 'ANALYZE planet_members'
}

stamp() {  # stamp <seconds> <files>: what loaded this database, read by stack.sh and spotdb.py
    psql -v ON_ERROR_STOP=1 -q \
        -v version="$(loader_version)" -v osm2pgsql="$(osm2pgsql --version 2>&1 | head -1)" \
        -v seconds="$1" -v inputs="$2" -v other="${SPOT_LOADER_OTHER_RELATIONS:-collection}" <<'SQL'
CREATE TABLE IF NOT EXISTS spot_loader (key text PRIMARY KEY, value text NOT NULL);
TRUNCATE spot_loader;
INSERT INTO spot_loader VALUES
    ('loader_version', :'version'), ('osm2pgsql', :'osm2pgsql'), ('seconds', :'seconds'),
    ('inputs', :'inputs'), ('other_relations', :'other'), ('finished', to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'));
SQL
}

cmd_load() {
    files="$*"
    [ -n "$files" ] || files="${PBF_PATH:-}"
    [ -n "$files" ] || { log "no input: give the .osm.pbf files or set PBF_PATH"; exit 2; }
    total=0
    inputs=""
    for f in $files; do
        [ -r "$f" ] || { log "cannot read $f"; exit 2; }
        size=$(stat -c %s "$f")
        total=$((total + size))
        inputs="$inputs$(basename "$f") $(sha256sum "$f" | cut -c1-16) $size; "
    done
    # A view called planet belongs to another importer: stop rather than replace it.
    kind=$(psql -tAq -c "SELECT relkind FROM pg_class WHERE oid = to_regclass('public.planet')")
    if [ -n "$kind" ] && [ "$kind" != r ]; then
        log "public.planet exists and is not a table (relkind $kind): drop it first or use another database"; exit 2
    fi
    psql -v ON_ERROR_STOP=1 -q -c 'CREATE EXTENSION IF NOT EXISTS postgis' -c 'DROP TABLE IF EXISTS spot_loader'
    slim=""
    case "${LOADER_SLIM:-auto}" in
        on) slim=1 ;;
        off) slim="" ;;
        *) [ "$total" -gt $(( ${LOADER_SLIM_ABOVE_MB:-2048} * 1024 * 1024 )) ] && slim=1 ;;
    esac
    set -- --create --output flex --style "$HERE/spot_loader.lua" --number-processes "${LOADER_PROCESSES:-4}"
    if [ -n "$slim" ]; then
        set -- "$@" --slim --drop --cache "${LOADER_CACHE_MB:-4096}"
        [ -n "${LOADER_FLAT_NODES:-}" ] && set -- "$@" --flat-nodes "$LOADER_FLAT_NODES"
        log "slim mode ($((total / 1048576)) MB of input)"
    fi
    log "loading $files ($((total / 1048576)) MB) with loader $(loader_version) ..."
    start=$(date +%s)
    # shellcheck disable=SC2086
    osm2pgsql "$@" $files
    run_sql
    seconds=$(( $(date +%s) - start ))
    stamp "$seconds" "$inputs"
    log "done in $seconds s:"
    psql -tAq -c "SELECT primitive_type || ' ' || GeometryType(geom) || ' ' || count(*) FROM planet GROUP BY primitive_type, GeometryType(geom) ORDER BY 1" >&2
}

case "${1:-load}" in
    load) [ $# -gt 0 ] && shift; cmd_load "$@" ;;
    sql) run_sql ;;
    version) echo "loader $(loader_version)"; osm2pgsql --version 2>&1 | head -1 ;;
    osm2pgsql) shift; exec osm2pgsql "$@" ;;
    *.pbf|*.osm|*.osm.bz2|*.o5m) cmd_load "$@" ;;
    *) sed -n '2,20p' "$0"; exit 2 ;;
esac
