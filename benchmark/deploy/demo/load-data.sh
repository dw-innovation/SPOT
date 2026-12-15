#!/usr/bin/env bash
# Unpacks the prepared data (prepare-data.sh) into the demo's named volumes: PostGIS, Elasticsearch, the sentence model and
# the basemap. Run it once, before the first `up`, from the folder that holds pgdata.tar.gz, esdata.tar.gz, hfmodel.tar.gz
# and demo.pmtiles (or pass it as the first argument). A volume that already holds data is left alone (--force replaces).
# Then run set-passwords.sh. The same script runs here for the local test and on the server.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IN="$(cd "${1:-.}" && pwd)"
FORCE="${2:-}"
PG=$(grep -o 'postgis/postgis:[^ ]*' "$HERE/compose.yaml" | head -1)   # its image has GNU tar and is on the server anyway
(cd "$IN" && sha256sum --quiet -c SHA256SUMS) || { echo "the files in $IN do not match SHA256SUMS" >&2; exit 1; }

unpack() {  # unpack <volume> <archive> <tar flags>
  local volume=$1 archive=$2
  docker volume create "$volume" >/dev/null
  if [[ -n "$(docker run --rm -v "$volume":/data --entrypoint sh "$PG" -c 'ls -A /data')" ]]; then
    if [[ "$FORCE" != --force ]]; then echo "[load-data] $volume already holds data: left alone (--force replaces it)" >&2; return; fi
    docker run --rm -v "$volume":/data --entrypoint sh "$PG" -c 'find /data -mindepth 1 -delete'
  fi
  echo "[load-data] $archive -> $volume" >&2
  docker run --rm -v "$volume":/data -v "$IN":/in:ro --entrypoint sh "$PG" -c "tar xzf /in/$archive -C /data --numeric-owner"
}
unpack spot-demo-pgdata pgdata.tar.gz
unpack spot-demo-esdata esdata.tar.gz
docker volume create spot-demo-hfmodel >/dev/null
if [[ -z "$(docker run --rm -v spot-demo-hfmodel:/data --entrypoint sh "$PG" -c 'ls -A /data')" || "$FORCE" == --force ]]; then
  docker run --rm -v spot-demo-hfmodel:/data -v "$IN":/in:ro --entrypoint sh "$PG" -c 'tar xzf /in/hfmodel.tar.gz -C /data --strip-components=1'
fi
docker volume create spot-demo-tiles >/dev/null
docker run --rm -v spot-demo-tiles:/data -v "$IN":/in:ro --entrypoint sh "$PG" -c 'cp /in/demo.pmtiles /data/demo.pmtiles && chmod 644 /data/demo.pmtiles'
docker volume create spot-demo-mongodata >/dev/null
echo "[load-data] done; next: set-passwords.sh" >&2
