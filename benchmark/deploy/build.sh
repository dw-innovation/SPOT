#!/usr/bin/env bash
# Builds every image of the demo and its monitor from the `lodestar` checkouts, on this machine, for x86-64:
#   deploy/build.sh [service ...]      services: tagsearch osmquery nlp chat frontend analytics monitor gate (default: all)
# Each image is tagged spot-demo/<service>:<short sha of its repository's HEAD>; the tags are written to
# deploy/images.env (git-ignored), which compose.yaml and the monitor's compose read as TAG_<SERVICE>. A checkout with
# changes to tracked files is refused: an image is the commit it says. Then `deploy/save-images.sh` writes the tarballs.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BENCH="$(cd "$HERE/.." && pwd)"
ROOT="${LODESTAR_ROOT:-$(cd "$BENCH/.." && pwd)}"
CHAT="${SPOT_CHATBOT_DIR:-$(cd "$ROOT/../Spot-Chatbot" && pwd)}"
export COMPOSE_BAKE=false DOCKER_BUILDKIT=1

declare -A REPO=([tagsearch]="$ROOT/kid2-spot-osm-tag-search-api" [osmquery]="$ROOT/kid2-spot-osm-query-api"
                 [nlp]="$ROOT/kid2-spot-central-nlp-api" [chat]="$CHAT" [frontend]="$ROOT/kid2-spot-frontend"
                 [analytics]="$ROOT/kid2-spot-analytics" [monitor]="$BENCH" [gate]="$BENCH")
ALL=(tagsearch osmquery nlp chat frontend analytics monitor gate)
WANT=("$@"); [[ ${#WANT[@]} -gt 0 ]] || WANT=("${ALL[@]}")

# Where outbound IPv6 hangs, the package hosts are pinned to their IPv4 addresses for the builds (as e2e/stack.sh does).
ADD_HOSTS=()
for host in pypi.org files.pythonhosted.org download.pytorch.org download-r2.pytorch.org deb.debian.org security.debian.org; do
  ip=$(getent ahostsv4 "$host" | awk 'NR==1 {print $1}')
  [[ -z "$ip" ]] || ADD_HOSTS+=(--add-host "$host:$ip")
done

touch "$HERE/images.env"
for svc in "${WANT[@]}"; do
  repo="${REPO[$svc]:?unknown service $svc}"
  if [[ -n "$(git -C "$repo" status --short --untracked-files=no)" ]]; then
    echo "build: $repo has changes to tracked files; commit them first" >&2; exit 1
  fi
  sha=$(git -C "$repo" rev-parse --short HEAD)
  tag="spot-demo/$svc:$sha"
  echo "[build] $svc -> $tag" >&2
  case "$svc" in
    frontend)  docker build --network host "${ADD_HOSTS[@]}" -f "$HERE/demo/frontend.Dockerfile" -t "$tag" "$repo" ;;
    analytics) docker build --network host "${ADD_HOSTS[@]}" -f "$HERE/demo/analytics.Dockerfile" -t "$tag" "$repo" ;;
    monitor)   docker build --network host "${ADD_HOSTS[@]}" -f "$HERE/monitor/Dockerfile" --build-context "frontend=$ROOT/kid2-spot-frontend" -t "$tag" "$repo" ;;
    gate)      docker build --network host -t "$tag" "$HERE/gate" ;;
    *)         docker build --network host "${ADD_HOSTS[@]}" -t "$tag" "$repo" ;;
  esac
  key="TAG_$(echo "$svc" | tr a-z A-Z)"
  grep -v "^$key=" "$HERE/images.env" > "$HERE/images.env.tmp" || true
  echo "$key=$sha" >> "$HERE/images.env.tmp"
  mv "$HERE/images.env.tmp" "$HERE/images.env"
done
echo "[build] done; tags in $HERE/images.env" >&2
