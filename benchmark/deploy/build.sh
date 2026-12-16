#!/usr/bin/env bash
# Builds every image of the demo and its monitor from this repository's folders, on this machine, for x86-64:
#   deploy/build.sh [service ...]      services: api frontend analytics monitor gate (default: all)
# Each image is tagged spot-demo/<service>:<short sha of the repository's HEAD>; the tags are written to
# deploy/images.env (git-ignored), which compose.yaml and the monitor's compose read as TAG_<SERVICE>. A checkout with
# changes to tracked files is refused: an image is the commit it says. Then `deploy/save-images.sh` writes the tarballs.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BENCH="$(cd "$HERE/.." && pwd)"
ROOT="${LODESTAR_ROOT:-$(cd "$BENCH/.." && pwd)}"   # the repository's root
export COMPOSE_BAKE=false DOCKER_BUILDKIT=1

# the folder each image is built from (api/ has its own Dockerfile; the folders' own state decides the tag, the repository's HEAD)
declare -A REPO=([api]="$ROOT/api" [frontend]="$ROOT/frontend"
                 [analytics]="$ROOT/analytics" [monitor]="$BENCH" [gate]="$BENCH")
ALL=(api frontend analytics monitor gate)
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
    monitor)   docker build --network host "${ADD_HOSTS[@]}" -f "$HERE/monitor/Dockerfile" --build-context "frontend=$ROOT/frontend" -t "$tag" "$repo" ;;
    gate)      docker build --network host -t "$tag" "$HERE/gate" ;;
    # the demo has the photo search on (compose.yaml): its two libraries go into the API's image
    api)       docker build --network host "${ADD_HOSTS[@]}" --build-arg IMAGE_UPLOAD=on -t "$tag" "$repo" ;;
    *)         docker build --network host "${ADD_HOSTS[@]}" -t "$tag" "$repo" ;;
  esac
  key="TAG_$(echo "$svc" | tr a-z A-Z)"
  grep -v "^$key=" "$HERE/images.env" > "$HERE/images.env.tmp" || true
  echo "$key=$sha" >> "$HERE/images.env.tmp"
  mv "$HERE/images.env.tmp" "$HERE/images.env"
done
echo "[build] done; tags in $HERE/images.env" >&2
