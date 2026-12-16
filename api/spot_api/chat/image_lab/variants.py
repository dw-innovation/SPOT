"""Entity-selection variants, scored offline from `image_lab.entity_cache`'s cached
elements (fetched once per image in `entity_cache.fetch`), so trying several rules costs no new
Overpass call. An earlier finding: GPT-5-nano's mapped entities are too often generic structural
words that exist in huge numbers (a median of over 5,000 matches in the 4 km box), so 42 of 45 runs
cleared the loose hit radius but failed only the 50-result cap. Each variant here is a different way
to pick, from one image's scene, the few entities most likely to stay under that cap without losing
the true spot.

Variants:
  a. drop the generic structural nouns (`GENERIC_NOUNS`), keep `key_objects` first, cap at 3;
  b. of what variant (a) kept, rank by the cached count in the box (`n_results`) and keep the
     rarest ones first — a specific, rare object pins the spot much better than a common one
     (a **zero**-result entity sorts last, not first: that is a tag-search mismap, not "rare");
  c. the image's `visible_text` as a name filter on the rarest remaining entity (`entity_cache.
     offline_name_filter`): keep only the matched points, if any, else fall back to (b)'s set;
  d. (b)'s two rarest entities combined with "near" at 50 / 100 / 200 m (`entity_cache.
     offline_near`), keeping whichever radius leaves the fewest points; falls back to (b)'s plain
     list when "near" would empty the anchor entirely.

A bigger combinatorial search (pairs and triples of every candidate, not just the two
rarest; the rarest as the anchor; a fallback order) is built on the same cache and the same
`rank_by_rarity` / `offline_near` / `offline_name_filter` calls, so it needs no new fetch.

Command line:
    python -m spot_api.chat.image_lab.variants run --truth truth.jsonl \
        --scenes scenes.jsonl --out out/variants.jsonl
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .commons import WORK
from .entity_cache import load_cached, offline_is_hit, offline_name_filter, offline_near

NEAR_RADII_M = (50, 100, 200)

GENERIC_NOUNS = {
    "building", "window", "windows", "door", "doors", "wall", "walls", "roof", "roofs", "floor",
    "floors", "fence", "fences", "sidewalk", "sidewalks", "pavement", "street", "streets", "road",
    "roads", "pole", "poles", "lamp", "lamps", "car", "cars", "bus", "buses", "bicycle", "bicycles",
    "people", "table", "tables", "chair", "chairs", "plant", "plants", "flag", "flags", "sky",
    "steps", "curb", "gate", "gates", "balcony", "balconies", "awning", "awnings", "canopy",
    "canopies", "tree", "trees", "shrub", "shrubs", "bush", "bushes", "grass", "stone", "stones",
    "brick", "bricks", "tile", "tiles", "railing", "railings", "rail", "post", "posts", "sign",
    "signs", "signage", "light", "lights", "streetlight", "streetlights", "traffic light",
    "traffic lights", "crosswalk", "crosswalks", "pedestrian crossing", "pedestrian",
    "pedestrians", "hydrant", "fire hydrant", "cone", "cones", "traffic cone", "bollard",
    "bollards", "umbrella", "umbrellas", "parasol", "truck", "trucks", "taxi", "cab", "smoke",
    "steam", "archway", "storefront", "storefronts", "vegetation", "swing", "corridor",
}


def norm_word(word: str) -> str:
    return " ".join(str(word).lower().replace("-", " ").replace("_", " ").split())


def is_generic(word: str) -> bool:
    return norm_word(word) in GENERIC_NOUNS


def map_to_candidates(scene: dict, descriptors, tag_search, cap: int = 12) -> list[str]:
    """The scene's objects, key objects first, mapped to SPOT entity names (`image_lab.run.
    map_to_entities`'s rule), **not filtered for genericity** (the fetch needs every candidate a
    later variant might keep, so the fetch covers all 12 candidates, not only the 3 kept)."""
    from .run import map_to_entities

    key_objects = list(scene.get("key_objects") or [])
    rest = [o for o in (scene.get("objects") or []) if o not in key_objects]
    return map_to_entities(key_objects + rest, descriptors, tag_search, max_entities=cap)


def variant_a(scene: dict, candidates: list[str], max_entities: int = 3) -> list[str]:
    """Drop the generic structural nouns, keep `key_objects` first, cap at 3. `candidates` keeps
    its original (key-objects-first) order from `map_to_candidates`; this filters and caps it."""
    key_objects = {norm_word(o) for o in (scene.get("key_objects") or [])}
    kept = [c for c in candidates if not is_generic(c) or norm_word(c) in key_objects]
    return kept[:max_entities]


def rank_by_rarity(image_id: str, names: list[str]) -> list[str]:
    """`names` ordered by the cached count in the box (`entity_cache`'s `n_results`), rarest
    first among those that exist at all. A **zero**-result entity sorts last, not first: it is
    not "very rare and specific", it is a tag-search mismap to a bundle with nothing in the box
    (seen on this run's own candidates: "rock window", "bottle return machine") and can only ever
    give a miss, so ranking it as "rarest" would throw away the entities that could actually hit.
    A name with no cache entry at all (never fetched) sorts last too."""
    def count(name: str) -> int:
        row = load_cached(image_id, name)
        if row is None:
            return 10**9
        return 10**9 - 1 if row["n_results"] == 0 else row["n_results"]

    return sorted(names, key=count)


def variant_b(image_id: str, scene: dict, candidates: list[str], max_entities: int = 3) -> list[str]:
    """Variant (a)'s generic-noun filter, then ranked rarest-first among what is left."""
    kept = variant_a(scene, candidates, max_entities=len(candidates))  # filter only, no cap yet
    return rank_by_rarity(image_id, kept)[:max_entities]


def variant_c(image_id: str, scene: dict, names: list[str]) -> tuple[list[str], dict | None]:
    """Variant (b)'s rarest entity, name-filtered by the scene's visible text: if the filter
    keeps at least one point, that entity's filtered points replace its cached ones (reported as
    an extra `name_filtered` row with the fewer points); if nothing matches, (b)'s result is used
    unchanged (kept only when it lifts the dev score)."""
    if not names:
        return names, None
    anchor = names[0]
    row = load_cached(image_id, anchor)
    if row is None:
        return names, None
    filtered = offline_name_filter(row, scene.get("visible_text") or [])
    if filtered["n_results"] == 0:
        return names, None
    return names, {"name": anchor, **filtered}


def variant_d(image_id: str, names: list[str], radii_m: tuple[int, ...] = NEAR_RADII_M) -> tuple[list[str], dict | None]:
    """Two of variant (b)'s entities (the rarest as the anchor, the second-rarest as the other)
    combined with "near" at each of `radii_m`, keeping the radius that leaves the fewest points
    (ties broken by the smallest radius): a `near` relation prunes the anchor's matches down to
    those that have the other entity close by, which can clear the 50-result cap where the
    anchor alone cannot. Falls back to (b)'s plain list (no override) when there are fewer than
    two entities, neither is cached, or every radius empties the anchor completely (a `near` of
    nothing is not better than the loose anchor)."""
    if len(names) < 2:
        return names, None
    anchor_name, other_name = names[0], names[1]
    anchor = load_cached(image_id, anchor_name)
    other = load_cached(image_id, other_name)
    if anchor is None or other is None:
        return names, None
    best = None
    for radius in radii_m:
        near = offline_near(anchor, other, radius)
        if near["n_results"] == 0:
            continue
        if best is None or near["n_results"] < best["n_results"]:
            best = {"name": anchor_name, "radius_m": radius, **near}
    if best is None:
        return names, None
    return names, best


def score_variant(image_id: str, names: list[str], truth: dict,
                  override: dict | None = None) -> dict:
    """The offline hit test of `names`' cached entities (one row per name), with `override`
    (variant c's name-filtered row) replacing its own entity's cached row when given."""
    rows = []
    for name in names:
        if override is not None and override["name"] == name:
            rows.append(override)
            continue
        row = load_cached(image_id, name)
        if row is not None:
            rows.append(row)
    if not rows:
        return {"hit": False, "loose_hit": False, "n_results": 0, "nearest_m": None}
    return offline_is_hit(rows, truth)


def _score_set(rows: list[dict]) -> dict:
    """`image_lab.score.summarise`-style headline figures from a list of per-image hit-test
    dicts (no cost/seconds: these variants make no model call)."""
    n = len(rows) or 1
    return {
        "n": len(rows),
        "hit_rate": round(sum(bool(r.get("hit")) for r in rows) / n, 3),
        "loose_hit_rate": round(sum(bool(r.get("loose_hit")) for r in rows) / n, 3),
    }


def cmd_run(args) -> None:
    from spot_api.chat.descriptors import get_descriptors
    from spot_api.chat.tag_search import get_tag_search

    descriptors = get_descriptors()
    tag_search = get_tag_search()
    truth_rows = {t["id"]: t for t in
                 (json.loads(line) for line in Path(args.truth).read_text().splitlines() if line.strip())}
    scene_rows = [json.loads(line) for line in Path(args.scenes).read_text().splitlines() if line.strip()]

    out_rows = []
    variant_results: dict[str, list[dict]] = {"baseline": [], "a": [], "b": [], "c": [], "d": []}
    for scene_row in scene_rows:
        iid = scene_row["id"]
        truth = truth_rows.get(iid)
        if truth is None or truth["split"] != "dev":
            continue
        candidates = map_to_candidates(scene_row, descriptors, tag_search, cap=args.cap)
        baseline = candidates[:5]  # the live pipeline's cap (schema.MAX_ENTITIES)
        a = variant_a(scene_row, candidates)
        b = variant_b(iid, scene_row, candidates)
        b_names, c_override = variant_c(iid, scene_row, b)
        d_names, d_override = variant_d(iid, b)

        row = {"id": iid,
              "baseline": score_variant(iid, baseline, truth),
              "a": score_variant(iid, a, truth),
              "b": score_variant(iid, b, truth),
              "c": score_variant(iid, b_names, truth, override=c_override),
              "d": score_variant(iid, d_names, truth, override=d_override),
              "entities": {"baseline": baseline, "a": a, "b": b, "c": b_names, "d": d_names}}
        out_rows.append(row)
        for key in variant_results:
            variant_results[key].append(row[key])

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        for row in out_rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    for key, rows in variant_results.items():
        print(key, _score_set(rows))


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--truth", required=True)
    p.add_argument("--scenes", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--cap", type=int, default=12)
    args = parser.parse_args(argv)
    {"run": cmd_run}[args.cmd](args)


if __name__ == "__main__":
    main()
