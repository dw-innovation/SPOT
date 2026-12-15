"""The query API's speed: the gold IMRs through /run-spot-query, with time and ids per set (session 22).

    python -m e2e speed run --name before [--area city|mid] [--runs 3]
    python -m e2e speed compare before after

`run` sends every gold query IMR (about 165) to the query API of the local stack, on the
database it reads (the default `osm_full`), and writes one row per case and run to
`$LODESTAR_WORK/e2e/speed/<name>.<area>.jsonl`: seconds, status and the OSM ids per set.
Areas: `city` is the case's own area (the gold's geocoded outline or box), `mid` a fixed box of
about 3,750 km^2 around Köln (below the 5,000 km^2 cap) that gives every case 5-10 times more
rows to look at, which is where the slow queries show; `large` a box of about 41,000 km^2 around
the whole Köln extract (above the cap: the query API counts first, CAP-c3, and searches or refuses
with `areaExceedsLimit`; the box holds every row of the extract, the rest of it is outside the data).
A row also keeps the milliseconds of the size check and the counts (`area_ms`) and whether the area
was refused as too large (`refused`). `compare` prints median, p95, timeouts
and errors per file, and whether the ids are equal, case by case: a set is equal when both
sides give the same ids, or when both are cut at the 500-row cap (which 500 come back is
arbitrary, so only the count is compared). Runs after the first are warm; the figures take the
median of a case's runs.

It needs the stack (`e2e/stack.sh up`) and the geocode cache (the gold's areas, recorded
already); it makes no request to any outside service.
"""

from __future__ import annotations

import json
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

from . import gold, net
from .config import Settings
from .geocode import GeocodeCache

MID_BOX = [6.5, 50.6, 7.3, 51.2]   # about 56 x 67 km: 3,750 km^2 at this latitude
LARGE_BOX = [5.8, 50.0, 8.6, 51.9]  # about 197 x 211 km: 41,000 km^2, the whole Köln extract inside
CUT = 501                          # rows per set the API returns when a set is cut (500 + 1 marker)
TIMEOUT_SECONDS = 25.0             # the stack's statement timeout is 20 s


def speed_dir(settings: Settings) -> Path:
    return settings.work / "e2e" / "speed"


def run_path(settings: Settings, name: str, area: str) -> Path:
    return speed_dir(settings) / f"{name}.{area}.jsonl"


def build_bodies(settings: Settings, index_path: Path, colours_path: Path, area: str) -> list[tuple[str, str, dict]]:
    """(case id, category, request body) for every gold query case."""
    index, colours = gold.load_index(index_path), gold.load_colours(colours_path)
    geocoder = GeocodeCache(settings.geocode_dir)
    bodies = []
    for case in gold.load_source():
        if "query" not in case:
            continue
        imr = gold.gold_imr(case["query"], index, colours)
        if area in ("mid", "large"):
            body = dict(imr)
            body["area"] = {"type": "bbox", "bbox": MID_BOX if area == "mid" else LARGE_BOX}
        else:
            body = gold.with_geometry(imr, case, geocoder)
        bodies.append((case["id"], case["category"], body))
    return bodies


def run_one(settings: Settings, body: dict) -> dict:
    response = net.call("POST", f"{settings.query}/run-spot-query", body, timeout=TIMEOUT_SECONDS + 5)
    names = {str(n["id"]): n["name"] for n in body["nodes"]}
    ids = defaultdict(set)
    if response.ok:
        for feature in (response.body.get("results") or {}).get("features") or []:
            props = feature.get("properties") or {}
            ids[props.get("set_name")].update(props.get("osm_ids") or [])
    body_out = response.body if isinstance(response.body, dict) else {}
    timing = body_out.get("timing") if isinstance(body_out.get("timing"), dict) else {}
    area_ms = timing.get("area_check", timing.get("error"))
    return {"status": response.status, "seconds": round(response.seconds, 4), "area_ms": area_ms,
            "refused": response.status == 422 and body_out.get("message") == "areaExceedsLimit",
            "error": (json.dumps(response.body)[:160] if not response.ok and response.body else response.error),
            "ids": {name: sorted(ids.get(name, ())) for name in names.values()} if response.ok else None}


def run(settings: Settings, index_path: Path, colours_path: Path, name: str, area: str, runs: int,
        limit: int | None = None) -> int:
    bodies = build_bodies(settings, index_path, colours_path, area)[:limit]
    out = run_path(settings, name, area)
    out.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with out.open("w", encoding="utf-8") as handle:
        for number in range(1, runs + 1):
            for case_id, category, body in bodies:
                row = {"id": case_id, "category": category, "run": number, **run_one(settings, body)}
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                handle.flush()
    rows = read(out)
    print(f"{len(bodies)} cases x {runs} runs in {time.monotonic() - started:.0f} s -> {out}")
    print(summary_line(name, rows))
    return 0


def read(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def is_timeout(row: dict) -> bool:
    return row["status"] in (0, 504, 408) or "queryTimeout" in (row.get("error") or "")


def per_case(rows: list[dict]) -> dict[str, dict]:
    """Case id -> median seconds over its runs (a timeout counts as 20 s), timeout flag, ids of run 1."""
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["id"]].append(row)
    out = {}
    for case_id, items in grouped.items():
        seconds = [20.0 if is_timeout(r) else r["seconds"] for r in items]
        first = items[0]
        out[case_id] = {"seconds": statistics.median(seconds), "timeout": is_timeout(first),
                        "refused": bool(first.get("refused")),
                        "area_ms": statistics.median([r["area_ms"] for r in items if r.get("area_ms") is not None] or [0]),
                        "error": first["status"] != 200 and not is_timeout(first) and not first.get("refused"),
                        "ids": first["ids"],
                        "category": first["category"]}
    return out


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(share * (len(ordered) - 1))))]


def summary_line(name: str, rows: list[dict]) -> str:
    cases = per_case(rows)
    seconds = [c["seconds"] for c in cases.values()]
    area_ms = [c["area_ms"] for c in cases.values()]
    refused = sum(c["refused"] for c in cases.values())
    return (f"{name}: {len(cases)} cases, median {statistics.median(seconds):.3f} s, p95 {percentile(seconds, .95):.2f} s, "
            f"mean {statistics.mean(seconds):.3f} s, timeouts {sum(c['timeout'] for c in cases.values())}, "
            f"errors {sum(c['error'] for c in cases.values())}"
            + (f", refused as too large {refused}" if refused else "")
            + (f", size check and counts median {statistics.median(area_ms):.0f} ms, p95 {percentile(area_ms, .95):.0f} ms"
               if any(area_ms) else ""))


def same_ids(a: dict | None, b: dict | None) -> bool:
    if a is None or b is None:
        return a is b
    for set_name in set(a) | set(b):
        left, right = a.get(set_name, []), b.get(set_name, [])
        if len(left) >= CUT - 1 and len(right) >= CUT - 1:
            if len(left) != len(right):
                return False
        elif left != right:
            return False
    return True


def compare(settings: Settings, first: str, second: str, area: str) -> int:
    rows_a, rows_b = read(run_path(settings, first, area)), read(run_path(settings, second, area))
    print(summary_line(first, rows_a))
    print(summary_line(second, rows_b))
    cases_a, cases_b = per_case(rows_a), per_case(rows_b)
    differ, fixed, new = [], [], []
    for case_id in cases_a:
        a, b = cases_a[case_id], cases_b.get(case_id)
        if b is None:
            continue
        if a["timeout"] and not b["timeout"]:
            fixed.append(case_id)
        if b["timeout"] and not a["timeout"]:
            new.append(case_id)
        if not a["timeout"] and not b["timeout"] and not same_ids(a["ids"], b["ids"]):
            differ.append(case_id)
    ratios = [max(a["seconds"], 0.005) / max(cases_b[i]["seconds"], 0.005) for i, a in cases_a.items() if i in cases_b]
    geo = statistics.geometric_mean(ratios) if ratios else float("nan")
    print(f"timeouts fixed {len(fixed)} {fixed}, new {len(new)} {new}; geometric-mean speed-up x{geo:.2f}; "
          f"ids differ in {len(differ)} {differ}")
    return 1 if differ or new else 0


def main(args, settings: Settings, index_path: Path, colours_path: Path) -> int:
    if args.action == "compare":
        return compare(settings, args.names[0], args.names[1], args.area)
    return run(settings, index_path, colours_path, args.name, args.area, args.runs, args.limit)
