"""Check that each test image's true location can be scored: the hand-listed objects exist in OSM
around the true spot (so a hit is possible), and say whether the local `osm_full` extracts cover it.

Each hand object is read as a SPOT bundle (the chat's descriptor table) and its tags become an
Overpass filter (`k=v` -> `[k=v]`, `k=***any***` -> `[k]`, `a AND b` -> `[a][b]`; key lists and
numeric tests are left out). One Overpass request per image counts every object's nodes, ways and
relations within the image's hit radius. Public Overpass API, at most 1 request per second, a
generic User-Agent, answers cached under `data/work/images/cache/overpass/`.

Command line:
    python -m spot_api.chat.image_lab.osm_check --truth truth.jsonl
        # -> data/work/images/osm_check.jsonl and a summary; --write adds `osm_counts`,
        #    `objects_in_osm` and `in_osm_full` to truth.jsonl
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import time
import urllib.parse
import urllib.request
from functools import lru_cache
from pathlib import Path

from .commons import USER_AGENT, WORK, prefer_ipv4

OVERPASS = "https://overpass-api.de/api/interpreter"
CACHE = WORK / "cache" / "overpass"
# Bounds of the two pinned extracts loaded into `osm_full`: (min lon, min lat, max lon, max lat)
OSM_FULL_EXTRACTS = {
    "koeln-regbez-261125": (5.5212450, 50.2264300, 7.7944110, 51.2530000),
    "macedonia-261125": (20.4467100, 40.8475900, 23.0401200, 42.3796900),
}
_TAG = re.compile(r'^([A-Za-z0-9_:\-]+)=(.+)$')
_last = 0.0


def in_osm_full(lat: float, lon: float) -> str | None:
    for name, (x0, y0, x1, y1) in OSM_FULL_EXTRACTS.items():
        if x0 <= lon <= x1 and y0 <= lat <= y1:
            return name
    return None


def overpass_filters(tags: str) -> list[str]:
    """Overpass filters of a bundle's tags cell (one per alternative)."""
    out = []
    for alt in str(tags or "").split(","):
        parts = []
        for cond in alt.split(" AND "):
            m = _TAG.match(cond.strip())
            if not m:
                parts = None
                break
            key, value = m.group(1), m.group(2).strip()
            if value.startswith("["):
                # A value list ('crossing=["uncontrolled"|"marked"]'): `_TAG`'s key pattern
                # already drops a bracketed *key* list, but a bracketed *value* list still looks
                # like one plain value and would be quoted into invalid Overpass syntax
                # ('["crossing"="["uncontrolled"|..."]'), breaking the whole query it is batched
                # into. Left out, same as the key-list and numeric-test alternatives.
                parts = None
                break
            if value.startswith("***"):
                parts.append(f'["{key}"]')
            else:
                parts.append(f'["{key}"="{value}"]')
        if parts:
            out.append("".join(parts))
    return list(dict.fromkeys(out))


@lru_cache(maxsize=1)
def _tag_rows() -> list[str]:
    """The tags cell of every bundle, in the order the descriptor table numbers them."""
    from spot_api.chat.descriptors import DATA_DIR

    path = Path(os.getenv("SPOT_BUNDLES_PATH", DATA_DIR / "SPOT_OSM-tag-bundles.csv"))
    with open(path, newline="", encoding="utf-8-sig") as handle:
        return [row["tags"] for row in csv.DictReader(handle)]


def bundle_tags(descriptors, name: str) -> str | None:
    """Tags of the bundles a name resolves to (joined), from the chat's CSV copy of the tag list."""
    ids = [b for b in descriptors.entity_bundles(name) if isinstance(b, int)]
    if not ids:
        return None
    return ", ".join(_tag_rows()[b] for b in sorted(ids))


def count_query(objects: list[tuple[str, list[str]]], lat: float, lon: float, radius_m: int) -> str:
    blocks = []
    for _, filters in objects:
        union = "".join(f"nwr{f}(around:{radius_m},{lat},{lon});" for f in filters)
        blocks.append(f"({union});out count;")
    return "[out:json][timeout:60];" + "".join(blocks)


def run_overpass(query: str) -> dict:
    global _last
    prefer_ipv4()
    key = hashlib.sha256(query.encode()).hexdigest()[:32]
    path = CACHE / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text())
    for attempt in range(3):
        wait = 1.05 - (time.monotonic() - _last)
        if wait > 0:
            time.sleep(wait)
        request = urllib.request.Request(
            OVERPASS, data=urllib.parse.urlencode({"data": query}).encode(),
            headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=75) as response:
                data = json.loads(response.read())
            _last = time.monotonic()
            break
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            _last = time.monotonic()
            time.sleep(10 * (attempt + 1))
    else:
        raise RuntimeError("Overpass did not answer")
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return data


def check_image(truth: dict, descriptors) -> dict:
    objects, unknown = [], []
    for name in truth["objects"]:
        tags = bundle_tags(descriptors, name)
        filters = overpass_filters(tags) if tags else []
        (objects if filters else unknown).append((name, filters) if filters else name)
    counts = {}
    if objects:
        try:
            answer = run_overpass(count_query(objects, truth["lat"], truth["lon"], truth["hit_radius_m"]))
        except RuntimeError:
            return {"id": truth["id"], "osm_counts": None, "not_checkable": unknown, "objects_in_osm": None,
                    "in_osm_full": in_osm_full(truth["lat"], truth["lon"])}
        totals = [int(e["tags"]["total"]) for e in answer.get("elements", []) if e.get("type") == "count"]
        counts = {name: total for (name, _), total in zip(objects, totals)}
    return {"id": truth["id"], "osm_counts": counts, "not_checkable": unknown,
            "objects_in_osm": sum(1 for v in counts.values() if v > 0),
            "in_osm_full": in_osm_full(truth["lat"], truth["lon"])}


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--truth", required=True)
    parser.add_argument("--write", action="store_true", help="add the counts to truth.jsonl")
    args = parser.parse_args(argv)
    from spot_api.chat.descriptors import get_descriptors

    descriptors = get_descriptors()
    path = Path(args.truth)
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    checks = []
    for row in rows:
        check = check_image(row, descriptors)
        checks.append(check)
        print(row["id"], check["objects_in_osm"], "/", len(row["objects"]), check["in_osm_full"] or "", flush=True)
    (WORK / "osm_check.jsonl").write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in checks))
    if args.write:
        by_id = {c["id"]: c for c in checks}
        for row in rows:
            c = by_id[row["id"]]
            row.update(osm_counts=c["osm_counts"], objects_in_osm=c["objects_in_osm"], in_osm_full=c["in_osm_full"])
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    with_one = sum((c["objects_in_osm"] or 0) > 0 for c in checks)
    print(f"{sum(c['objects_in_osm'] is None for c in checks)} images not checked (Overpass did not answer)")
    print(f"{with_one}/{len(checks)} images with at least one hand object in OSM within the hit radius; "
          f"{sum(bool(c['in_osm_full']) for c in checks)} inside the osm_full extracts")


if __name__ == "__main__":
    main()
