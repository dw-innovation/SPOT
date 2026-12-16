"""The best object combination, and the distance bands.

The earlier variant (d) only ever combined the two rarest entities with "near" and never flipped a hit
(`image_lab.variants.variant_d`). This module searches every pair **and triple** of one image's
cached candidates (`entity_cache`, no new fetch) built around the rarest entity as the anchor,
keeping whichever combination leaves the fewest results, and tries it only as a **rescue**: when
the plain rarity-ranked top 3 (`variants.variant_b`) stays within the 50-result cap, the
search is skipped and that list stands unchanged (a query-side test: a rule that gated on the
plain list's own hit would need the true spot, so it cannot work live; searching unconditionally and
replacing the top 3 outright **loses** hits it already had, because the full top-3 list usually
carries extra, truly-informative entities a 2-or-3-way "near" combination drops).

**Order tried:** every triple (anchor + 2 partners, `offline_near_multi`) before every pair
(anchor + 1 partner, `offline_near`) — triples are more specific and, when both exist, win more
often; fall back to pairs when no triple clears any radius; fall back to the untouched plain top-3
when neither does. A combination is accepted only if it leaves `n_results > 0` (a
"near" that empties the anchor is "found nothing", not "very specific", so it is worse than the
anchor alone).

**Visible text** (`with_name_filter`): The plain rule's name filter (variant (c)), reused unchanged, tried once more on
whichever anchor the rescue search picked (most dev images carry no visible text at all, so this
rarely fires; it never un-does a rescue's own gain, since it only ever narrows the anchor's own
points further).

**Distance bands and direction** nano's scene schema is extended
(`image_lab.run.EXT_SCENE_SCHEMA`) with a distance band (close / middle / far / very_far) and a
left/centre/right direction per object, read once more on the dev images
(`cmd_fetch_distances`). Two uses here, both inside the rescue search only (they never touch an
image whose plain top-3 already hits):
  - the band sets an *extra* radius to try between two objects, on top of the fixed 50/100/200 m
    ladder (`radii_for_pair`): "a lighthouse within 3 km of the beach", not a fixed 100 m, when
    one of the pair is far or very far;
  - a far or very-far, rare, tall landmark (tower, lighthouse, castle, peak, bridge, wind turbine,
    windmill) is tried as the anchor ahead of the plain rarity order (`pick_anchor`), since these
    are the objects expected to pin a distant or rural scene best. Direction (left /
    centre / right of the frame) is reported but not written into a query: SPOT's own `direction`
    on a `distance` relation is a compass direction (north/south/...), which needs the camera's
    heading to derive from a frame position, and metre estimates are not asked of the model (models
    are unreliable far away).

Command line:
    python -m spot_api.chat.image_lab.combos run --truth truth.jsonl \
        --scenes scenes.jsonl --out out/combos.jsonl
    python -m spot_api.chat.image_lab.combos fetch-distances --truth truth.jsonl \
        --out out/distances.jsonl --budget 12.0 --spent-so-far 0.0741
"""

from __future__ import annotations

import argparse
import itertools
import json
from pathlib import Path

from .entity_cache import load_cached, offline_is_hit, offline_near, offline_near_multi
from .score import MAX_RESULTS
from .variants import NEAR_RADII_M, norm_word, offline_name_filter, rank_by_rarity, variant_a, variant_b

# A list of far, rare, tall landmarks, plus a couple of synonyms the dev scenes use
# (`windmill` at Kinderdijk, `castle` at Dubrovnik): a candidate whose mapped SPOT entity name
# contains one of these (word boundary, not a bare substring) counts as a landmark.
LANDMARK_WORDS = {
    "tower", "towers", "lighthouse", "lighthouses", "castle", "castles", "fortress", "citadel",
    "peak", "peaks", "summit", "bridge", "bridges", "viaduct", "turbine", "turbines", "windmill",
    "windmills", "cathedral", "minaret", "obelisk", "monument",
}

# Band -> an extra "near" radius to try (metres), on top of `NEAR_RADII_M` (far, rare,
# tall landmarks within 3 km, not a fixed 100 m). `very_far`'s radius is capped near the 4 km
# box's own half-diagonal (`image_lab.score.BOX_KM`): nothing inside the box can be farther apart.
BAND_RADIUS_M = {"close": 50, "middle": 500, "far": 3000, "very_far": 4000}
FAR_BANDS = ("far", "very_far")


def is_landmark(name: str) -> bool:
    words = set(norm_word(name).split())
    return bool(words & LANDMARK_WORDS)


def radii_for_pair(band_a: str | None, band_b: str | None, base_radii: tuple[int, ...] = NEAR_RADII_M) -> tuple[int, ...]:
    """The radii to try for one pair: the fixed ladder, plus the larger of the two objects' band
    radius when at least one band is known (two objects can be as far apart as the farther one is
    from the camera)."""
    bands = [b for b in (band_a, band_b) if b in BAND_RADIUS_M]
    extra = (max(BAND_RADIUS_M[b] for b in bands),) if bands else ()
    return tuple(sorted(set(base_radii) | set(extra)))


def bands_by_name(object_distances: list[dict] | None) -> dict[str, str]:
    """{normalised scene object word: distance_band}, from the extended schema's
    `object_distances` (a separate nano call); empty for a plain scene."""
    if not object_distances:
        return {}
    return {norm_word(d.get("object", "")): d.get("distance_band") for d in object_distances if d.get("object")}


def pick_anchor(image_id: str, kept: list[str], object_distances: list[dict] | None = None) -> tuple[str | None, list[str]]:
    """The anchor and the full rarity-ranked list it comes from. Plain rule: the rarest
    entity. With distance bands: a far/very-far landmark among `kept` is tried first, ahead of the
    plain rarity order, if one exists and is cached with at least one result ("tried", not forced:
    it still needs `n_results > 0` like any other anchor, so the caller falls back to the plain
    order when it has none)."""
    ranked = rank_by_rarity(image_id, kept)
    if not ranked:
        return None, ranked
    bands = bands_by_name(object_distances)
    if bands:
        for name in ranked:                 # rarity order, so the rarest landmark wins among ties
            if is_landmark(name) and bands.get(norm_word(name)) in FAR_BANDS:
                row = load_cached(image_id, name)
                if row is not None and row.get("n_results", 0) > 0:
                    rest = [n for n in ranked if n != name]
                    return name, [name, *rest]
    return ranked[0], ranked


def search_combos(image_id: str, ranked: list[str], object_distances: list[dict] | None = None,
                  base_radii: tuple[int, ...] = NEAR_RADII_M, anchor_name: str | None = None) -> dict | None:
    """Every pair and triple built around the anchor (`anchor_name`, or `ranked[0]` when not
    given), combined with "near" (`entity_cache.offline_near` / `offline_near_multi`), ranked by
    how few results remain (query-side only: the true location is never looked at). Triples tried
    before pairs. Returns `None` if the anchor has no cached results or nothing combines, else
    `{"kind": "pair"|"triple", "anchor", "partners", "radius_m", "points", "n_results"}` for
    `offline_is_hit`'s override row."""
    if not ranked:
        return None
    anchor_name = anchor_name or ranked[0]
    anchor_row = load_cached(image_id, anchor_name)
    if anchor_row is None or anchor_row.get("n_results", 0) == 0:
        return None
    bands = bands_by_name(object_distances)
    partners = [n for n in ranked if n != anchor_name and load_cached(image_id, n) is not None]
    best = None

    def consider(kind: str, names: list[str], radius: int, near: dict) -> None:
        nonlocal best
        if near["n_results"] == 0:
            return
        if best is None or near["n_results"] < best["n_results"]:
            best = {"kind": kind, "anchor": anchor_name, "partners": names, "radius_m": radius, **near}

    for p1, p2 in itertools.combinations(partners, 2):
        row1, row2 = load_cached(image_id, p1), load_cached(image_id, p2)
        band1, band2 = bands.get(norm_word(p1)), bands.get(norm_word(p2))
        for radius in radii_for_pair(band1, band2, base_radii):
            consider("triple", [p1, p2], radius, offline_near_multi(anchor_row, [row1, row2], [radius, radius]))
    if best is None:
        for partner in partners:
            other_row = load_cached(image_id, partner)
            band = bands.get(norm_word(partner))
            for radius in radii_for_pair(None, band, base_radii):
                consider("pair", [partner], radius, offline_near(anchor_row, other_row, radius))
    return best


def with_name_filter(image_id: str, anchor_name: str, anchor_row: dict,
                     visible_text: list[str]) -> dict | None:
    """Variant (c): if the image has visible text and it matches the anchor's OSM `name`
    tag, narrow the anchor's points to the match; `None` (no override) otherwise."""
    if not visible_text:
        return None
    filtered = offline_name_filter(anchor_row, visible_text)
    if filtered["n_results"] == 0:
        return None
    return {"name": anchor_name, **filtered}


def best_rule(image_id: str, scene: dict, candidates: list[str], truth: dict,
             object_distances: list[dict] | None = None) -> dict:
    """One image's full rule: the plain rule first (drop generic nouns, rank by
    rarity, cap at 3); if it returns at most `MAX_RESULTS` (50) results in the box, keep it
    unchanged (searching further only costs hits — see the module docstring). The test is on the
    result count alone, never on the true spot (gating on the plain list's own hit would need the true
    spot, which a live query cannot know). Otherwise search every pair and triple around the anchor
    (bands-aware if `object_distances` is given), apply the visible-text filter to whichever
    anchor is in play, and score the result. Returns `{"names", "combo", "score"}`; `combo` is
    `None` when the plain rule was kept."""
    kept = variant_a(scene, candidates, max_entities=len(candidates))
    plain = variant_b(image_id, scene, kept, max_entities=3)
    plain_rows = [r for r in (load_cached(image_id, n) for n in plain) if r]
    plain_score = offline_is_hit(plain_rows, truth) if plain_rows else {
        "hit": False, "loose_hit": False, "n_results": 0, "nearest_m": None}
    # The rescue is decided on the query side only (a live query cannot see the true
    # spot, so the plain list stands whenever it stays within the 50-result cap, and the search
    # runs only when the plain list returns more than that. `truth` is used for the score alone.
    plain_n = sum(r.get("n_results", 0) for r in plain_rows)
    if not plain or plain_n <= MAX_RESULTS:
        return {"names": plain, "combo": None, "score": plain_score}

    anchor_name, ranked = pick_anchor(image_id, kept, object_distances)
    combo = search_combos(image_id, ranked, object_distances, anchor_name=anchor_name) if anchor_name else None
    if combo is None:
        return {"names": plain, "combo": None, "score": plain_score}

    names = [combo["anchor"], *combo["partners"]]
    anchor_override = {"name": combo["anchor"], "n_results": combo["n_results"], "points": combo["points"]}
    name_override = with_name_filter(image_id, combo["anchor"], anchor_override, scene.get("visible_text") or [])
    override = name_override or anchor_override
    # Scored on its own narrowed result: the anchor points that have the partners near them,
    # as every other method in `image_lab.search` is scored. Adding the partners' whole-box rows
    # to the count always passed the 50-result cap, so the rescue could never count as a hit.
    score = offline_is_hit([override], truth)
    return {"names": names, "combo": combo, "score": score}


def _rate(rows: list[dict]) -> dict:
    n = len(rows) or 1
    return {"n": len(rows), "hit_rate": round(sum(bool(r.get("hit")) for r in rows) / n, 3),
           "loose_hit_rate": round(sum(bool(r.get("loose_hit")) for r in rows) / n, 3)}


def cmd_run(args) -> None:
    from spot_api.chat.descriptors import get_descriptors
    from spot_api.chat.tag_search import get_tag_search

    from .variants import map_to_candidates

    descriptors = get_descriptors()
    tag_search = get_tag_search()
    truth_rows = {t["id"]: t for t in
                 (json.loads(line) for line in Path(args.truth).read_text().splitlines() if line.strip())}
    scene_rows = [json.loads(line) for line in Path(args.scenes).read_text().splitlines() if line.strip()]
    distance_rows = {}
    if args.distances:
        distance_rows = {r["id"]: r.get("object_distances") for r in
                         (json.loads(line) for line in Path(args.distances).read_text().splitlines() if line.strip())}

    out_rows, by_category = [], {}
    for scene_row in scene_rows:
        iid = scene_row["id"]
        truth = truth_rows.get(iid)
        if truth is None or truth["split"] != "dev":
            continue
        candidates = map_to_candidates(scene_row, descriptors, tag_search, cap=args.cap)
        result = best_rule(iid, scene_row, candidates, truth, distance_rows.get(iid))
        row = {"id": iid, "category": truth["category"], "names": result["names"],
              "combo": result["combo"], **result["score"]}
        out_rows.append(row)
        by_category.setdefault(truth["category"], []).append(row)

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        for row in out_rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    print("all", _rate(out_rows))
    countryside_coast = [r for r in out_rows if r["category"] in ("countryside", "coast")]
    print("countryside+coast", _rate(countryside_coast))
    for cat, rows in sorted(by_category.items()):
        print(cat, _rate(rows))


def cmd_fetch_distances(args) -> None:
    """A separate nano run on the dev images with the extended distance/direction schema
    (`image_lab.run.EXT_SYSTEM_PROMPT` / `EXT_SCENE_SCHEMA`); resumable and budget-aware like
    `image_lab.run`'s own call."""
    import os

    from openai import OpenAI

    from .commons import prefer_ipv4
    from .run import EXT_SCENE_SCHEMA, EXT_SYSTEM_PROMPT, call_scene, downscale, load_done

    prefer_ipv4()
    client = OpenAI(api_key=os.environ["LLM_API_KEY"], base_url=os.environ["LLM_BASE_URL"])
    truth_rows = [json.loads(line) for line in Path(args.truth).read_text().splitlines() if line.strip()]
    truth_rows = [t for t in truth_rows if t["split"] == "dev"]
    test_dir = Path(args.truth).parent

    done = load_done(Path(args.out))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    spent, stopped, n = 0.0, False, 0
    with open(args.out, "a", encoding="utf-8") as handle:
        for truth in truth_rows:
            if truth["id"] in done:
                continue
            if args.budget is not None and args.spent_so_far + spent >= args.budget:
                stopped = True
                break
            image_bytes = downscale(test_dir / truth["file"], args.size)
            scene, info = call_scene(client, args.model, image_bytes, detail=args.detail,
                                     system_prompt=EXT_SYSTEM_PROMPT, schema=EXT_SCENE_SCHEMA, max_tokens=900)
            spent += info["cost_usd"]
            row = {"id": truth["id"], "model": args.model, **(scene or {}), "cost_usd": info["cost_usd"],
                  "seconds": info["seconds"], "prompt_tokens": info["prompt_tokens"],
                  "completion_tokens": info["completion_tokens"]}
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()
            n += 1
            print(truth["id"], "cost", round(info["cost_usd"], 6), flush=True)
    print(json.dumps({"spent": round(spent, 6), "stopped": stopped, "n": n}, indent=2))


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--truth", required=True)
    p.add_argument("--scenes", required=True)
    p.add_argument("--distances", default=None, help="extended-schema run (optional)")
    p.add_argument("--out", required=True)
    p.add_argument("--cap", type=int, default=12)
    p = sub.add_parser("fetch-distances")
    p.add_argument("--truth", required=True)
    p.add_argument("--model", default="GPT-5-nano")
    p.add_argument("--size", type=int, default=1024)
    p.add_argument("--detail", default="low")
    p.add_argument("--out", required=True)
    p.add_argument("--budget", type=float, default=None)
    p.add_argument("--spent-so-far", type=float, default=0.0)
    args = parser.parse_args(argv)
    {"run": cmd_run, "fetch-distances": cmd_fetch_distances}[args.cmd](args)


if __name__ == "__main__":
    main()
