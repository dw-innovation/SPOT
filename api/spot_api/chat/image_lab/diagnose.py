"""Diagnosis against the real map, automated.

An earlier offline breakdown had two looseness problems that this module fixes:
- "a right object within the hit radius" meant *any* cached candidate entity that happened to have
  a point near the spot, not a check that the entity is really the hand list's object there. Here,
  "really there" comes from a fresh ground-truth fetch (`fetch-ground`) around each true spot,
  every element's tags matched against SPOT's bundle table (`image_lab.osm_tags`), so "object X is
  really near the spot" means an OSM element that really carries bundle X's tags is within the
  image's own hit radius -- not an accident of the candidate list.
- the oracle only tried pairs/triples of the top-12 candidates at three fixed radii (50/100/200 m).
  Here the oracle (`oracle_narrows`) uses every size of AND-combination (not capped at 3) of the
  bundles that are really there, with a radius computed from the *real* distance between their
  near-spot elements (plus a margin), not a guessed ladder.

One cause per miss, in a fixed order:
    not mapped / object not seen / tag mis-mapped / right objects but not picked /
    picked but the radius too small or too large / picked and near, but no combination narrows to 50
(`classify_miss`). A hit is not a miss and gets no cause.

Ground truth: one Overpass call per image (`around:<hit_radius_m>`, tag-filtered so untagged nodes
are not even sent back, `out count` then `out tags center <cap>`), cached under
`data/work/images/cache/ground/<image id>.json`, three endpoints tried in order like
`image_lab.entity_cache`, at most 1 request/second, resumable (an already-cached image is
skipped). `GROUND_CAP` elements is far above every count measured while building this (a few
thousand at 300 m, a few thousand at 1,000 m); a count above the cap is marked truncated, since a
few thousand out of a cap exactly like that could miss an element and wrongly call a bundle
"not there".

The oracle's AND-combinations reuse `image_lab.entity_cache`'s already-fetched, box-wide candidate
cache (every candidate, up to 12 per image, has normally been fetched already, so a
"really there" bundle that is also one of nano's candidates needs no new Overpass call); a bundle
that is really there but was never a candidate is fetched once more, the same way, and added to
the same cache.

Command line:
    python -m spot_api.chat.image_lab.diagnose fetch-ground --truth truth.jsonl
    python -m spot_api.chat.image_lab.diagnose run --truth truth.jsonl --out diagnosis
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

from .commons import USER_AGENT, WORK, prefer_ipv4
from .entity_cache import ENDPOINTS, cache_path, fetch_image, load_cached, offline_near, offline_near_multi
from .osm_tags import display_name, get_index
from .score import box_around, distance_m

GROUND = WORK / "cache" / "ground"
GROUND_CAP = 8000
NEAR_MARGIN_M = 75.0      # added to a real pairwise distance before trying it as a "near" radius
NEAR_MARGIN_FACTOR = 1.25
MAX_RESULTS = 50
CAUSE_ORDER = (
    "not mapped", "object not seen", "tag mis-mapped", "right objects but not picked",
    "picked but the radius too small or too large", "picked and near, but no combination narrows to 50",
)
_last = 0.0


# --------------------------------------------------------------------------- #
# Ground-truth fetch
# --------------------------------------------------------------------------- #

def ground_path(image_id: str) -> Path:
    return GROUND / f"{hashlib.sha256(image_id.encode()).hexdigest()[:24]}.json"


def _fetch_ground_once(lat: float, lon: float, radius_m: float, cap: int = GROUND_CAP,
                       timeout: int = 90) -> dict | None:
    """One Overpass call: every tagged element within `radius_m` of (lat, lon), with its tags and
    a centre point. `{"count": int, "elements": [{"type", "lat", "lon", "tags"}, ...]}`, or `None`
    if every endpoint failed."""
    global _last
    prefer_ipv4()
    query = (f"[out:json][timeout:{timeout}];"
            f"nwr[~\"^.+$\"~\"^.+$\"](around:{radius_m},{lat},{lon})->.a;"
            f".a out count;.a out tags center {cap};")
    for endpoint in ENDPOINTS:
        for attempt in range(3):
            wait = 1.05 - (time.monotonic() - _last)
            if wait > 0:
                time.sleep(wait)
            request = urllib.request.Request(
                endpoint, data=urllib.parse.urlencode({"data": query}).encode(),
                headers={"User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(request, timeout=timeout + 20) as response:
                    raw = response.read()
                _last = time.monotonic()
                data = json.loads(raw)
                break
            except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
                _last = time.monotonic()
                time.sleep(5 * (attempt + 1))
        else:
            continue
        els = data.get("elements", [])
        if not els or els[0].get("type") != "count":
            continue    # an error page or an empty answer: try the next endpoint
        count = int(els[0]["tags"]["total"])
        out = []
        for el in els[1:]:
            tags = el.get("tags")
            if not tags:
                continue
            if "lat" in el:
                point = (el["lat"], el["lon"])
            elif "center" in el:
                point = (el["center"]["lat"], el["center"]["lon"])
            else:
                continue
            out.append({"type": el.get("type"), "lat": point[0], "lon": point[1], "tags": tags})
        return {"count": count, "elements": out}
    return None


def cmd_fetch_ground(args) -> None:
    truth_rows = [json.loads(line) for line in Path(args.truth).read_text().splitlines() if line.strip()]
    GROUND.mkdir(parents=True, exist_ok=True)
    n_fetched, n_failed = 0, 0
    for truth in truth_rows:
        path = ground_path(truth["id"])
        if path.exists():
            continue
        answer = _fetch_ground_once(truth["lat"], truth["lon"], truth["hit_radius_m"])
        if answer is None:
            n_failed += 1
            print(truth["id"], "FAILED, will retry on the next run", flush=True)
            continue
        truncated = answer["count"] > len(answer["elements"])
        path.write_text(json.dumps({"id": truth["id"], "truncated": truncated, **answer}, ensure_ascii=False))
        n_fetched += 1
        print(truth["id"], "fetched", len(answer["elements"]), "elements of", answer["count"],
             "truncated" if truncated else "", flush=True)
    print(f"{n_fetched} images fetched, {n_failed} failed (rerun to retry)")


def load_ground(image_id: str) -> dict | None:
    path = ground_path(image_id)
    return json.loads(path.read_text()) if path.exists() else None


def ground_bundles(image_id: str) -> dict[int, list[dict]]:
    """{bundle id: [{"lat", "lon", "tags"}, ...]} of every ground-truth element within the hit
    radius that matches at least one SPOT bundle (an element matching several bundles counts
    under each). Empty if the image has no ground-truth fetch yet."""
    ground = load_ground(image_id)
    if ground is None:
        return {}
    index = get_index()
    by_bundle: dict[int, list[dict]] = {}
    for element in ground["elements"]:
        for bundle in index.bundles_for(element["tags"]):
            by_bundle.setdefault(bundle, []).append(element)
    return by_bundle


# --------------------------------------------------------------------------- #
# The proper oracle: any number of the "really there" bundles, real distances
# --------------------------------------------------------------------------- #

def _ensure_cached(image_id: str, name: str, truth: dict, descriptors) -> dict | None:
    """The box-wide cached elements of `name` (an exact bundle descriptor), fetching it once if a
    bundle that is really there near the spot was never one of the run's own candidates."""
    row = load_cached(image_id, name)
    if row is not None:
        return row
    try:
        fetched = fetch_image(image_id, truth["lat"], truth["lon"], [name], descriptors, box_around, set())
    except RuntimeError:
        return None
    return fetched.get(name)


def oracle_narrows(image_id: str, right_bundles: list[int], truth: dict, descriptors,
                   max_results: int = MAX_RESULTS) -> bool:
    """Whether any AND-combination of the box-wide elements of `right_bundles` (any size from 2
    up, one of them the anchor), with a radius set from the *real* distance between their
    near-spot elements (plus a margin), narrows the combined count to `max_results` while keeping
    a result within the hit radius. A single bundle alone is not tried (that is the plain rule's
    own job, already known to have failed when this function is called)."""
    if len(right_bundles) < 2:
        return False
    names = [display_name(b) for b in right_bundles]
    rows = {n: _ensure_cached(image_id, n, truth, descriptors) for n in names}
    rows = {n: r for n, r in rows.items() if r is not None}
    near = ground_bundles(image_id)

    def real_radius(a: int, b: int) -> float:
        """The smallest real distance between a near-spot element of bundle `a` and one of `b`,
        plus a margin, or `None` if either bundle has no near-spot element (should not happen for
        a bundle this function is called with, but kept defensive)."""
        pts_a, pts_b = near.get(a, []), near.get(b, [])
        if not pts_a or not pts_b:
            return None
        best = min(distance_m(pa["lat"], pa["lon"], pb["lat"], pb["lon"]) for pa in pts_a for pb in pts_b)
        return max(best * NEAR_MARGIN_FACTOR, best + NEAR_MARGIN_M)

    for i, anchor_bundle in enumerate(right_bundles):
        anchor_row = rows.get(names[i])
        if anchor_row is None or anchor_row.get("n_results", 0) == 0:
            continue
        partners = [(j, names[j]) for j in range(len(right_bundles)) if j != i and names[j] in rows]
        # every subset of the partners, smallest first (a smaller AND is cheaper and just as valid
        # once it narrows), radius per partner from its own real distance to the anchor
        for size in range(1, len(partners) + 1):
            for subset in itertools.combinations(partners, size):
                radii, other_rows = [], []
                ok = True
                for j, name in subset:
                    radius = real_radius(right_bundles[i], right_bundles[j])
                    if radius is None:
                        ok = False
                        break
                    radii.append(radius)
                    other_rows.append(rows[name])
                if not ok:
                    continue
                combined = (offline_near(anchor_row, other_rows[0], radii[0]) if size == 1
                           else offline_near_multi(anchor_row, other_rows, radii))
                if 0 < combined["n_results"] <= max_results:
                    nearest = min((distance_m(truth["lat"], truth["lon"], p[0], p[1])
                                  for p in combined.get("points") or []), default=None)
                    if nearest is not None and nearest <= truth["hit_radius_m"]:
                        return True
    return False


# --------------------------------------------------------------------------- #
# The cause of one miss
# --------------------------------------------------------------------------- #

def _entity_bundles(name: str, descriptors) -> frozenset:
    return frozenset(b for b in descriptors.entity_bundles(name) if isinstance(b, int))


def classify_miss(truth: dict, scene: dict, candidates: list[str], picked_names: list[str],
                  descriptors, tag_search, image_id: str) -> dict:
    """One cause for a run that missed (`image_lab.score.is_hit`'s own `hit` already False),
    fixed order: not mapped / object not seen / tag mis-mapped / right objects but not picked /
    radius too small or too large / no combination narrows. `mismap` is `(word, right bundle ids)`
    when the cause is a mis-map, else `None`. Also returns, for the output row: (a) object
    detection -- `hand_right` (hand-list bundles confirmed really there), `missed_bundles` (right
    but never a candidate -- "nano missed it"); (d) selection -- `right_here` (right and a
    candidate) and whether `picked_names` chose one.

    "Right" throughout means a bundle that is BOTH on the hand list (truth["objects"], what a
    person really saw in the photo) AND confirmed by the ground-truth fetch to have a real OSM
    element within the hit radius -- not just any bundle the ground truth happens to find there
    (a place=city node for the city centre, say), which would call nano "right" for naming
    something nobody actually saw."""
    gt_near = set(ground_bundles(image_id))
    hand_bundles = {b for name in truth["objects"] for b in _entity_bundles(name, descriptors)}
    right_bundles = gt_near & hand_bundles
    detail = {"hand_right": sorted(right_bundles)}

    if not right_bundles:
        return {"cause": "not mapped", "mismap": None, "detail": detail}

    candidate_bundles = {b for name in candidates for b in _entity_bundles(name, descriptors)}
    right_here = right_bundles & candidate_bundles
    detail["right_here"] = sorted(right_here)
    detail["missed_bundles"] = sorted(right_bundles - candidate_bundles)
    if not right_here:
        raw_words = list(scene.get("key_objects") or []) + list(scene.get("objects") or [])
        for word in raw_words:
            matches = tag_search.search(word) if tag_search is not None else None
            for match in (matches or ())[:5]:
                found = _entity_bundles(match.name, descriptors) & right_bundles
                if found:
                    return {"cause": "tag mis-mapped", "mismap": (word, sorted(found)), "detail": detail}
        return {"cause": "object not seen", "mismap": None, "detail": detail}

    picked_bundles = {b for name in picked_names for b in _entity_bundles(name, descriptors)}
    if not (right_here & picked_bundles):
        return {"cause": "right objects but not picked", "mismap": None, "detail": detail}

    # The oracle tries every size of AND-combination over every bundle that is both really there
    # (on the hand list, confirmed by ground truth) and somewhere in the scene's mapped
    # candidates (not only the (at most 3) bundles the plain rule actually picked): this is the
    # upper bound of what a search that tries combinations of the run's own candidates, rather
    # than just the top 3, could reach.
    if oracle_narrows(image_id, sorted(right_here), truth, descriptors):
        return {"cause": "picked but the radius too small or too large", "mismap": None, "detail": detail}
    return {"cause": "picked and near, but no combination narrows to 50", "mismap": None, "detail": detail}


# --------------------------------------------------------------------------- #
# Driving the diagnosis over the saved scenes/candidates/scored rows
# --------------------------------------------------------------------------- #

RUN_FILES = {
    # label -> (scenes path pattern per run, candidates path pattern per run, scored path pattern per run)
    "dev_plain": (
        ("runs/nano_1024.jsonl", "runs/nano_1024_run2.jsonl", "runs/nano_1024_run3.jsonl"),
        ("m4_review/cand_dev_plain_1.json", "m4_review/cand_dev_plain_2.json", "m4_review/cand_dev_plain_3.json"),
        ("m4_review/scored_dev_plain_1.jsonl", "m4_review/scored_dev_plain_2.jsonl", "m4_review/scored_dev_plain_3.jsonl"),
    ),
    "held_ext": (
        ("m4_review/held_ext_1.jsonl", "m4_review/held_ext_2.jsonl", "m4_review/held_ext_3.jsonl"),
        ("m4_review/cand_held_ext_1.json", "m4_review/cand_held_ext_2.json", "m4_review/cand_held_ext_3.json"),
        ("m4_review/scored_held_ext_1.jsonl", "m4_review/scored_held_ext_2.jsonl", "m4_review/scored_held_ext_3.jsonl"),
    ),
}


def _rows(path: Path) -> dict[str, dict]:
    return {json.loads(line)["id"]: json.loads(line) for line in path.read_text().splitlines() if line.strip()}


def pair_distances(truth_rows: dict[str, dict]) -> dict[str, list[float]]:
    """For a "radius from the real data": over every image with a ground-truth fetch,
    the real distance (metres) between the nearest pair of elements of every two bundles that are
    both really near that image's true spot, keyed `"<lower bundle>-<higher bundle>"`. One image
    can contribute one distance per pair it has both bundles in; a pair seen on only one or two
    images has too little spread to read a distribution from (only where there are enough)."""
    out: dict[str, list[float]] = {}
    for image_id in truth_rows:
        by_bundle = ground_bundles(image_id)
        bundles = sorted(by_bundle)
        for a, b in itertools.combinations(bundles, 2):
            best = min(distance_m(pa["lat"], pa["lon"], pb["lat"], pb["lon"])
                      for pa in by_bundle[a] for pb in by_bundle[b])
            out.setdefault(f"{a}-{b}", []).append(round(best, 1))
    return out


def cmd_run(args) -> None:
    from spot_api.chat.descriptors import get_descriptors
    from spot_api.chat.tag_search import get_tag_search

    descriptors, tag_search = get_descriptors(), get_tag_search()
    truth_rows = {t["id"]: t for t in
                 (json.loads(l) for l in Path(args.truth).read_text().splitlines() if l.strip())}

    work = Path(args.truth).resolve().parents[2]      # data/work
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    all_rows, causes, mismaps = [], Counter(), Counter()
    for label, (scene_paths, cand_paths, scored_paths) in RUN_FILES.items():
        for run_i, (sp, cp, scp) in enumerate(zip(scene_paths, cand_paths, scored_paths), start=1):
            scene_path, cand_path, scored_path = work / sp, work / cp, work / scp
            if not (scene_path.exists() and cand_path.exists() and scored_path.exists()):
                print(f"{label} run {run_i}: missing input file(s), skipped")
                continue
            scenes = _rows(scene_path)
            candidates_by_id = json.loads(cand_path.read_text())
            scored_by_id = _rows(scored_path)
            for image_id, scored in scored_by_id.items():
                truth = truth_rows.get(image_id)
                if truth is None:
                    continue
                row = {"label": label, "run": run_i, "id": image_id, "category": truth["category"],
                      "old_held_out": label == "held_ext", "hit": bool(scored.get("hit"))}
                if scored.get("hit"):
                    row["cause"] = None
                elif load_ground(image_id) is None:
                    row["cause"] = "ground truth not fetched"
                else:
                    result = classify_miss(truth, scenes.get(image_id, {}), candidates_by_id.get(image_id, []),
                                          scored.get("names") or [], descriptors, tag_search, image_id)
                    row["cause"] = result["cause"]
                    row.update(result["detail"])
                    if result["mismap"]:
                        word, right = result["mismap"]
                        row["mismap_word"], row["mismap_bundles"] = word, right
                        mismaps[(word, tuple(right))] += 1
                    causes[result["cause"]] += 1
                all_rows.append(row)

    (out_dir / "rows.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in all_rows))

    distances = pair_distances(truth_rows)
    distances_named = {
        f"{display_name(int(a))} / {display_name(int(b))}": sorted(ds)
        for key, ds in distances.items() for a, b in (key.split("-", 1),) if len(ds) >= 3
    }
    (out_dir / "pair_distances.json").write_text(json.dumps(distances_named, indent=1, ensure_ascii=False))

    n = len(all_rows) or 1
    n_hit = sum(r["hit"] for r in all_rows)
    summary = {"n_image_runs": len(all_rows), "hit": n_hit, "hit_share": round(n_hit / n, 3),
              "causes": {c: {"n": causes.get(c, 0), "share": round(causes.get(c, 0) / n, 3)} for c in CAUSE_ORDER},
              "other_causes": {c: v for c, v in causes.items() if c not in CAUSE_ORDER}}
    by_category: dict[str, Counter] = {}
    for row in all_rows:
        by_category.setdefault(row["category"], Counter())[row["cause"] or "hit"] += 1
    summary["by_category"] = {
        cat: {"n": sum(counts.values()),
             **{label: {"n": c, "share": round(c / sum(counts.values()), 3)} for label, c in counts.items()}}
        for cat, counts in sorted(by_category.items())
    }
    summary["top_mismapped_words"] = [
        {"word": w, "right_bundles": [display_name(b) for b in right], "n": n}
        for (w, right), n in mismaps.most_common(5)
    ]
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("fetch-ground")
    p.add_argument("--truth", required=True)
    p = sub.add_parser("run")
    p.add_argument("--truth", required=True)
    p.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    {"fetch-ground": cmd_fetch_ground, "run": cmd_run}[args.cmd](args)


if __name__ == "__main__":
    main()
