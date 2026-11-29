#!/usr/bin/env bash
# The basemap of the demo region (decision K): a PMTiles extract of Protomaps' daily build for the two small extracts'
# regions (the Cologne district and North Macedonia), zoom 0-14, about 270 MB. Made on this machine, polite: about 150 requests.
#   deploy/demo/tiles.sh [build date, e.g. 20261128] [output folder]
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILD="${1:?the build date, for example 20261128 (https://build.protomaps.com/<date>.pmtiles)}"
OUT="${2:-$PWD}"
mkdir -p "$OUT"
cp "$HERE/region.geojson" "$OUT/region.geojson"
docker run --rm -v "$OUT":/w protomaps/go-pmtiles:v1.31.2 extract "https://build.protomaps.com/$BUILD.pmtiles" /w/demo.pmtiles --region=/w/region.geojson --maxzoom=14
docker run --rm -v "$OUT":/w protomaps/go-pmtiles:v1.31.2 show /w/demo.pmtiles | head -12
