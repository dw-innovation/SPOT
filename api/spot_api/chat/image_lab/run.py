"""The hub prototype: one structured-output call per image turns a photo
into a SPOT query, checked against the true location.

Steps per image:
1. Downscale to `--size` on the long side (no EXIF; the test images already have none).
2. One structured-output call to a vision-capable hub model: a scene description, the objects it
   sees (SPOT-style common nouns), the 1-3 most location-identifying key objects, visible text.
3. The scene's objects are mapped to SPOT entities: an exact descriptor is kept; anything else
   goes through the chat's own tag search (`spot_api.chat.tag_search`) and is renamed to its first
   candidate when there is one, else left out. At most `spot_api.chat.schema.MAX_ENTITIES` entities,
   the key objects first.
4. The mapped names (the query's whole point) become one query, `{area: bbox, entities: [...]}`,
   checked with `spot_api.chat.query.build_query`; invalid is recorded as `query: null`.
5. Optionally (`--run-query`) the query's entities' Overpass filters are OR-combined per entity and
   run in a 4 km box around the true spot (`image_lab.score.box_around`), giving `hit` and
   `loose_hit` exactly as `image_lab.score.is_hit` scores them.

Each image is one hub call; cost is read from `usage` at the list price of `--model`. Results are
appended to `--out` as they come (resumable: an id already in the file is skipped), so a budget
stop loses nothing already written.

Command line:
    python -m spot_api.chat.image_lab.run --truth truth.jsonl --split dev \
        --model GPT-5-nano --size 1024 --out scenes.jsonl \
        --run-query --budget 4.00
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import time
from pathlib import Path

from .commons import WORK, prefer_ipv4
from .osm_check import bundle_tags, overpass_filters, run_overpass
from .score import box_around

# List prices per 1M tokens (in, out), confirmed on the hub with a real structured-output call of
# this prompt and schema.
PRICES = {
    "GPT-5-nano": (0.05, 0.40),
    "GPT-5-mini": (0.25, 2.00),
    "GPT-5.4-mini": (0.75, 4.50),
}

SYSTEM_PROMPT = (
    "Describe the scene in a street-level photo in terms of OpenStreetMap-style object names "
    "(singular, common nouns like cafe, bench, street lamp, tree, shop, church). List every "
    "clearly visible physical object as 'objects' (plain catalog words, no adjectives, no "
    "materials or colours), pick the 1 to 3 most location-identifying ones as 'key_objects' "
    "(a named building, a shop type, a landmark, never a generic street fixture), list any "
    "clearly readable visible text as 'visible_text', and write one sentence describing the "
    "scene. Never name, count or describe a person."
)

SCENE_SCHEMA = {
    "type": "object",
    "properties": {
        "objects": {"type": "array", "items": {"type": "string"}},
        "key_objects": {"type": "array", "items": {"type": "string"}},
        "visible_text": {"type": "array", "items": {"type": "string"}},
        "scene": {"type": "string"},
    },
    "required": ["objects", "key_objects", "visible_text", "scene"],
    "additionalProperties": False,
}

# Longer distances: the same scene, plus a distance band and a rough direction per object, read
# once more on the dev images (one extra nano call, `image_lab.distances`). Direction is the
# object's place in the frame (left/centre/right of the camera, which the model can judge without
# any metric estimate) and, where useful, what it is in front of or behind. Kept as its own schema
# (not merged into `SCENE_SCHEMA`) so saved plain scenes stay reproducible from
# the plain schema.
DISTANCE_BANDS = ("close", "middle", "far", "very_far")
DIRECTIONS = ("left", "centre", "right")

EXT_SYSTEM_PROMPT = SYSTEM_PROMPT + (
    " For every object you listed in 'objects', also estimate how far it is from the camera as "
    "one of: 'close' (under 50 m), 'middle' (50-500 m), 'far' (500 m to 3 km), 'very_far' (more "
    "than 3 km); and its rough position as 'left', 'centre' or 'right' of the frame. If it is "
    "clearly in front of or behind another object you named, say so in 'relative_to' (e.g. "
    "'behind the church'), else leave 'relative_to' empty. List one entry per object as "
    "'object_distances'. Never give a distance in metres: only the band."
)

_DISTANCE_ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "object": {"type": "string"},
        "distance_band": {"type": "string", "enum": list(DISTANCE_BANDS)},
        "direction": {"type": "string", "enum": list(DIRECTIONS)},
        "relative_to": {"type": "string"},
    },
    "required": ["object", "distance_band", "direction", "relative_to"],
    "additionalProperties": False,
}

EXT_SCENE_SCHEMA = {
    "type": "object",
    "properties": {
        **SCENE_SCHEMA["properties"],
        "object_distances": {"type": "array", "items": _DISTANCE_ITEM_SCHEMA},
    },
    "required": [*SCENE_SCHEMA["required"], "object_distances"],
    "additionalProperties": False,
}

MAX_ENTITIES_DEFAULT = 5


def downscale(path: Path, long_side: int) -> bytes:
    """JPEG bytes resized to `long_side` (no metadata; the source already carries none)."""
    from PIL import Image

    with Image.open(path) as image:
        image = image.convert("RGB")
        image.thumbnail((long_side, long_side))
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=90)
        return buffer.getvalue()


def call_scene(client, model: str, image_bytes: bytes, detail: str = "low",
               reasoning_effort: str = "minimal", max_tokens: int = 500,
               system_prompt: str = SYSTEM_PROMPT, schema: dict = SCENE_SCHEMA) -> tuple[dict | None, dict]:
    """One structured-output call. Returns (scene dict or None, usage/cost/seconds info).
    `system_prompt` / `schema` default to the plain scene; the distance-band
    call passes `EXT_SYSTEM_PROMPT` / `EXT_SCENE_SCHEMA` instead (a bigger `max_tokens` since the
    answer now lists a distance and direction per object)."""
    b64 = base64.b64encode(image_bytes).decode()
    t0 = time.monotonic()
    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": [
                {"type": "text", "text": "Describe this photo."},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": detail}},
            ]},
        ],
        response_format={"type": "json_schema", "json_schema": {"name": "scene", "schema": schema,
                                                                  "strict": True}},
        reasoning_effort=reasoning_effort,
        max_completion_tokens=max_tokens,
        extra_body={"cache": {"no-cache": True}},
    )
    seconds = time.monotonic() - t0
    usage = response.usage
    prompt_t, completion_t = usage.prompt_tokens, usage.completion_tokens
    price_in, price_out = PRICES.get(model, (0.0, 0.0))
    cost = prompt_t / 1e6 * price_in + completion_t / 1e6 * price_out
    info = {"prompt_tokens": prompt_t, "completion_tokens": completion_t, "cost_usd": cost, "seconds": seconds}
    content = response.choices[0].message.content
    try:
        scene = json.loads(content) if content else None
    except json.JSONDecodeError:
        scene = None
    return scene, info


def map_to_entities(names: list[str], descriptors, tag_search, max_entities: int = MAX_ENTITIES_DEFAULT) -> list[str]:
    """Scene object names -> SPOT entity names: an exact descriptor is kept as is; anything else
    goes through the tag search and is renamed to its first candidate, else dropped. Order is
    kept, duplicates (by bundle) removed, capped at `max_entities`."""
    out, seen = [], set()
    for name in names:
        name = str(name or "").strip()
        if not name:
            continue
        mapped = None
        if descriptors is not None and descriptors.knows_entity(name):
            mapped = name
        elif tag_search is not None:
            matches = tag_search.search(name)
            if matches:
                mapped = matches[0].name
        if mapped is None:
            continue
        key = descriptors.entity_bundles(mapped) if descriptors is not None else frozenset({mapped})
        if key in seen:
            continue
        seen.add(key)
        out.append(mapped)
        if len(out) >= max_entities:
            break
    return out


def scene_to_query(scene: dict, descriptors, tag_search, max_entities: int = MAX_ENTITIES_DEFAULT) -> dict | None:
    """The scene's objects, key objects first, as a `{area, entities, relations}` dict, validated
    with the chat's own `build_query`. None if nothing maps or the query is invalid.

    This is the plain mapping (kept as-is so earlier runs stay reproducible from their saved
    scenes). A better lever — drop the generic structural nouns, then rank the rest by rarity
    before capping — lifted the dev hit rate from 0.067 to 0.422 on the same scenes
    (`image_lab.variants`'s offline comparison); it needs the cached Overpass counts
    `image_lab.entity_cache` fetches, so a **live** run (a held-out comparison, or the chat) should call `tuned_scene_to_query` instead, once the box's entities
    are cached."""
    from spot_api.chat.query import QueryError, build_query

    key_objects = list(scene.get("key_objects") or [])
    rest = [o for o in (scene.get("objects") or []) if o not in key_objects]
    names = map_to_entities(key_objects + rest, descriptors, tag_search, max_entities)
    if not names:
        return None
    try:
        return build_query({"type": "bbox"}, [{"name": n} for n in names], [])
    except (QueryError, TypeError, ValueError, KeyError):
        return None


def tuned_scene_to_query(image_id: str, scene: dict, truth: dict, descriptors, tag_search,
                         max_candidates: int = 12, max_entities: int = 3) -> dict | None:
    """The rarity-ranked selection, as a live query builder: map up to `max_candidates` of the
    scene's objects (key objects first) to SPOT entities, drop the generic structural
    nouns (keeping a key object even if it is one, `variants.variant_a`), fetch each remaining
    candidate's elements once (`entity_cache.fetch_image`, cached after the first call), rank by
    rarity in the box (`variants.rank_by_rarity`) and keep the `max_entities` rarest. One network
    round-trip (a single batched Overpass call for whatever is not already cached), not one call
    per candidate. None if nothing maps or the query is invalid."""
    from spot_api.chat.query import QueryError, build_query

    from . import entity_cache
    from .score import box_around as box_around_fn
    from .variants import map_to_candidates, rank_by_rarity, variant_a

    candidates = map_to_candidates(scene, descriptors, tag_search, cap=max_candidates)
    if not candidates:
        return None
    image_dir = entity_cache.CACHE / image_id
    done = {p.stem for p in image_dir.glob("*.json")} if image_dir.exists() else set()
    entity_cache.fetch_image(image_id, truth["lat"], truth["lon"], candidates, descriptors, box_around_fn, done)
    kept = variant_a(scene, candidates, max_entities=len(candidates))
    names = rank_by_rarity(image_id, kept)[:max_entities]
    if not names:
        return None
    try:
        return build_query({"type": "bbox"}, [{"name": n} for n in names], [])
    except (QueryError, TypeError, ValueError, KeyError):
        return None


def combo_scene_to_query(image_id: str, scene: dict, truth: dict, descriptors, tag_search,
                         max_candidates: int = 12, box: tuple[float, float, float, float] | None = None,
                         fetch_kwargs: dict | None = None) -> dict | None:
    """The pair/triple combination rule, as a live query builder in the chat's own `{area, entities,
    relations}` format: fetch the scene's candidates once (as `tuned_scene_to_query` does), then
    `image_lab.combos.best_rule`'s pair/triple search with "near", written as a `distance`
    relation between the anchor and its partner(s) (the combination's own radius, not a fixed
    one) rather than as a flat entity list. Falls back to the same rarity-ranked list as
    `tuned_scene_to_query` when no combination clears the box. `scene['object_distances']`
    (the extended schema) is used for band-aware radii and landmark anchors when
    present; a plain scene (no distances) still works, just without that lever.

    The chat's image path (`spot_api.chat.image_turn`) passes `box` (south, west, north, east): the user's
    own search area, so nothing is fetched around a true spot; `truth` is then only the box's centre,
    which `best_rule` uses for its score alone, never for a choice. `fetch_kwargs` go to
    `entity_cache.fetch_image` (one endpoint, one attempt, a short time limit)."""
    from spot_api.chat.query import QueryError, build_query

    from . import entity_cache
    from .combos import best_rule
    from .score import box_around as box_around_fn
    from .variants import map_to_candidates

    candidates = map_to_candidates(scene, descriptors, tag_search, cap=max_candidates)
    if not candidates:
        return None
    image_dir = entity_cache.CACHE / image_id
    done = {p.stem for p in image_dir.glob("*.json")} if image_dir.exists() else set()
    box_fn = (lambda _lat, _lon: box) if box is not None else box_around_fn
    entity_cache.fetch_image(image_id, truth["lat"], truth["lon"], candidates, descriptors, box_fn, done,
                             **(fetch_kwargs or {}))
    result = best_rule(image_id, scene, candidates, truth, scene.get("object_distances"))
    names, combo = result["names"], result["combo"]
    if not names:
        return None
    entities = [{"name": n} for n in names]
    relations = []
    if combo is not None:
        anchor_idx = names.index(combo["anchor"]) if combo.get("anchor") in names else 0
        for partner in combo.get("partners") or []:
            if partner in names:
                relations.append({"source": anchor_idx, "target": names.index(partner),
                                  "type": "distance", "value": f"{combo['radius_m']} m"})
    try:
        return build_query({"type": "bbox"}, entities, relations)
    except (QueryError, TypeError, ValueError, KeyError):
        return None


def search_scene_to_query(image_id: str, scene: dict, truth: dict, descriptors, tag_search,
                          max_candidates: int = 12) -> dict | None:
    """The text-first method (`image_lab.search.text_first`), as a live query builder in
    the chat's own `{area, entities, relations}` format -- the module that replaces
    `combo_scene_to_query` as the recommended live builder (an earlier comparison: text_first
    dev+held-out hit 0.456 mean / 0.400 min over 3 runs against the baseline's 0.439 / 0.383, a
    text-anchored rescue on top of the combination rule, not a replacement for it).

    Fetches the scene's candidates once (as `tuned_scene_to_query` / `combo_scene_to_query` do),
    then runs `search.text_first`, which keeps `combos.best_rule`'s own result unchanged whenever
    it already clears the box's result cap, and only then tries a visible-text name anchor
    (case/accent/script-folded, so a non-Latin sign can match a Latin OSM name) -- never looking
    at `truth` except to score the final query. `None` if nothing maps or the query is invalid."""
    from spot_api.chat.query import QueryError, build_query

    from . import entity_cache, search
    from .score import box_around as box_around_fn
    from .variants import map_to_candidates

    candidates = map_to_candidates(scene, descriptors, tag_search, cap=max_candidates)
    if not candidates:
        return None
    image_dir = entity_cache.CACHE / image_id
    done = {p.stem for p in image_dir.glob("*.json")} if image_dir.exists() else set()
    entity_cache.fetch_image(image_id, truth["lat"], truth["lon"], candidates, descriptors, box_around_fn, done)
    result = search.text_first(image_id, scene, candidates, truth)
    names = result.get("names")
    if not names:
        return None
    try:
        return build_query({"type": "bbox"}, [{"name": n} for n in names], [])
    except (QueryError, TypeError, ValueError, KeyError):
        return None


def hit_test(query: dict, truth: dict, descriptors) -> dict:
    """Run the query's entities (OR of their bundles' Overpass filters) in a 4 km box around the
    true spot; hit / loose_hit exactly as `image_lab.score.is_hit` scores them."""
    south, west, north, east = box_around(truth["lat"], truth["lon"])
    blocks = []
    for entity in query["entities"]:
        tags = bundle_tags(descriptors, entity["name"])
        filters = overpass_filters(tags) if tags else []
        if not filters:
            continue
        union = "".join(f'nwr{f}({south},{west},{north},{east});' for f in filters)
        blocks.append(f"({union});out center;")
    if not blocks:
        return {"hit": False, "loose_hit": False, "n_results": 0, "nearest_m": None}
    overpass_query = "[out:json][timeout:60];" + "".join(blocks)
    try:
        answer = run_overpass(overpass_query)
    except RuntimeError:
        return {"hit": None, "loose_hit": None, "n_results": None, "nearest_m": None}
    points = [(el["lat"], el["lon"]) if "lat" in el else (el["center"]["lat"], el["center"]["lon"])
              for el in answer.get("elements", []) if "lat" in el or "center" in el]
    from .score import is_hit

    return is_hit(points, truth)


def load_done(out_path: Path) -> dict:
    if not out_path.exists():
        return {}
    done = {}
    for line in out_path.read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            done[row["id"]] = row
    return done


def run(truth_rows: list[dict], client, model: str, size: int, detail: str, out_path: Path,
       descriptors, tag_search, run_query: bool, budget: float | None, spent_so_far: float = 0.0,
       test_dir: Path = WORK / "test") -> dict:
    """Runs the model over `truth_rows` (skipping ids already in `out_path`), writing one JSONL
    row per image as it completes. Stops before a call would push `spent_so_far` + this run's
    spend past `budget`. Returns {"spent": float, "stopped": bool, "n": int}."""
    done = load_done(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    spent = 0.0
    stopped = False
    n = 0
    with open(out_path, "a", encoding="utf-8") as handle:
        for truth in truth_rows:
            if truth["id"] in done:
                continue
            # Budget check before the call: the running sum of this and earlier runs
            # must not pass the budget.
            if budget is not None and spent_so_far + spent >= budget:
                stopped = True
                break
            image_path = test_dir / truth["file"]
            image_bytes = downscale(image_path, size)
            scene, info = call_scene(client, model, image_bytes, detail=detail)
            spent += info["cost_usd"]
            objects = list((scene or {}).get("objects") or [])
            query = scene_to_query(scene, descriptors, tag_search) if scene else None
            row = {"id": truth["id"], "model": model, "size": size, "detail": detail,
                  "objects": objects, "key_objects": list((scene or {}).get("key_objects") or []),
                  "visible_text": list((scene or {}).get("visible_text") or []),
                  "query": query, "cost_usd": info["cost_usd"], "seconds": info["seconds"],
                  "prompt_tokens": info["prompt_tokens"], "completion_tokens": info["completion_tokens"]}
            if run_query and query is not None:
                result = hit_test(query, truth, descriptors)
                row.update(result)
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()
            n += 1
            print(truth["id"], model, size, "cost", round(info["cost_usd"], 6), "objects", len(objects),
                  "valid" if query else "invalid", flush=True)
    return {"spent": round(spent, 6), "stopped": stopped, "n": n}


def main(argv=None) -> None:
    import os

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--truth", required=True)
    parser.add_argument("--split", default="dev", choices=["dev", "held_out", "all"])
    parser.add_argument("--model", required=True)
    parser.add_argument("--size", type=int, default=1024)
    parser.add_argument("--detail", default="low", choices=["low", "high"])
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-query", action="store_true")
    parser.add_argument("--budget", type=float, default=None, help="USD; stop before passing it")
    parser.add_argument("--spent-so-far", type=float, default=0.0, help="USD already spent in earlier runs")
    parser.add_argument("--limit", type=int, default=None, help="only the first N images of the split")
    args = parser.parse_args(argv)

    from openai import OpenAI

    from spot_api.chat.descriptors import get_descriptors
    from spot_api.chat.tag_search import get_tag_search

    prefer_ipv4()
    client = OpenAI(api_key=os.environ["LLM_API_KEY"], base_url=os.environ["LLM_BASE_URL"])
    rows = [json.loads(line) for line in Path(args.truth).read_text().splitlines() if line.strip()]
    rows = [r for r in rows if args.split in ("all",) or r["split"] == args.split]
    if args.limit:
        rows = rows[: args.limit]
    descriptors = get_descriptors()
    tag_search = get_tag_search()
    result = run(rows, client, args.model, args.size, args.detail, Path(args.out), descriptors, tag_search,
                args.run_query, args.budget, args.spent_so_far)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
