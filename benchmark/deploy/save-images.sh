#!/usr/bin/env bash
# Writes every image of the demo and its monitor as <name>.tar.gz (for `gunzip | docker load` on the server) and SHA256SUMS,
# under $OUT (default: the work folder's session36a/images). The pipeline's own images are the tags of images.env; the
# pinned PostGIS, Elasticsearch and MongoDB images come from demo/compose.yaml; the server has the Caddy image already.
#   save-images.sh [folder]
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-${DEMO_DATA_OUT:-$(cd "$HERE/../../../Spot-Chatbot" && pwd)/data/work/session36a}/images}"
. "$HERE/images.env"
mkdir -p "$OUT"
images=("spot-demo/tagsearch:$TAG_TAGSEARCH" "spot-demo/osmquery:$TAG_OSMQUERY" "spot-demo/nlp:$TAG_NLP" "spot-demo/chat:$TAG_CHAT"
        "spot-demo/frontend:$TAG_FRONTEND" "spot-demo/analytics:$TAG_ANALYTICS" "spot-demo/monitor:$TAG_MONITOR")
[[ -z "${TAG_GATE:-}" ]] || images+=("spot-demo/gate:$TAG_GATE")
while read -r image; do images+=("$image"); done < <(grep -E '^ +image: (postgis/|docker.elastic.co/|mongo:)' "$HERE/demo/compose.yaml" | awk '{print $2}' | sort -u)
for image in "${images[@]}"; do
  file="$OUT/$(echo "$image" | tr '/:@' '___' | cut -c1-80).tar.gz"
  echo "[save-images] $image -> $(basename "$file")" >&2
  docker save "$image" | gzip -1 > "$file"
done
(cd "$OUT" && sha256sum ./*.tar.gz > SHA256SUMS && ls -l --block-size=M ./*.tar.gz | awk '{print $5, $9}')
