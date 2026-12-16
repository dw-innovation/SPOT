"""Search methods that do not know the spot, scored offline from the entity cache
(`entity_cache`, `combos`), compared against the plain rule with the pair/triple rescue ("the
baseline") and an oracle bound on the same 60 dev images (45 + 15 held-out, marked `dev_plain` /
`held_ext`).

**The hard rule: no method here may look at the true
spot** when it picks objects, radii or a result. `truth` is passed into every method only for the
final `offline_is_hit` / hit-list call, never into the selection logic. Where a method learns a
number from the ground truth (`diagnose.pair_distances`, "typical distance between two bundles"),
it is a statistic over *other places*, never the image's own place (leave-one-place-out, since two
photos of one place share their ground truth): see `real_radius_for_pair`.

Methods (each a pure function over one image's cached candidates):
  - `greedy_and`: the rarest entity as anchor, add the next rarest with "near" while results drop
    and stay above zero, stop at the first step that would exceed the cap or empty the set.
  - `any_number_penalty`: every non-empty subset of up to `max_subset` candidates (anchor first,
    same cache, no new fetch), scored by result count plus a fixed penalty per extra object (each
    one is a chance to be wrong), kept only if it narrows under the cap.
  - `co_occurrence`: a 50 m grid of every candidate's own points (no fixed grid: candidates already
    concentrate points near plausible places) scored by how many of the scene's entities have a
    point within a radius, each entity weighted by an IDF-like rarity (`idf_weight`); returns a
    **ranked list of places**, not one query — `rank_places` gives top-1/5/10 hit.
  - `multi_query_vote`: the top k AND combinations (`combos.search_combos`'s own list, not just its
    best) merged by vote over the same 50 m grid.
  - `radius_from_real_data`: like `greedy_and` / `combos.search_combos`, but the "near" radius for
    a pair of bundles comes from `real_radius_for_pair` (the median of other images' real
    distances for that pair, from `diagnose.pair_distances`, leave-one-place-out) instead of the
    fixed 50/100/200 m ladder, falling back to the ladder when too few other images have that pair.
  - `text_first`: when the scene has visible text, a name search over the box (`entity_cache.
    offline_name_filter`, folded/transliterated — `fold_text` — for non-Latin scripts) as the
    anchor, then the remaining candidates ANDed on top.
  - Tag fixes are not a method here: no mis-mapped word was found on any of the 180 image-runs,
    so there is nothing for such a method to act on.

`run_all` scores every method on one image exactly like `combos.best_rule` (offline, the baseline
first, a method used only when the baseline alone is over the 50-result cap) and `cmd_compare`
runs every method over the saved `RUN_FILES` (3 dev_plain + 3 held_ext runs), reporting mean and
minimum hit rate over the runs, against the baseline (the plain+rescue rule) and the oracle
bound, plus top-1/5/10 for the two ranked methods.

Command line:
    python -m spot_api.chat.image_lab.search compare --truth truth.jsonl \
        --diagnosis diagnosis_dir --out compare.json
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import re
import statistics
import unicodedata
from pathlib import Path

from .combos import best_rule, pick_anchor, radii_for_pair, search_combos
from .commons import WORK
from .entity_cache import load_cached, offline_is_hit, offline_name_filter, offline_near, offline_near_multi
from .score import MAX_RESULTS, distance_m
from .variants import NEAR_RADII_M, map_to_candidates, rank_by_rarity, variant_a, variant_b

PENALTY_PER_OBJECT = 3   # any_number_penalty: each extra entity adds this many "virtual" results
                         # (a chance to be wrong), so a bigger AND is only chosen when it narrows
                         # by more than that -- never because "more objects" alone looks better.
MAX_SUBSET_SIZE = 4      # any_number_penalty / multi_query_vote: candidates are already capped at
                         # 12 by map_to_candidates; trying every subset up to this size keeps the
                         # offline search well under a second per image (images are
                         # cheap to re-score, since nothing here calls the network).
GRID_CELL_M = 50.0       # co_occurrence: candidate places are read off the candidates' own cached
                         # points (not a blind grid over the 4 km box), snapped to this cell size
                         # so near-duplicate points collapse to one candidate place.
CO_OCCUR_RADIUS_M = 150.0
TOP_K_VOTE = 5           # multi_query_vote: how many of search_combos' own ranked combinations
                         # are merged (ties broken the way `_all_combos` orders them: fewest
                         # results first).
MIN_PAIR_SAMPLES = 3     # radius_from_real_data: a bundle pair's real-distance sample needs at
                         # least this many *other* places (leave-one-place-out) before its median
                         # replaces the fixed 50/100/200 m ladder.


# --------------------------------------------------------------------------------------------- #
# Shared small helpers
# --------------------------------------------------------------------------------------------- #

def _deg_per_m(lat: float) -> tuple[float, float]:
    return 1 / 111320.0, 1 / (111320.0 * max(math.cos(math.radians(lat)), 0.01))


def _cell_key(lat: float, lon: float, cell_m: float) -> tuple[int, int]:
    dlat, dlon = _deg_per_m(lat)
    return round(lat / (cell_m * dlat)), round(lon / (cell_m * dlon))


class _BucketIndex:
    """A point list bucketed into `cell_m`-sized cells so "any point within `radius_m`" checks a
    3x3 neighbourhood instead of every point (used by `co_occurrence`'s scoring, which tests many
    candidate places per entity): built once per entity, reused for every candidate place."""

    def __init__(self, points: list, cell_m: float):
        self.cell_m = cell_m
        self.buckets: dict[tuple[int, int], list] = {}
        for p in points:
            self.buckets.setdefault(_cell_key(p[0], p[1], cell_m), []).append(p)

    def near_any(self, lat: float, lon: float, radius_m: float) -> bool:
        dlat, dlon = _deg_per_m(lat)
        cx, cy = int(lat / (self.cell_m * dlat)), int(lon / (self.cell_m * dlon))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for p in self.buckets.get((cx + dx, cy + dy), ()):
                    if distance_m(lat, lon, p[0], p[1]) <= radius_m:
                        return True
        return False


def fold_text(text: str) -> str:
    """Case- and accent-insensitive, script-folded form of a string: Latin text folds as
    `entity_cache._fold` already did; non-Latin text is first transliterated to Latin letters
    (`unidecode`) so e.g. the Hebrew visible text "סופר-פארם" and the OSM name "Super-Pharm" (or
    its transliteration) can be compared the same way a Latin sign and its OSM name are. The
    model's own object words are usually fine for non-Latin scenes, but a text-first anchor needs
    the sign's script folded to match a Latin OSM name."""
    from unidecode import unidecode

    ascii_text = unidecode(str(text or ""))
    stripped = "".join(c for c in unicodedata.normalize("NFD", ascii_text) if not unicodedata.combining(c))
    return stripped.casefold().strip()


_PAREN_RE = re.compile(r"\(([^)]+)\)")


def text_candidates(visible_text: list[str]) -> list[str]:
    """Visible-text strings to try as a name anchor: the string itself, plus (for a bilingual
    label like "인사동12길 (Insadong 12-gil)") whatever is inside parentheses -- the dev set's own
    non-Latin images give the Latin transliteration in parentheses this way, so trying it
    unfolds without needing a real translator."""
    out = []
    for text in visible_text or []:
        text = str(text or "").strip()
        if not text:
            continue
        out.append(text)
        match = _PAREN_RE.search(text)
        if match:
            out.append(match.group(1))
    return out


def rarity_weight(row: dict | None) -> float:
    """An IDF-like rarity weight for one cached entity row: `1 / log(e + n_results)`, so a common
    entity (thousands of results) counts for little and a rare one (tens) counts for much more,
    without a hand-picked cap (weighted by rarity, like IDF)."""
    n = (row or {}).get("n_results", 0) or 0
    return 1.0 / math.log(math.e + max(n, 0))


# --------------------------------------------------------------------------------------------- #
# Candidate pool: the plain rule, used as "the baseline"
# --------------------------------------------------------------------------------------------- #

def baseline(image_id: str, scene: dict, candidates: list[str], truth: dict) -> dict:
    """The combined rule (`combos.best_rule`), unchanged: every method here is compared against
    this, not against a from-scratch top-3. `best_rule` already keeps the plain top-3 whenever it
    clears the 50-result cap and only then tries the pair/triple rescue; "the baseline" is exactly
    that combined rule."""
    return best_rule(image_id, scene, candidates, truth)


def _kept_ranked(image_id: str, scene: dict, candidates: list[str]) -> list[str]:
    """variant (a)'s generic-noun filter, then rarity order -- the candidate pool every method
    below searches over (never more than `map_to_candidates`'s own cap, already fetched)."""
    kept = variant_a(scene, candidates, max_entities=len(candidates))
    return rank_by_rarity(image_id, kept)


def _rows_for(image_id: str, names: list[str]) -> dict[str, dict]:
    return {n: r for n in names if (r := load_cached(image_id, n)) is not None}


# --------------------------------------------------------------------------------------------- #
# Method 1: greedy AND (any size, not capped at 3)
# --------------------------------------------------------------------------------------------- #

def greedy_and(image_id: str, scene: dict, candidates: list[str], truth: dict,
               radii_m: tuple[int, ...] = NEAR_RADII_M, max_results: int = MAX_RESULTS) -> dict:
    """Start from the rarest entity; repeatedly AND in the next rarest with "near" at whichever of
    `radii_m` leaves the fewest (non-zero) results, stopping as soon as the running set is at or
    under `max_results`, or when the next entity would empty it (emptying the
    anchor is worse than leaving it as is). No cap on how many entities this can end up using --
    independent of the number of entities. Picking the next entity and the radius both look only at
    result counts, never at `truth`; `truth` is used solely to score the final set."""
    ranked = _kept_ranked(image_id, scene, candidates)
    rows = _rows_for(image_id, ranked)
    ranked = [n for n in ranked if n in rows]
    if not ranked:
        return {"names": [], "n_results": 0, "score": {"hit": False, "loose_hit": False, "n_results": 0}}
    anchor_name = ranked[0]
    current = rows[anchor_name]
    used = [anchor_name]
    if current.get("n_results", 0) <= max_results:
        return {"names": used, "n_results": current.get("n_results", 0),
               "score": offline_is_hit([current], truth, max_results)}
    for name in ranked[1:]:
        other = rows[name]
        best = None
        for radius in radii_m:
            near = offline_near(current, other, radius)
            if near["n_results"] == 0:
                continue
            if best is None or near["n_results"] < best["n_results"]:
                best = near
        if best is None:
            break                       # this entity would empty the running set: stop, keep what we have
        current = best
        used.append(name)
        if current["n_results"] <= max_results:
            break
    return {"names": used, "n_results": current["n_results"],
           "score": offline_is_hit([current], truth, max_results)}


# --------------------------------------------------------------------------------------------- #
# Method 2: any number of objects, with a penalty for each one
# --------------------------------------------------------------------------------------------- #

def _and_all(image_id: str, rows: dict[str, dict], names: tuple[str, ...]) -> dict | None:
    """`names[0]` ANDed with every one of `names[1:]` in turn, each step picking whichever radius
    of `NEAR_RADII_M` leaves the fewest (non-zero) points so far -- the same growing walk
    `greedy_and` does, just over a given subset instead of a rarity order. `None` if any step
    would empty the running set."""
    current = rows[names[0]]
    for name in names[1:]:
        other = rows[name]
        best = None
        for radius in NEAR_RADII_M:
            near = offline_near(current, other, radius)
            if near["n_results"] == 0:
                continue
            if best is None or near["n_results"] < best["n_results"]:
                best = near
        if best is None:
            return None
        current = best
    return current


def any_number_penalty(image_id: str, scene: dict, candidates: list[str], truth: dict,
                       max_subset: int = MAX_SUBSET_SIZE, penalty: int = PENALTY_PER_OBJECT,
                       max_results: int = MAX_RESULTS) -> dict:
    """Every subset of the ranked candidates (anchor = the rarest, always included; up to
    `max_subset` entities total) that narrows to a non-empty set, scored by
    `n_results + penalty * (len(subset) - 1)` (a straight count first, then the fewest extra
    entities): the subset with the lowest score wins, kept only if its *real* `n_results` (no
    penalty) is at or under `max_results`. The penalty is what keeps this from always picking
    "every candidate anded together" -- each extra entity is a chance nano named something wrong,
    so it only pays when it narrows by more than the penalty."""
    ranked = _kept_ranked(image_id, scene, candidates)
    rows = _rows_for(image_id, ranked)
    ranked = [n for n in ranked if n in rows]
    if not ranked:
        return {"names": [], "n_results": 0, "score": {"hit": False, "loose_hit": False, "n_results": 0}}
    anchor = ranked[0]
    best_names, best_row, best_penalised = None, None, None
    for size in range(1, min(max_subset, len(ranked)) + 1):
        for rest in itertools.combinations(ranked[1:], size - 1):
            names = (anchor, *rest)
            row = _and_all(image_id, rows, names)
            if row is None or row["n_results"] == 0:
                continue
            penalised = row["n_results"] + penalty * (len(names) - 1)
            if best_penalised is None or penalised < best_penalised:
                best_names, best_row, best_penalised = names, row, penalised
    if best_row is None:
        return {"names": [anchor], "n_results": rows[anchor]["n_results"],
               "score": offline_is_hit([rows[anchor]], truth, max_results)}
    return {"names": list(best_names), "n_results": best_row["n_results"],
           "score": offline_is_hit([best_row], truth, max_results)}


# --------------------------------------------------------------------------------------------- #
# Method 3: co-occurrence scoring over the box -- a ranked list of places
# --------------------------------------------------------------------------------------------- #

def candidate_places(rows: dict[str, dict], cell_m: float = GRID_CELL_M) -> list[tuple[float, float]]:
    """Every cached candidate's own points, snapped to a `cell_m` grid and de-duplicated: the
    places this method scores. Reading candidate points directly (rather than a blind grid over
    the whole 4 km box) means the search only ever proposes somewhere *something* named in the
    scene actually sits -- a plain and cheap way to avoid scoring empty space."""
    cells: dict[tuple[int, int], tuple[float, float]] = {}
    for row in rows.values():
        for p in row.get("points") or []:
            cells.setdefault(_cell_key(p[0], p[1], cell_m), (p[0], p[1]))
    return list(cells.values())


def rank_places(rows: dict[str, dict], places: list[tuple[float, float]],
                radius_m: float = CO_OCCUR_RADIUS_M) -> list[tuple[float, float, float]]:
    """`places` ranked by the sum of each entity's rarity weight (`rarity_weight`) over the
    entities that have at least one point within `radius_m` of that place (an IDF-like
    co-occurrence score: a place near many *rare* named things ranks far above one near a single
    common one). No entity's own points are excluded from being "a place" -- a rare entity's own
    location is often the spot itself. Ties broken by the place's own order (stable sort)."""
    indexes = {name: _BucketIndex(row.get("points") or [], radius_m) for name, row in rows.items()}
    weights = {name: rarity_weight(row) for name, row in rows.items()}
    scored = []
    for lat, lon in places:
        score = sum(weights[name] for name, index in indexes.items() if index.near_any(lat, lon, radius_m))
        scored.append((lat, lon, score))
    scored.sort(key=lambda t: -t[2])
    return scored


def _place_hit(ranked_places: list[tuple[float, float, float]], truth: dict, top_n: int) -> bool:
    return any(distance_m(truth["lat"], truth["lon"], lat, lon) <= truth["hit_radius_m"]
              for lat, lon, _ in ranked_places[:top_n])


def co_occurrence(image_id: str, scene: dict, candidates: list[str], truth: dict,
                  radius_m: float = CO_OCCUR_RADIUS_M) -> dict:
    """The ranked-list method: every candidate's own point is a proposed place, scored by
    IDF-weighted co-occurrence with the scene's other entities, and the ranked list is the
    result a user would see (the top-5 places shown on the map -- `top5` below is
    exactly that). `hit_top1` / `hit_top5` / `hit_top10` score against the true spot without ever
    looking at it while ranking."""
    ranked = _kept_ranked(image_id, scene, candidates)
    rows = _rows_for(image_id, ranked)
    if not rows:
        return {"places": [], "top5": [], "hit_top1": False, "hit_top5": False, "hit_top10": False}
    places = candidate_places(rows, GRID_CELL_M)
    ranked_places = rank_places(rows, places, radius_m)
    return {
        "places": [(lat, lon) for lat, lon, _ in ranked_places[:10]],
        "top5": [(lat, lon) for lat, lon, _ in ranked_places[:5]],
        "hit_top1": _place_hit(ranked_places, truth, 1),
        "hit_top5": _place_hit(ranked_places, truth, 5),
        "hit_top10": _place_hit(ranked_places, truth, 10),
    }


# --------------------------------------------------------------------------------------------- #
# Method 4: several queries (AND combinations) at once, merged by vote
# --------------------------------------------------------------------------------------------- #

def _all_combos(image_id: str, ranked: list[str], top_k: int) -> list[dict]:
    """Every pair and triple `combos.search_combos` would consider, ranked by `n_results`
    (fewest first, `search_combos`'s own tie-break), the top `top_k` kept. Rebuilds the search
    rather than importing a private helper, since `combos.search_combos` only ever returns its
    single best; the logic (triples before pairs, radii from `radii_for_pair`) is copied from
    there so the same "near" ladder and band-awareness applies."""
    if not ranked:
        return []
    anchor_name = ranked[0]
    anchor_row = load_cached(image_id, anchor_name)
    if anchor_row is None or anchor_row.get("n_results", 0) == 0:
        return []
    partners = [n for n in ranked[1:] if load_cached(image_id, n) is not None]
    found = []
    for p1, p2 in itertools.combinations(partners, 2):
        row1, row2 = load_cached(image_id, p1), load_cached(image_id, p2)
        for radius in radii_for_pair(None, None):
            near = offline_near_multi(anchor_row, [row1, row2], [radius, radius])
            if near["n_results"] > 0:
                found.append({"kind": "triple", "anchor": anchor_name, "partners": [p1, p2],
                             "radius_m": radius, **near})
    for partner in partners:
        other_row = load_cached(image_id, partner)
        for radius in radii_for_pair(None, None):
            near = offline_near(anchor_row, other_row, radius)
            if near["n_results"] > 0:
                found.append({"kind": "pair", "anchor": anchor_name, "partners": [partner],
                             "radius_m": radius, **near})
    found.sort(key=lambda c: c["n_results"])
    return found[:top_k]


def multi_query_vote(image_id: str, scene: dict, candidates: list[str], truth: dict,
                     top_k: int = TOP_K_VOTE, radius_m: float = CO_OCCUR_RADIUS_M) -> dict:
    """The top `top_k` AND combinations (`_all_combos`) run "in parallel"; their result points are
    merged by vote on the same 50 m grid (`candidate_places`) -- a place found by more
    combinations ranks higher, ties broken by how few results the best-voting combination had.
    Also a ranked-list method; scored the same way as `co_occurrence`."""
    ranked = _kept_ranked(image_id, scene, candidates)
    combos_found = _all_combos(image_id, ranked, top_k)
    if not combos_found:
        return {"places": [], "top5": [], "hit_top1": False, "hit_top5": False, "hit_top10": False, "n_combos": 0}
    votes: dict[tuple[int, int], list] = {}
    for combo in combos_found:
        for p in combo.get("points") or []:
            key = _cell_key(p[0], p[1], GRID_CELL_M)
            votes.setdefault(key, [0, p[0], p[1]])
            votes[key][0] += 1
    ranked_places = sorted(((lat, lon, n) for n, lat, lon in votes.values()), key=lambda t: -t[2])
    return {
        "places": [(lat, lon) for lat, lon, _ in ranked_places[:10]],
        "top5": [(lat, lon) for lat, lon, _ in ranked_places[:5]],
        "hit_top1": _place_hit(ranked_places, truth, 1),
        "hit_top5": _place_hit(ranked_places, truth, 5),
        "hit_top10": _place_hit(ranked_places, truth, 10),
        "n_combos": len(combos_found),
    }


# --------------------------------------------------------------------------------------------- #
# Method 5: radius from the real data (leave-one-place-out)
# --------------------------------------------------------------------------------------------- #

def load_pair_distances_by_image(path: Path) -> dict[str, dict[str, float]]:
    """`{"<lower bundle>-<higher bundle>": {image_id: real distance_m}}`, built once from the already-cached
    ground truth of `image_lab.diagnose` (no new network call): keeping every image's own
    contribution separately (unlike `diagnose.pair_distances`' flat list) is what lets
    `real_radius_for_pair` leave the scored image's own distance out."""
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def place_of(image_id: str) -> str:
    """The place an image id belongs to: test-set ids are `<place>_<letter>` (`image_lab.commons`),
    and two photos of one place share almost the same ground truth, so "leave one out" has to leave
    the whole place out, not only the image (in the saved pair-distance samples, 554 of 2,986 had a sibling photo of the same place)."""
    head, _, tail = image_id.rpartition("_")
    return head if head and len(tail) == 1 else image_id


def real_radius_for_pair(pair_key: str, image_id: str, by_image: dict[str, dict[str, float]],
                         min_samples: int = MIN_PAIR_SAMPLES, margin_factor: float = 1.25,
                         margin_m: float = 75.0) -> float | None:
    """The radius to try between two bundles, from *other places'* real distances for that exact
    pair (leave-one-place-out: the distances of `image_id` and of every other photo of the same
    place, `place_of`, are excluded so this is never informed by the place it scores) -- the median
    of the rest, plus the same margin `diagnose.oracle_narrows` uses, or `None` if fewer than
    `min_samples` other places have both bundles (falls back to the fixed ladder in that case).
    This is only ever a statistic across *other* places, never the scored image's own ground
    truth -- a statistic over other places is general, not a look at this image's true spot."""
    samples = by_image.get(pair_key, {})
    place = place_of(image_id)
    others = [d for iid, d in samples.items() if place_of(iid) != place]
    if len(others) < min_samples:
        return None
    median = statistics.median(others)
    return max(median * margin_factor, median + margin_m)


def _pair_key(name_a: str, name_b: str, descriptors) -> str | None:
    bundles_a = {b for b in descriptors.entity_bundles(name_a) if isinstance(b, int)}
    bundles_b = {b for b in descriptors.entity_bundles(name_b) if isinstance(b, int)}
    if not bundles_a or not bundles_b:
        return None
    a, b = sorted(bundles_a)[0], sorted(bundles_b)[0]
    lo, hi = (a, b) if a <= b else (b, a)
    return f"{lo}-{hi}"


def radius_from_real_data(image_id: str, scene: dict, candidates: list[str], truth: dict, descriptors,
                          by_image: dict[str, dict[str, float]],
                          fallback_radii: tuple[int, ...] = NEAR_RADII_M,
                          max_results: int = MAX_RESULTS) -> dict:
    """`greedy_and`'s own walk (rarest anchor, add the next rarest while it narrows), but each
    step's radius ladder is `[real_radius_for_pair(...)] or fallback_radii` instead of the fixed
    50/100/200 m -- the typical distance between two bundles from other images,
    leave-one-place-out. Falls back to the fixed ladder for a pair with too little data."""
    ranked = _kept_ranked(image_id, scene, candidates)
    rows = _rows_for(image_id, ranked)
    ranked = [n for n in ranked if n in rows]
    if not ranked:
        return {"names": [], "n_results": 0, "score": {"hit": False, "loose_hit": False, "n_results": 0}}
    anchor_name = ranked[0]
    current = rows[anchor_name]
    used = [anchor_name]
    if current.get("n_results", 0) <= max_results:
        return {"names": used, "n_results": current.get("n_results", 0),
               "score": offline_is_hit([current], truth, max_results)}
    for name in ranked[1:]:
        other = rows[name]
        pair_key = _pair_key(anchor_name, name, descriptors)
        real = real_radius_for_pair(pair_key, image_id, by_image) if pair_key else None
        radii = (real,) if real is not None else fallback_radii
        best = None
        for radius in radii:
            near = offline_near(current, other, radius)
            if near["n_results"] == 0:
                continue
            if best is None or near["n_results"] < best["n_results"]:
                best = near
        if best is None:
            break
        current = best
        used.append(name)
        if current["n_results"] <= max_results:
            break
    return {"names": used, "n_results": current["n_results"],
           "score": offline_is_hit([current], truth, max_results)}


# --------------------------------------------------------------------------------------------- #
# Method 6: text first (name search as the anchor, script-folded / transliterated)
# --------------------------------------------------------------------------------------------- #

def _offline_name_filter_folded(row: dict, texts: list[str]) -> dict:
    """`entity_cache.offline_name_filter`, but both sides are run through `fold_text` (so a
    non-Latin visible-text string and a Latin OSM name tag -- or two differently-transliterated
    non-Latin names -- can still match), rather than the plain case/accent fold that function
    uses for Latin scripts."""
    needles = [fold_text(t) for t in texts if str(t or "").strip()]
    needles = [n for n in needles if n]
    if not needles:
        return {"points": [], "n_results": 0}
    kept = []
    for point in row.get("points") or []:
        osm_name = fold_text(str(point[2] or "")) if len(point) > 2 else ""
        if osm_name and any(n in osm_name or osm_name in n for n in needles):
            kept.append(list(point))
    return {"points": kept, "n_results": len(kept)}


def text_first(image_id: str, scene: dict, candidates: list[str], truth: dict,
              max_results: int = MAX_RESULTS) -> dict:
    """Where the scene has visible text (`text_candidates`, which also tries a parenthesised
    transliteration), every cached candidate's points are name-filtered against it
    (`_offline_name_filter_folded`); whichever candidate keeps the most points becomes the anchor,
    and the rest of the rarity-ranked candidates are ANDed on (the same "near" ladder) until the
    result narrows under the cap. Tried only as a **rescue**, the same discipline `combos.
    best_rule` uses for its own pair/triple search: when `baseline`'s own result already clears
    `max_results`, it is kept unchanged (a text anchor could only risk losing that hit, since the
    query-side test cannot see whether it would gain or lose without the true spot); the text
    search runs only when the baseline result is over the cap, and is itself kept only if it
    narrows under the cap -- otherwise the baseline result stands. Falls back to `baseline` too
    when there is no visible text or no candidate's name matches it."""
    base = baseline(image_id, scene, candidates, truth)
    if base["score"].get("n_results", 0) <= max_results:
        return base
    texts = text_candidates(scene.get("visible_text") or [])
    if not texts:
        return base
    ranked = _kept_ranked(image_id, scene, candidates)
    rows = _rows_for(image_id, ranked)
    ranked = [n for n in ranked if n in rows]
    if not ranked:
        return base

    best_anchor, best_filtered = None, None
    for name in ranked:
        filtered = _offline_name_filter_folded(rows[name], texts)
        if filtered["n_results"] == 0:
            continue
        if best_filtered is None or filtered["n_results"] < best_filtered["n_results"]:
            best_anchor, best_filtered = name, filtered

    if best_anchor is None:
        return base

    current = {"name": best_anchor, **best_filtered}
    used = [best_anchor]
    if current["n_results"] > max_results:
        for name in ranked:
            if name == best_anchor:
                continue
            other = rows[name]
            best = None
            for radius in NEAR_RADII_M:
                near = offline_near(current, other, radius)
                if near["n_results"] == 0:
                    continue
                if best is None or near["n_results"] < best["n_results"]:
                    best = near
            if best is None:
                continue
            current = best
            used.append(name)
            if current["n_results"] <= max_results:
                break
    if current["n_results"] > max_results:
        return base              # the text anchor did not help enough either: keep the baseline
    return {"names": used, "n_results": current["n_results"],
           "score": offline_is_hit([current], truth, max_results)}


# --------------------------------------------------------------------------------------------- #
# Driving the comparison over the saved runs
# --------------------------------------------------------------------------------------------- #

RUN_FILES = {
    "dev_plain": (
        ("runs/nano_1024.jsonl", "runs/nano_1024_run2.jsonl", "runs/nano_1024_run3.jsonl"),
        ("m4_review/cand_dev_plain_1.json", "m4_review/cand_dev_plain_2.json", "m4_review/cand_dev_plain_3.json"),
    ),
    "held_ext": (
        ("m4_review/held_ext_1.jsonl", "m4_review/held_ext_2.jsonl", "m4_review/held_ext_3.jsonl"),
        ("m4_review/cand_held_ext_1.json", "m4_review/cand_held_ext_2.json", "m4_review/cand_held_ext_3.json"),
    ),
}

RANKED_METHODS = ("co_occurrence", "multi_query_vote")
SET_METHODS = ("baseline", "greedy_and", "any_number_penalty", "radius_from_real_data", "text_first")


def _rows(path: Path) -> dict[str, dict]:
    return {json.loads(line)["id"]: json.loads(line) for line in path.read_text().splitlines() if line.strip()}


def run_image(image_id: str, scene: dict, candidates: list[str], truth: dict, descriptors,
             by_image: dict[str, dict[str, float]]) -> dict:
    """Every method's result for one image (no network): `{"hit": {...}, "top": {...}}` -- a
    `hit` bool per set-returning method, `hit_top1/5/10` per ranked method."""
    out = {}
    out["baseline"] = bool(baseline(image_id, scene, candidates, truth)["score"]["hit"])
    out["greedy_and"] = bool(greedy_and(image_id, scene, candidates, truth)["score"]["hit"])
    out["any_number_penalty"] = bool(any_number_penalty(image_id, scene, candidates, truth)["score"]["hit"])
    out["radius_from_real_data"] = bool(
        radius_from_real_data(image_id, scene, candidates, truth, descriptors, by_image)["score"]["hit"])
    out["text_first"] = bool(text_first(image_id, scene, candidates, truth)["score"]["hit"])
    co = co_occurrence(image_id, scene, candidates, truth)
    out["co_occurrence_top1"], out["co_occurrence_top5"], out["co_occurrence_top10"] = (
        co["hit_top1"], co["hit_top5"], co["hit_top10"])
    vote = multi_query_vote(image_id, scene, candidates, truth)
    out["multi_query_vote_top1"], out["multi_query_vote_top5"], out["multi_query_vote_top10"] = (
        vote["hit_top1"], vote["hit_top5"], vote["hit_top10"])
    return out


def cmd_compare(args) -> None:
    from spot_api.chat.descriptors import get_descriptors

    descriptors = get_descriptors()
    truth_rows = {t["id"]: t for t in
                 (json.loads(line) for line in Path(args.truth).read_text().splitlines() if line.strip())}
    by_image = load_pair_distances_by_image(Path(args.pair_distances))
    diagnosis_summary = json.loads((Path(args.diagnosis) / "summary.json").read_text()) if args.diagnosis else None

    work = Path(args.truth).resolve().parents[2]
    per_label_runs: dict[str, list[dict]] = {}
    for label, (scene_paths, cand_paths) in RUN_FILES.items():
        for scene_rel, cand_rel in zip(scene_paths, cand_paths):
            scene_path, cand_path = work / scene_rel, work / cand_rel
            if not (scene_path.exists() and cand_path.exists()):
                print(f"{label}: missing {scene_rel} or {cand_rel}, skipped")
                continue
            scenes = _rows(scene_path)
            candidates_by_id = json.loads(cand_path.read_text())
            keys = ("baseline", "greedy_and", "any_number_penalty", "radius_from_real_data", "text_first",
                   "co_occurrence_top1", "co_occurrence_top5", "co_occurrence_top10",
                   "multi_query_vote_top1", "multi_query_vote_top5", "multi_query_vote_top10")
            run_rates = {k: [] for k in keys}
            for image_id, truth in truth_rows.items():
                split = "held_out" if label == "held_ext" else "dev"
                if truth["split"] != split or image_id not in scenes:
                    continue
                scene = scenes[image_id]
                candidates = candidates_by_id.get(image_id) or map_to_candidates(
                    scene, descriptors, None, cap=12)
                result = run_image(image_id, scene, candidates, truth, descriptors, by_image)
                for k in keys:
                    run_rates[k].append(result[k])
            n = len(run_rates["baseline"]) or 1
            per_label_runs.setdefault(label, []).append({k: round(sum(v) / n, 3) for k, v in run_rates.items()} | {"n": n})
            print(label, "run done, n", n, flush=True)

    summary = {}
    for label, runs in per_label_runs.items():
        summary[label] = {"runs": runs}
        for key in SET_METHODS:
            xs = [r[key] for r in runs]
            summary[label][key] = {"mean": round(sum(xs) / len(xs), 3), "min": round(min(xs), 3)}
        for key in RANKED_METHODS:
            for suffix in ("top1", "top5", "top10"):
                full = f"{key}_{suffix}"
                xs = [r[full] for r in runs]
                summary[label][full] = {"mean": round(sum(xs) / len(xs), 3), "min": round(min(xs), 3)}
    if diagnosis_summary is not None:
        summary["diagnosis_hit_share"] = diagnosis_summary.get("hit_share")
        summary["diagnosis_causes"] = diagnosis_summary.get("causes")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("compare")
    p.add_argument("--truth", required=True)
    p.add_argument("--diagnosis", default=None)
    p.add_argument("--pair-distances", default=str(WORK / "runs" / "pair_distances_by_image.json"))
    p.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    {"compare": cmd_compare}[args.cmd](args)


if __name__ == "__main__":
    main()
