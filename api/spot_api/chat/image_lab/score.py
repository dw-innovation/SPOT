"""The one score of the image runs (fixed before any model was run).

Per image, against `truth.jsonl`:
- **object recall / precision**: the objects the run names, read as SPOT bundles (the chat's own
  descriptor table), against the hand list of visible objects. An object counts as found when
  its name resolves to a bundle of a hand-list object (two names of one bundle are the same
  object); a name that is no descriptor matches only the same name. Each hand object can be
  found once. Recall = found / hand objects, precision = right / named objects (no named object:
  precision 0 when the hand list is not empty), F1 their harmonic mean.
- **query valid**: the run's query passes the chat's own validation (`spot_api.chat.query.build_query`)
  and every entity name is a SPOT descriptor (or `brand:`), so the frontend's conversion succeeds.
- **hit**: the query, run on OSM data in a square box of `BOX_KM` (4 km) side centred on the true
  spot, returns at least one result whose centre lies within the image's `hit_radius_m` (300 m
  in towns, 1,000 m in the countryside and on coasts) of the true spot, **and** at most
  `MAX_RESULTS` (50) results in the box, so a query of one common object ("tree", "building")
  that lists half the box does not count as finding the place (`is_hit`). A run fills the
  field `hit` of each result row (True / False / None for "not run") and keeps the result count
  and the nearest distance; an invalid query is a miss. `loose_hit` (no cap on the results) is
  reported next to it.

Headline: the **hit rate at the true location** over all images of the split (a missing or invalid
query counts as a miss), with **object F1** (mean over images) as the second figure, both reported
with the **cost per 1,000 images** at list prices. Secondary: mean recall, mean precision, share of
valid queries, seconds per image.

Command line:
    python -m spot_api.chat.image_lab.score --truth truth.jsonl --results run.jsonl [--split dev]
    (a result row: {"id", "objects": [names], "query": {...} | null, "hit": bool | null,
                    "cost_usd": float, "seconds": float})
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

BOX_KM = 4.0
MAX_RESULTS = 50
KM_PER_DEGREE = 6371.0 * 3.141592653589793 / 180   # the same sphere as distance_m


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres."""
    from math import asin, cos, radians, sin, sqrt

    p1, p2 = radians(lat1), radians(lat2)
    a = sin((p2 - p1) / 2) ** 2 + cos(p1) * cos(p2) * sin(radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * asin(sqrt(a))


def box_around(lat: float, lon: float, side_km: float = BOX_KM) -> tuple[float, float, float, float]:
    """(south, west, north, east) of a square box of `side_km` centred on the point."""
    from math import cos, radians

    dlat = side_km / 2 / KM_PER_DEGREE
    dlon = side_km / 2 / (KM_PER_DEGREE * max(cos(radians(lat)), 0.01))
    return lat - dlat, lon - dlon, lat + dlat, lon + dlon


def is_hit(result_points: list[tuple[float, float]], truth: dict, max_results: int = MAX_RESULTS) -> dict:
    """Hit test of one query's results (their centres as (lat, lon), all inside the box)."""
    nearest = min((distance_m(truth["lat"], truth["lon"], la, lo) for la, lo in result_points), default=None)
    loose = nearest is not None and nearest <= truth["hit_radius_m"]
    return {"hit": loose and len(result_points) <= max_results, "loose_hit": loose,
            "n_results": len(result_points), "nearest_m": None if nearest is None else round(nearest)}


@dataclass
class ImageScore:
    id: str
    recall: float
    precision: float
    f1: float
    valid: bool
    hit: bool
    loose_hit: bool
    cost_usd: float
    seconds: float


def _bundles(name: str, descriptors) -> frozenset:
    from spot_api.chat.descriptors import norm

    if descriptors is None:
        return frozenset({norm(name)})
    return descriptors.entity_bundles(name)


def object_match(named: list[str], hand: list[str], descriptors=None) -> tuple[float, float, float]:
    """Recall, precision and F1 of named objects against the hand list, at bundle level."""
    hand_sets = [_bundles(h, descriptors) for h in hand]
    used = [False] * len(hand_sets)
    right = 0
    seen = set()
    for name in named:
        key = _bundles(name, descriptors)
        if key in seen:            # the same object twice counts once (no reward, no penalty)
            continue
        seen.add(key)
        for i, target in enumerate(hand_sets):
            if not used[i] and key & target:
                used[i] = True
                right += 1
                break
    named_n = len(seen)
    recall = right / len(hand_sets) if hand_sets else 1.0
    precision = right / named_n if named_n else (0.0 if hand_sets else 1.0)
    f1 = 2 * recall * precision / (recall + precision) if recall + precision else 0.0
    return recall, precision, f1


def query_valid(query, descriptors=None) -> bool:
    """The chat's own validation, plus: every entity name is a SPOT descriptor."""
    if not isinstance(query, dict):
        return False
    from spot_api.chat.query import QueryError, build_query

    try:
        built = build_query(query.get("area"), query.get("entities"), query.get("relations"))
    except (QueryError, TypeError, ValueError, KeyError):
        return False
    if descriptors is not None:
        return all(descriptors.knows_entity(e["name"]) for e in built["entities"])
    return True


def score_image(truth: dict, result: dict | None, descriptors=None) -> ImageScore:
    result = result or {}
    recall, precision, f1 = object_match(result.get("objects") or [], truth["objects"], descriptors)
    valid = query_valid(result.get("query"), descriptors)
    return ImageScore(truth["id"], recall, precision, f1, valid, bool(valid and result.get("hit")),
                      bool(valid and result.get("loose_hit", result.get("hit"))),
                      float(result.get("cost_usd") or 0.0), float(result.get("seconds") or 0.0))


def summarise(scores: list[ImageScore]) -> dict:
    n = len(scores)
    if not n:
        return {"n": 0}
    mean = lambda xs: sum(xs) / n  # noqa: E731
    return {
        "n": n,
        "hit_rate": round(mean([s.hit for s in scores]), 3),
        "object_f1": round(mean([s.f1 for s in scores]), 3),
        "loose_hit_rate": round(mean([s.loose_hit for s in scores]), 3),
        "recall": round(mean([s.recall for s in scores]), 3),
        "precision": round(mean([s.precision for s in scores]), 3),
        "valid_rate": round(mean([s.valid for s in scores]), 3),
        "cost_per_1000_usd": round(1000 * mean([s.cost_usd for s in scores]), 3),
        "seconds_per_image": round(mean([s.seconds for s in scores]), 2),
    }


def score_run(truth_rows: list[dict], result_rows: list[dict], split: str | None = None, descriptors=None) -> dict:
    by_id = {r["id"]: r for r in result_rows}
    rows = [t for t in truth_rows if split in (None, "all") or t["split"] == split]
    return summarise([score_image(t, by_id.get(t["id"]), descriptors) for t in rows])


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--truth", required=True)
    parser.add_argument("--results", required=True)
    parser.add_argument("--split", default="dev", choices=["dev", "held_out", "all"])
    args = parser.parse_args(argv)
    from spot_api.chat.descriptors import get_descriptors

    truth = [json.loads(line) for line in Path(args.truth).read_text().splitlines() if line.strip()]
    results = [json.loads(line) for line in Path(args.results).read_text().splitlines() if line.strip()]
    print(json.dumps(score_run(truth, results, args.split, get_descriptors()), indent=2))


if __name__ == "__main__":
    main()
