#!/usr/bin/env bash
# Prepares the demo's data on THIS machine (never on the server): ready-to-use data directories of PostGIS (osm_full of the
# small extracts, all tags, the speed, name and opening-hours objects of the benchmark's loader) and of Elasticsearch (the
# tag search's bundle and colour indexes), the sentence model and a checksum list, under $OUT:
#   pgdata.tar.gz  esdata.tar.gz  hfmodel.tar.gz  demo.pmtiles (made by tiles.sh)  SHA256SUMS
# The server only unpacks them (load-data.sh). The data directories are made with the same pinned images and the demo's
# settings, with throw-away passwords (PREP_PASSWORD below) that set-passwords.sh replaces on the server.
#
#   deploy/demo/prepare-data.sh        needs the Lodestar stack's database running (osm_full loaded: ./bench stack up)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${LODESTAR_ROOT:-$(cd "$HERE/../../.." && pwd)}"
WORK="${LODESTAR_WORK:-$(cd "$ROOT/../Spot-Chatbot" && pwd)/data/work}"
OUT="${DEMO_DATA_OUT:-$WORK/session36a}"
PREP_PASSWORD="${PREP_PASSWORD:-spot-demo-prep-only}"
SOURCE_DB="${SOURCE_DB:-spot-lodestar-db}"                 # the container that holds osm_full
PG=$(grep -o 'postgis/postgis:[^ ]*' "$HERE/compose.yaml" | head -1)
ES=$(grep -o 'docker.elastic.co/elasticsearch/elasticsearch:[^ ]*' "$HERE/compose.yaml" | head -1)
INDEXER=python:3.12-slim-bookworm   # runs the index tools of the API (api/tools/build_index, their own requirements)
NET=spot-demo-prep
HF="${LODESTAR_HF_HUB:-$HOME/.cache/huggingface/hub}/models--sentence-transformers--all-mpnet-base-v2"
INDEX_FILE="${LODESTAR_TAG_INDEX:-$ROOT/api/data/tagsearch/datasets/imr-tag-search-indices.jsonl}"
log() { printf '[prepare-data] %s\n' "$*" >&2; }
mkdir -p "$OUT"

cleanup() { docker rm -f spot-demo-prep-db spot-demo-prep-es >/dev/null 2>&1 || true; docker network rm "$NET" >/dev/null 2>&1 || true; }
trap cleanup EXIT
cleanup
docker volume rm -f spot-demo-prep-pg spot-demo-prep-es >/dev/null
docker network create "$NET" >/dev/null

# --- PostGIS: restore osm_full from the Lodestar stack's database, with the demo's settings ---------------------------
log "PostGIS: dump of osm_full from $SOURCE_DB, restored under the demo's settings"
docker run -d --name spot-demo-prep-db --network "$NET" --shm-size 256m -e POSTGRES_PASSWORD="$PREP_PASSWORD" \
  -v spot-demo-prep-pg:/var/lib/postgresql/data "$PG" \
  postgres -c shared_buffers=256MB -c effective_cache_size=768MB -c work_mem=16MB -c maintenance_work_mem=512MB \
           -c max_wal_size=512MB -c checkpoint_timeout=15min -c max_connections=40 -c jit=off >/dev/null
until docker exec spot-demo-prep-db pg_isready -q -U postgres 2>/dev/null; do sleep 2; done
sleep 3
docker exec spot-demo-prep-db psql -U postgres -qc "CREATE DATABASE osm_full"
start=$(date +%s)
docker exec "$SOURCE_DB" pg_dump -h 127.0.0.1 -p 55433 -U postgres -Fc osm_full \
  | docker exec -i spot-demo-prep-db pg_restore -U postgres -d osm_full --no-owner 2>&1 | grep -v 'already exists' | head -20 || true
log "restored in $(( $(date +%s) - start )) s"
docker exec spot-demo-prep-db psql -U postgres -d osm_full -qc "ANALYZE" -c "CHECKPOINT"
docker exec spot-demo-prep-db psql -U postgres -d osm_full -tAc \
  "select 'planet', count(*) from planet; select 'indexes', count(*) from pg_indexes where schemaname='public'; select 'spot_open_at', count(*) from pg_proc where proname='spot_open_at'"
docker stop -t 120 spot-demo-prep-db >/dev/null
log "PostGIS: packing"
docker run --rm -v spot-demo-prep-pg:/data:ro -v "$OUT":/out --entrypoint sh "$PG" -c 'tar czf /out/pgdata.tar.gz --numeric-owner -C /data .'

# --- Elasticsearch: the tag search's indexes, filled with the tag search's own scripts -----------------------------
log "Elasticsearch: indexing $(wc -l < "$INDEX_FILE") rows with heap 512m"
docker run -d --name spot-demo-prep-es --network "$NET" --network-alias es --user 1000:1000 \
  -e discovery.type=single-node -e xpack.security.enabled=true -e ELASTIC_PASSWORD="$PREP_PASSWORD" -e ES_JAVA_OPTS="-Xms512m -Xmx512m" \
  -v spot-demo-prep-es:/usr/share/elasticsearch/data "$ES" >/dev/null
until docker exec spot-demo-prep-es curl -sf -o /dev/null -u "elastic:$PREP_PASSWORD" "http://127.0.0.1:9200/_cluster/health?wait_for_status=yellow&timeout=2s" 2>/dev/null; do sleep 3; done
start=$(date +%s)
docker run --rm --network "$NET" -w /api -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONPATH=.:tools \
  -e SEARCH_ENGINE_HOST=http://es:9200 -e SEARCH_ENGINE_PASSWORD="$PREP_PASSWORD" -e SERVICE_TOKEN_SECRET=prep-only-not-used-anywhere \
  -e SENT_TRANSFORMER=/hfmodel/snapshots/e8c3b32edf5434bc2275fc9bab85f82640a19130 -e MANUAL_MAPPING=manual_mapping_v5 -e COLOR_MAPPING=color_mappings \
  -e HF_HUB_OFFLINE=1 -e TRANSFORMERS_OFFLINE=1 \
  -v "$HF":/hfmodel:ro -v "$ROOT/api":/api:ro -v "$INDEX_FILE":/e2e/manual_mapping.jsonl:ro \
  --entrypoint sh "$INDEXER" -c 'pip install -q --index-url https://download.pytorch.org/whl/cpu torch && pip install -q -r tools/build_index/requirements.txt && python -m build_index.index --index_manual_mappings --index_name manual_mapping_v5 --fpath /e2e/manual_mapping.jsonl --config_settings data/tagsearch/es_configs/manual_mapping/settings.json --config_mappings data/tagsearch/es_configs/manual_mapping/mappings.json && python -m build_index.index_colors' > "$OUT/index.log" 2>&1 \
  || { tail -20 "$OUT/index.log" >&2; exit 1; }
log "indexed in $(( $(date +%s) - start )) s"
docker exec spot-demo-prep-es curl -sf -u "elastic:$PREP_PASSWORD" -X POST "http://127.0.0.1:9200/_refresh" >/dev/null
docker exec spot-demo-prep-es curl -sf -u "elastic:$PREP_PASSWORD" "http://127.0.0.1:9200/_cat/indices?h=index,docs.count,store.size"
docker stop -t 60 spot-demo-prep-es >/dev/null
docker run --rm -v spot-demo-prep-es:/data:ro -v "$OUT":/out --entrypoint sh "$PG" -c 'tar czf /out/esdata.tar.gz --numeric-owner -C /data .'

# --- the sentence model and the checksums -------------------------------------------------------------------------------
log "model and checksums"
tar czf "$OUT/hfmodel.tar.gz" --owner=0 --group=0 -C "$(dirname "$HF")" "$(basename "$HF")"
(cd "$OUT" && sha256sum pgdata.tar.gz esdata.tar.gz hfmodel.tar.gz $(ls demo.pmtiles 2>/dev/null) > SHA256SUMS && cat SHA256SUMS && ls -l --block-size=M pgdata.tar.gz esdata.tar.gz hfmodel.tar.gz)
cleanup
docker volume rm -f spot-demo-prep-pg spot-demo-prep-es >/dev/null
log "done: $OUT"
