"""What the live import keeps: the keys of the bundle sheet and the property candidates against the import's key lists.

    python -m bundle_lab.imports table                      # data/work/bundles/import_keys.xlsx
    python -m bundle_lab.imports probe --url <query API>    # optional: one read query per key (see below)

SPOT's database is filled by osm2pgsql with `filter.lua` from SPOT-osm2pgsql-docker: a row is
kept only when the object has a key from `allowed_tags.txt`, and only those keys are stored. So a
bundle whose every alternative needs a key that is not on the list can never match. Lists read:
- `script`: `data/allowed_tags.txt` of the public repository (a clone in `data/work/src/`), the
  documented import (47 keys);
- `local_2024`: a longer `allowed_tags.txt` (Sep 2024) found in a local scratch folder; it is a
  superset of `script` and may be what a later import used (provenance unknown);
- `proposed`: the 241 keys the capability review proposed (`review/keep_keys.txt`), for reference.

Class per key: `kept` (on both lists), `dropped` (on neither), `unclear` (on `local_2024` only).
`filter.lua` also builds every way as an area (unclosed ways, i.e. most roads, rivers and
railways, get no row under osm2pgsql 1.x) and imports no multipolygon relations, so keys mostly
mapped on lines or relations carry a `geometry_note`.

`probe` sends, for each key, one read query `key=***any***` in a small, busy bounding box
(central Berlin, Paris, London, in that order, until one has a result) to a SPOT query API
(`/run-spot-query`), at most one per second and 300 in total, and records kept / dropped /
unclear. It needs the API's address (and a token if auth is on); the public frontend's route
needs a signed-in session, so the probe was not run in session 3.
"""

from __future__ import annotations

import argparse
import json
import os
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

from .sheet import Bundle, bundles, read_sheet
from .world import BASE_SHEET, PROPERTY_KEYS, ROOT, WORK, bundle_filters

SCRIPT_LIST = WORK / "src" / "SPOT-osm2pgsql-docker" / "data" / "allowed_tags.txt"
LOCAL_2024_LIST = Path(os.environ.get("SPOT_LOCAL_2024_LIST", ROOT.parent / "testing_stuff" / "data" / "allowed_tags.txt"))
PROPOSED_LIST = ROOT / "docs" / "results" / "prompt_logs" / "review" / "keep_keys.txt"
IMPORT_XLSX = WORK / "bundles" / "import_keys.xlsx"
PROBE_LOG = WORK / "bundles" / "import_probe.jsonl"
WORLD_XLSX = WORK / "bundles" / "world.xlsx"
LINE_KEYS = {"highway", "railway", "waterway", "barrier", "aerialway", "route", "cycleway", "sidewalk",
             "lanes", "maxspeed", "oneway", "bridge", "tunnel", "busway", "piste:type", "power"}
PROBE_AREAS = {   # small, busy boxes (lon/lat): about 3 x 3 km
    "berlin_mitte": [13.37, 52.505, 13.42, 52.53],
    "paris_centre": [2.33, 48.85, 2.37, 48.87],
    "london_centre": [-0.14, 51.50, -0.10, 51.52],
}
MAX_PROBES, PROBE_INTERVAL = 300, 1.0


def read_keys(path: Path) -> set[str]:
    if not Path(path).exists():
        return set()
    return {line.strip() for line in Path(path).read_text("utf-8").splitlines() if line.strip()}


def classify(key: str, script: set[str], local: set[str]) -> str:
    if key in script and key in local:
        return "kept"
    if key not in script and key not in local:
        return "dropped"
    return "unclear"


def bundle_blocked(bundle: Bundle, keep: set[str]) -> bool:
    """True when no alternative (a filter alone or an AND group) uses only kept keys."""
    groups: dict[int, set[str]] = defaultdict(set)
    for f in bundle_filters(bundle):
        groups[f["group"]].add(f["key"])
    return bool(groups) and not any(keys <= keep for keys in groups.values())


def probe_query(key: str, bbox: list[float]) -> dict:
    """A SPOT query (the query API's schema) for objects with `key` in a bounding box."""
    return {"area": {"type": "bbox", "bbox": bbox},
            "nodes": [{"id": 0, "name": "probe", "type": "nwr",
                       "filters": [{"key": key, "operator": "=", "value": "***any***"}]}],
            "edges": []}


def table(sheet=BASE_SHEET, out=IMPORT_XLSX) -> dict:
    import pandas as pd

    script, local, proposed = read_keys(SCRIPT_LIST), read_keys(LOCAL_2024_LIST), read_keys(PROPOSED_LIST)
    sheet_bundles = bundles(read_sheet(sheet))
    uses: dict[str, list[str]] = defaultdict(list)
    for b in sheet_bundles:
        for f in bundle_filters(b):
            if b.id not in uses[f["key"]]:
                uses[f["key"]].append(b.id)
    counts = {}
    if WORLD_XLSX.exists():
        world_keys = pd.read_excel(WORLD_XLSX, sheet_name="sheet_keys")
        counts = dict(zip(world_keys["key"], world_keys["count_all"]))
        props = pd.read_excel(WORLD_XLSX, sheet_name="property_keys")
        counts.update(dict(zip(props["key"], props["count_all"])))
    probes = {}
    if PROBE_LOG.exists():
        for line in PROBE_LOG.read_text("utf-8").splitlines():
            r = json.loads(line)
            probes[r["key"]] = r
    blocked_script = {b.id for b in sheet_bundles if bundle_blocked(b, script)}
    blocked_local = {b.id for b in sheet_bundles if bundle_blocked(b, local)}

    rows = []
    for key in sorted(set(uses) | set(PROPERTY_KEYS)):
        ids = uses.get(key, [])
        cls = classify(key, script, local)
        note = ""
        if key in LINE_KEYS or key.startswith(("cycleway", "sidewalk", "lanes", "busway", "bus:lanes", "psv:lanes")):
            note = "mostly lines: unclosed ways get no row under filter.lua (create='area')"
        rows.append({
            "key": key, "in_sheet": bool(ids), "bundles": len(ids),
            "bundles_blocked_without_it": sum(1 for i in ids if i in blocked_script),
            "property_candidate": key in PROPERTY_KEYS, "taginfo_count": counts.get(key, ""),
            "script_2023": key in script, "local_2024": key in local, "proposed_review": key in proposed,
            "class": cls, "geometry_note": note,
            "live_probe": probes.get(key, {}).get("result", "not run"),
            "probe_area": probes.get(key, {}).get("area", ""),
        })
    keys_df = pd.DataFrame(rows)
    brows = []
    for b in sheet_bundles:
        if b.id in blocked_script or b.id in blocked_local:
            brows.append({"bundle_id": b.id, "descriptors": " | ".join(b.descriptors[:6]), "tags": b.tags,
                          "kind": b.kind, "blocked_script_2023": b.id in blocked_script,
                          "blocked_local_2024": b.id in blocked_local,
                          "status": "never matches" if b.id in blocked_local else "unclear"})
    blocked_df = pd.DataFrame(brows)
    sheet_keys = keys_df[keys_df["in_sheet"]]
    summary = {
        "lists": {"script_2023": len(script), "local_2024": len(local), "proposed_review": len(proposed)},
        "sheet_keys": len(sheet_keys),
        "sheet_keys_per_class": sheet_keys["class"].value_counts().to_dict(),
        "property_keys_per_class": keys_df[keys_df["property_candidate"]]["class"].value_counts().to_dict(),
        "bundles": len(sheet_bundles),
        "bundles_blocked_script_2023": len(blocked_script),
        "bundles_blocked_local_2024": len(blocked_local),
        "dropped_sheet_keys_by_bundles": [f"{r['key']} {r['bundles']}" for r in
                                          sheet_keys[sheet_keys["class"] == "dropped"]
                                          .sort_values("bundles", ascending=False).to_dict(orient="records")],
        "unclear_sheet_keys": sorted(sheet_keys[sheet_keys["class"] == "unclear"]["key"]),
    }
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(out) as xl:
        pd.DataFrame([
            {"item": "class kept", "meaning": "on the repository's allowed_tags.txt (2023) and on the local 2024 list"},
            {"item": "class dropped", "meaning": "on neither list: filter.lua stores no such key"},
            {"item": "class unclear", "meaning": "on the local 2024 list only (provenance unknown)"},
            {"item": "live_probe", "meaning": "not run: no public query endpoint without a signed-in session; "
                                              "python -m bundle_lab.imports probe --url <query API> fills it"},
            {"item": "bundles_blocked_without_it", "meaning": "bundles using the key that have no alternative "
                                                              "made of script_2023 keys only"},
        ]).to_excel(xl, sheet_name="README", index=False)
        keys_df.to_excel(xl, sheet_name="keys", index=False)
        blocked_df.to_excel(xl, sheet_name="blocked_bundles", index=False)
    return summary


def probe(url: str, token: str | None = None, max_probes: int = MAX_PROBES) -> None:
    """One read query per key (sheet keys by number of bundles, then property keys), appended to PROBE_LOG."""
    import pandas as pd

    keys_df = pd.read_excel(IMPORT_XLSX, sheet_name="keys").sort_values(["in_sheet", "bundles"], ascending=False)
    done = set()
    if PROBE_LOG.exists():
        done = {json.loads(l)["key"] for l in PROBE_LOG.read_text("utf-8").splitlines() if l.strip()}
    sent, last = 0, 0.0
    with open(PROBE_LOG, "a", encoding="utf-8") as log:
        for key, count in zip(keys_df["key"], keys_df["taginfo_count"]):
            if key in done:
                continue
            result, area_hit = "unclear", ""
            for area, bbox in PROBE_AREAS.items():
                if sent >= max_probes:
                    print(f"stopped at {max_probes} requests")
                    return
                time.sleep(max(0.0, last + PROBE_INTERVAL - time.monotonic()))
                last = time.monotonic()
                headers = {"Content-Type": "application/json"}
                if token:
                    headers["Authorization"] = f"Bearer {token}"
                request = urllib.request.Request(f"{url.rstrip('/')}/run-spot-query",
                                                 data=json.dumps(probe_query(key, bbox)).encode(), headers=headers)
                sent += 1
                try:
                    with urllib.request.urlopen(request, timeout=60) as response:
                        n = len(json.load(response).get("results", {}).get("features", []))
                except Exception as error:   # timeouts and errors leave the key unclear
                    print(f"{key} {area}: {error!r}")
                    continue
                if n:
                    result, area_hit = "kept", area
                    break
                # zero in every busy box: dropped, unless the key is too rare to expect it there
                result = "dropped" if isinstance(count, (int, float)) and count >= 100_000 else "unclear"
            log.write(json.dumps({"key": key, "result": result, "area": area_hit}) + "\n")
            log.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("table")
    p = sub.add_parser("probe")
    p.add_argument("--url", required=True, help="base URL of a SPOT query API")
    p.add_argument("--token-env", help="name of an environment variable holding a bearer token")
    p.add_argument("--max", type=int, default=MAX_PROBES)
    args = parser.parse_args()
    if args.action == "table":
        print(json.dumps(table(), indent=1, ensure_ascii=False))
    else:
        probe(args.url, os.environ.get(args.token_env) if args.token_env else None, args.max)
        print(json.dumps(table(), indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
