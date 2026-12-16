"""Fetch once, score locally: for each dev image and each candidate
entity any variant might use, fetch that entity's elements (coordinates, `out center` for ways and
relations) in the image's 4 km box through Overpass **once**, and cache them on disk. Every variant
of the entity-selection rule and of the pair/triple combinations with "near"
is then scored **offline** from these cached element lists in milliseconds, with no
further network calls: the count in the box, the distance to the true spot, and set intersection or
proximity between two entities' points.

Why this exists: an earlier run re-ran the Overpass hit test once per variant, each call 30-75 s or a
timeout, so trying several variants never finished in one go. Fetching each entity once and
re-scoring from the cached points is the fix.

One cache file per (image id, entity name), under `data/work/images/cache/entities/<image id>/
<entity key>.json`: `{"name", "tags", "n_results", "points": [[lat, lon, osm_name], ...]}` (points
capped at `MAX_POINTS_STORED` to keep files small; `n_results` is the true count, used for the
"fewest results" ranking even when points are capped; `osm_name` is the element's own OSM `name`
tag or null, fetched alongside the coordinates at no extra request, for the visible-text
variant and the name filter). A box with more results than `MAX_POINTS_STORED` stores
only that many — `n_results` is still exact (from Overpass's own `out count`), so the cap never
changes which entity looks rarer.

`offline_is_hit` reproduces `image_lab.score.is_hit` exactly from a cached entity's points (checked
against the result rows of a live run in `--check-against`): same nearest distance, same hit /
loose_hit / n_results. `offline_near` scores two entities combined with a "near" radius: the points
of entity A that have some point of entity B within the radius, then the same hit test on that
reduced set (this is what a chat `near` relation keeps).

Command line:
    python -m spot_api.chat.image_lab.entity_cache fetch --truth truth.jsonl --split dev \
        --candidates candidates.json --cap 12
        # candidates.json: {"<image id>": ["cafe", "bench", ...], ...} (built
        # from the scenes already on disk: each image's key_objects first, then objects, capped).
    python -m spot_api.chat.image_lab.entity_cache check --truth … --results scenes.jsonl
        # scores 3-5 images offline and compares with the result rows' own hit / n_results.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .commons import USER_AGENT, WORK, prefer_ipv4
from .osm_check import bundle_tags, overpass_filters
from .score import distance_m, is_hit

CACHE = WORK / "cache" / "entities"
MAX_POINTS_STORED = 500
# Endpoints tried in order (a second public Overpass instance under the same rules);
# overpass-api.de first, two more public mirrors as the fallback when it
# is busy, rate-limited or mid-reload (observed on all three at different times).
ENDPOINTS = ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter",
            "https://maps.mail.ru/osm/tools/overpass/api/interpreter")
_last = 0.0


def entity_key(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()[:24]


def cache_path(image_id: str, name: str) -> Path:
    return CACHE / image_id / f"{entity_key(name)}.json"


def _fetch_batch(south: float, west: float, north: float, east: float, entities: list[tuple[str, list[str]]],
                 timeout: int = 120, endpoints: tuple[str, ...] = ENDPOINTS, attempts: int = 3,
                 request_timeout: float | None = None) -> list[dict] | None:
    """One Overpass call for several entities of one image's box: each entity's filters OR-ed
    together, `out count` then `out center` per entity, in order, so the answer can be split back
    up without a second request. Returns `[{"n_results": int, "points": [[lat, lon], ...]}, ...]`
    in the same order as `entities`, or None if every endpoint failed. The chat's image path (one turn has
    under a minute) passes one endpoint, one attempt and a short `request_timeout`; the defaults are the lab's."""
    global _last
    prefer_ipv4()
    parts = []
    for i, (_, filters) in enumerate(entities):
        union = "".join(f"nwr{f}({south},{west},{north},{east});" for f in filters)
        parts.append(f"({union})->.e{i};.e{i} out count;.e{i} out center tags {MAX_POINTS_STORED};")
    query = f"[out:json][timeout:{timeout}];" + "".join(parts)
    for endpoint in endpoints:
        for attempt in range(attempts):
            wait = 1.05 - (time.monotonic() - _last)
            if wait > 0:
                time.sleep(wait)
            request = urllib.request.Request(
                endpoint, data=urllib.parse.urlencode({"data": query}).encode(),
                headers={"User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(request, timeout=request_timeout or timeout + 15) as response:
                    raw = response.read()
                _last = time.monotonic()
                data = json.loads(raw)
                break
            except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
                _last = time.monotonic()
                if attempts > 1:
                    time.sleep(5 * (attempt + 1))
        else:
            continue  # this endpoint failed 3 times: try the next one
        els = data.get("elements", [])
        out, i = [], 0
        malformed = False
        for _ in entities:
            if i >= len(els) or els[i].get("type") != "count":
                malformed = True
                break
            n = int(els[i]["tags"]["total"])
            i += 1
            points = []
            while i < len(els) and els[i].get("type") != "count":
                el = els[i]
                osm_name = (el.get("tags") or {}).get("name")
                if "lat" in el:
                    points.append([el["lat"], el["lon"], osm_name])
                elif "center" in el:
                    points.append([el["center"]["lat"], el["center"]["lon"], osm_name])
                i += 1
            out.append({"n_results": n, "points": points})
        if malformed:
            continue  # the answer did not parse as expected (an HTML error page, a truncated
                      # response): try the next endpoint rather than returning a wrong split.
        return out
    return None  # every endpoint failed, or every answer was malformed


def fetch_image(image_id: str, lat: float, lon: float, candidates: list[str], descriptors,
                box_around, done: set[str], **fetch_kwargs) -> dict[str, dict]:
    """Fetches every candidate of one image not already cached, one Overpass call for the whole
    image (all its missing candidates at once, cheaper than one call per entity), and writes each
    entity's own cache file. Returns {name: cache row} for every candidate (cached or fresh).
    `fetch_kwargs` go to `_fetch_batch` (the chat's endpoint, attempts and time limit); `batch` replaces
    `_fetch_batch` itself (the chat's counts from SPOT's query API, the same answer format)."""
    batch = fetch_kwargs.pop("batch", None) or _fetch_batch
    south, west, north, east = box_around(lat, lon)
    to_fetch = []
    results: dict[str, dict] = {}
    for name in candidates:
        key = entity_key(name)
        if key in done:
            path = cache_path(image_id, name)
            if path.exists():
                results[name] = json.loads(path.read_text())
                continue
        tags = bundle_tags(descriptors, name)
        filters = overpass_filters(tags) if tags else []
        if not filters:
            results[name] = {"name": name, "tags": tags, "n_results": 0, "points": []}
            continue
        to_fetch.append((name, filters))
    if to_fetch:
        answer = batch(south, west, north, east, to_fetch, **fetch_kwargs)
        if answer is None:
            raise RuntimeError(f"Overpass did not answer for {image_id} ({len(to_fetch)} entities)")
        CACHE.joinpath(image_id).mkdir(parents=True, exist_ok=True)
        for (name, _filters), row in zip(to_fetch, answer):
            cached = {"name": name, "tags": bundle_tags(descriptors, name), **row}
            cache_path(image_id, name).write_text(json.dumps(cached, ensure_ascii=False))
            results[name] = cached
    return results


def load_cached(image_id: str, name: str) -> dict | None:
    path = cache_path(image_id, name)
    return json.loads(path.read_text()) if path.exists() else None


def offline_is_hit(entity_rows: list[dict], truth: dict, max_results: int = 50) -> dict:
    """`image_lab.score.is_hit`, from already-cached entity rows (one query = several entities
    OR-ed; the points are the union, the count their sum, exactly as `image_lab.run.hit_test`'s
    live Overpass answer would give for the same combined query)."""
    points = [(p[0], p[1]) for row in entity_rows for p in row.get("points") or []]
    n_results = sum(row.get("n_results", len(row.get("points") or [])) for row in entity_rows)
    result = is_hit(points, truth, max_results=max_results)
    result["n_results"] = n_results  # the true combined count, not just the capped points kept
    result["hit"] = bool(result["loose_hit"] and n_results <= max_results)
    return result


def _fold(text: str) -> str:
    """Case- and accent-insensitive form of a name, so "LA CRETE" (a model's plain-ASCII read of
    a sign) still matches the OSM name "La Crète"."""
    import unicodedata

    stripped = "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    return stripped.casefold().strip()


def offline_name_filter(row: dict, texts: list[str]) -> dict:
    """Points of `row` whose OSM `name` tag contains one of the image's visible-text strings
    (case- and accent-insensitive substring either way), with `n_results` the kept count (same
    caveat as `offline_near`: this is never run live, so it is exact only up to
    `MAX_POINTS_STORED`)."""
    needles = [_fold(t) for t in texts if str(t or "").strip()]
    needles = [n for n in needles if n]
    if not needles:
        return {"points": [], "n_results": 0}
    kept = []
    for point in row.get("points") or []:
        osm_name = _fold(str(point[2] or "")) if len(point) > 2 else ""
        if osm_name and any(n in osm_name or osm_name in n for n in needles):
            kept.append(list(point))
    return {"points": kept, "n_results": len(kept)}


def offline_near(anchor_row: dict, other_row: dict, radius_m: float) -> dict:
    """Points of `anchor_row` that have at least one point of `other_row` within `radius_m`
    (what a chat `near` relation keeps): `{"points": [...], "n_results": int}`. `n_results` is the
    kept count exactly (unlike `offline_is_hit`'s sum of the live `n_results`): a `near` combination
    is never run live, so there is no true count beyond what the cached points (capped at
    `MAX_POINTS_STORED`) show; a box with more than that many of either entity undercounts."""
    others = [(p[0], p[1]) for p in other_row.get("points") or []]
    kept = []
    for point in anchor_row.get("points") or []:
        lat, lon = point[0], point[1]
        if any(distance_m(lat, lon, olat, olon) <= radius_m for olat, olon in others):
            kept.append(list(point))
    return {"points": kept, "n_results": len(kept)}


def offline_near_multi(anchor_row: dict, other_rows: list[dict], radii_m: list[float]) -> dict:
    """The triple combination: points of `anchor_row` that are within `radii_m[i]` of
    `other_rows[i]`, for **every** `i` (one `near` relation per partner, all required at once —
    what a chat query with the anchor related to two other entities keeps). Built from
    `offline_near` applied once per partner, then intersected by point, so it needs no new cache
    data beyond what pairs already use."""
    if len(other_rows) != len(radii_m):
        raise ValueError("other_rows and radii_m must be the same length")
    if not other_rows:
        return {"points": list(anchor_row.get("points") or []), "n_results": anchor_row.get("n_results", 0)}
    keep_sets = [{(p[0], p[1]) for p in offline_near(anchor_row, other, radius)["points"]}
                for other, radius in zip(other_rows, radii_m)]
    common = set.intersection(*keep_sets)
    kept = [list(p) for p in anchor_row.get("points") or [] if (p[0], p[1]) in common]
    return {"points": kept, "n_results": len(kept)}


def cmd_fetch(args) -> None:
    from .score import box_around as box_around_fn
    from spot_api.chat.descriptors import get_descriptors

    descriptors = get_descriptors()
    truth_rows = [json.loads(line) for line in Path(args.truth).read_text().splitlines() if line.strip()]
    truth_rows = [t for t in truth_rows if args.split in ("all",) or t["split"] == args.split]
    candidates = json.loads(Path(args.candidates).read_text())
    done = {p.stem for p in CACHE.glob("*/*.json")}
    n_calls, n_failed = 0, 0
    for truth in truth_rows:
        names = candidates.get(truth["id"], [])[: args.cap]
        if not names:
            continue
        missing = [n for n in names if entity_key(n) not in done or not cache_path(truth["id"], n).exists()]
        if not missing:
            print(truth["id"], "already cached", len(names), "entities")
            continue
        # One image's call failing (a busy Overpass instance) must not lose the images already
        # cached, and must not stop the rest: this call is retried on the next run (resumable).
        try:
            fetch_image(truth["id"], truth["lat"], truth["lon"], names, descriptors, box_around_fn, done)
        except RuntimeError as exc:
            n_failed += 1
            print(truth["id"], "FAILED, will retry on the next run:", exc, flush=True)
            continue
        n_calls += 1
        done.update(entity_key(n) for n in names)
        print(truth["id"], "fetched", len(missing), "of", len(names), "entities", flush=True)
    print(f"{n_calls} images fetched, {n_failed} failed (retry by running fetch again)")


def cmd_check(args) -> None:
    """Checks that the offline score (from cached entity rows) matches the live run's own `hit`,
    `loose_hit` and `n_results` for the entities its query actually used, on a handful of images."""
    truth_rows = {t["id"]: t for t in
                 (json.loads(line) for line in Path(args.truth).read_text().splitlines() if line.strip())}
    results = [json.loads(line) for line in Path(args.results).read_text().splitlines() if line.strip()]
    checked, matched = 0, 0
    for row in results[: args.n]:
        truth = truth_rows.get(row["id"])
        query = row.get("query")
        if not truth or not query or row.get("hit") is None:
            continue
        names = [e["name"] for e in query["entities"]]
        cached_rows = [load_cached(row["id"], n) for n in names]
        if any(c is None for c in cached_rows):
            print(row["id"], "SKIP (not cached)")
            continue
        offline = offline_is_hit(cached_rows, truth)
        checked += 1
        same = (offline["hit"] == row["hit"] and offline["loose_hit"] == row.get("loose_hit")
               and offline["n_results"] == row.get("n_results"))
        matched += same
        print(row["id"], "match" if same else "MISMATCH",
              "offline", offline, "live", {k: row.get(k) for k in ("hit", "loose_hit", "n_results")})
    print(f"{matched}/{checked} images: the offline score agrees with the live run")


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("fetch")
    p.add_argument("--truth", required=True)
    p.add_argument("--split", default="dev", choices=["dev", "held_out", "all"])
    p.add_argument("--candidates", required=True)
    p.add_argument("--cap", type=int, default=12)
    p = sub.add_parser("check")
    p.add_argument("--truth", required=True)
    p.add_argument("--results", required=True)
    p.add_argument("--n", type=int, default=5)
    args = parser.parse_args(argv)
    {"fetch": cmd_fetch, "check": cmd_check}[args.cmd](args)


if __name__ == "__main__":
    main()
