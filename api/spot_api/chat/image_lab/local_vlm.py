"""A short check of one small open vision-language model that runs on a CPU with 4 threads,
standing in for a small vCPU server. GPT-5-nano is the model in use; this only asks whether a free,
CPU-only model is good enough to be worth the trade. No GPU model and no second pipeline design; the
held-out comparison is not run here.

Model: `HuggingFaceTB/SmolVLM-256M-Instruct` (the 256 M variant,
chosen over the 500 M one to stay well inside a small vCPU box's RAM), downloaded once into
`data/work/images/models/smolvlm-256m-instruct/` (its own folder, untrusted: this module only
reads it through `transformers`, as code, never executed). Loaded with `transformers`'
`AutoModelForVision2Seq`, float32 (no GPU dtype trick on CPU), `_attn_implementation="eager"`
(`flash_attention_2` needs a GPU); `torch.set_num_threads(4)` and `taskset -c 0-3` both pin the
run to 4 threads, standing in for a small vCPU server.

Prompt, simplified from `image_lab.run.SYSTEM_PROMPT` for a 256 M model (the full
prompt, tried first, produced near-empty or badly-formatted answers on this model — it cannot
hold a JSON schema or a long instruction): one plain-language request for a comma- or line-
separated list of plain singular OpenStreetMap-style nouns, no JSON schema (this model has no
structured-output mode), parsed back into a list by `parse_objects` (strips numbering, bullets
and trailing punctuation). No distance bands, no visible text, no key_objects split (the model
cannot reliably produce that much structure at this size): every parsed word is treated as an
"object", and the few most specific-looking ones (not in `variants.GENERIC_NOUNS`) double as
`key_objects` so the scene dict still fits `image_lab.run.scene_to_query` / `combo_scene_to_query`
unchanged.

Scored exactly as the hub runs: `image_lab.score.object_match` for F1 against the hand list, and
`image_lab.combos.best_rule` (the kept rule) over `image_lab.entity_cache`'s cached candidates
(the dev-image cache already fetched, topped up only for any new candidate
this model's own object words map to, one Overpass call per image at most) for the hit test, dev
images only. No live query is sent per image: scoring offline from the cache is what makes it practical to
try several rules at all (a live query per variant was too slow).

Command line:
    python -m spot_api.chat.image_lab.local_vlm run --truth data/work/images/test/truth.jsonl --n 10 \
        --model-dir data/work/images/models/smolvlm-256m-instruct \
        --out out/smolvlm256m.jsonl
"""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

from .commons import WORK
from .variants import GENERIC_NOUNS, norm_word

SYSTEM_TEXT = (
    "List the physical objects visible in this street-level photo as a comma-separated list of "
    "plain singular nouns, OpenStreetMap-style (like cafe, bench, street lamp, tree, church, "
    "shop, bridge, fountain). Name at least 5 objects. Never describe a person."
)

MAX_NEW_TOKENS = 100
RESIZE_LONG_SIDE = 384  # smaller than the hub runs' 1024/512: a 256 M model gains nothing from
                        # more pixels (tried 512, same output quality, slower) and this keeps the
                        # seconds-per-image figure representative of a small CPU box.


def load_model(model_dir: str, threads: int = 4):
    """The processor and model, pinned to `threads` CPU threads. Returns (processor, model)."""
    import torch
    from transformers import AutoModelForVision2Seq, AutoProcessor

    torch.set_num_threads(threads)
    processor = AutoProcessor.from_pretrained(model_dir)
    model = AutoModelForVision2Seq.from_pretrained(model_dir, dtype="float32", _attn_implementation="eager")
    model.eval()
    return processor, model


def parse_objects(text: str) -> list[str]:
    """The model's free-text answer -> a list of plain object words: splits on commas and line
    breaks, strips numbering ("1.", "-", "*"), articles and trailing punctuation, drops empties
    and anything over 3 words (this model sometimes answers in a short sentence instead of a
    list)."""
    # Only the assistant's own turn, if the chat template's own prefix survived decoding.
    if "Assistant:" in text:
        text = text.rsplit("Assistant:", 1)[1]
    pieces = re.split(r"[,\n]", text)
    out = []
    for piece in pieces:
        word = piece.strip()
        word = re.sub(r"^[\s\-*\d.()]+", "", word)   # leading "1.", "-", "*"
        word = re.sub(r"[.!?]+$", "", word).strip()
        word = re.sub(r"^(a|an|the)\s+", "", word, flags=re.IGNORECASE)
        word = word.lower()
        if not word or len(word.split()) > 3:
            continue
        out.append(word)
    # de-duplicate, keep order
    seen, deduped = set(), []
    for word in out:
        if word not in seen:
            seen.add(word)
            deduped.append(word)
    return deduped


def pick_key_objects(objects: list[str], max_n: int = 3) -> list[str]:
    """The few most specific-looking parsed words (not in `variants.GENERIC_NOUNS`), doubling as
    `key_objects` for a model with no key_objects field of its own; falls back to the first parsed
    word so the scene dict is never key-object-empty when at least one object was named."""
    specific = [o for o in objects if norm_word(o) not in GENERIC_NOUNS]
    return specific[:max_n] or objects[:1]


def call_scene(processor, model, image_bytes: bytes, long_side: int = RESIZE_LONG_SIDE) -> tuple[dict, float]:
    """One local call: downscale, one `generate`, parse to a scene dict shaped like
    `image_lab.run`'s (`objects`, `key_objects`, `visible_text` always empty, `scene` the raw
    text). Returns (scene, seconds) -- seconds covers `generate` only, not model load."""
    import io

    import torch
    from PIL import Image

    with Image.open(io.BytesIO(image_bytes)) as image:
        image = image.convert("RGB")
        image.thumbnail((long_side, long_side))
        messages = [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": SYSTEM_TEXT}]}]
        text = processor.apply_chat_template(messages, add_generation_prompt=True)
        inputs = processor(text=text, images=[image], return_tensors="pt", do_image_splitting=False)
        t0 = time.monotonic()
        with torch.no_grad():
            generated = model.generate(**inputs, max_new_tokens=MAX_NEW_TOKENS, do_sample=False)
        seconds = time.monotonic() - t0
    raw = processor.batch_decode(generated, skip_special_tokens=True)[0]
    objects = parse_objects(raw)
    key_objects = pick_key_objects(objects)
    return {"objects": objects, "key_objects": key_objects, "visible_text": [], "scene": raw}, seconds


def load_done(out_path: Path) -> dict:
    if not out_path.exists():
        return {}
    done = {}
    for line in out_path.read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            done[row["id"]] = row
    return done


def run(truth_rows: list[dict], processor, model, out_path: Path, descriptors, tag_search,
       test_dir: Path = WORK / "test", run_query: bool = True) -> dict:
    """Runs the model over `truth_rows`, writing one JSONL row per image as it completes
    (resumable: an id already in `out_path` is skipped). The hit test, if `run_query`, scores
    **offline** from the cached candidate entities exactly as the dev-set scoring
    does (`entity_cache` + `combos.best_rule`), topping up the cache for any candidate this
    model's own object words map to that has not already been fetched -- not a second,
    redundant live Overpass call (`image_lab.run.hit_test`'s own live query), which would double
    the network cost of the cache fetch for no reason, since the same cache already
    answers it in milliseconds."""
    from . import entity_cache
    from .combos import best_rule
    from .score import box_around
    from .variants import map_to_candidates

    done = load_done(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(out_path, "a", encoding="utf-8") as handle:
        for truth in truth_rows:
            if truth["id"] in done:
                continue
            image_bytes = (test_dir / truth["file"]).read_bytes()
            scene, seconds = call_scene(processor, model, image_bytes)
            row = {"id": truth["id"], "model": "SmolVLM-256M-Instruct", "objects": scene["objects"],
                  "key_objects": scene["key_objects"], "visible_text": [], "raw": scene["scene"],
                  "cost_usd": 0.0, "seconds": round(seconds, 3)}
            if run_query:
                candidates = map_to_candidates(scene, descriptors, tag_search, cap=12)
                if candidates:
                    image_dir = entity_cache.CACHE / truth["id"]
                    cached = {p.stem for p in image_dir.glob("*.json")} if image_dir.exists() else set()
                    try:
                        entity_cache.fetch_image(truth["id"], truth["lat"], truth["lon"], candidates,
                                                 descriptors, box_around, cached)
                    except RuntimeError as exc:
                        # A flaky Overpass endpoint must not lose the model call already paid
                        # for in seconds: write the row with hit=None ("not scored"), the convention
                        # used for a failed live call (`image_lab.run.hit_test`), and
                        # retry the fetch on the next run (resumable, like `entity_cache.cmd_fetch`).
                        print(truth["id"], "FAILED Overpass fetch, scored as unknown:", exc, flush=True)
                        row["query"] = None
                        row.update({"hit": None, "loose_hit": None, "n_results": None, "nearest_m": None})
                    else:
                        result = best_rule(truth["id"], scene, candidates, truth)
                        row["query"] = {"entities": result["names"], "combo": result["combo"]}
                        row.update(result["score"])
                else:
                    row["query"] = None
                    row.update({"hit": False, "loose_hit": False, "n_results": 0, "nearest_m": None})
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()
            n += 1
            print(truth["id"], "seconds", round(seconds, 2), "objects", scene["objects"],
                 "hit" if row.get("hit") else "miss", flush=True)
    return {"n": n}


def cmd_run(args) -> None:
    from spot_api.chat.descriptors import get_descriptors
    from spot_api.chat.tag_search import get_tag_search

    processor, model = load_model(args.model_dir, threads=args.threads)
    descriptors = get_descriptors()
    tag_search = get_tag_search()
    rows = [json.loads(line) for line in Path(args.truth).read_text().splitlines() if line.strip()]
    rows = [r for r in rows if r["split"] == "dev"]
    if args.n:
        rows = rows[: args.n]
    result = run(rows, processor, model, Path(args.out), descriptors, tag_search, run_query=not args.no_query)
    print(json.dumps(result, indent=2))


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--truth", required=True)
    p.add_argument("--model-dir", required=True)
    p.add_argument("--n", type=int, default=10, help="at most this many dev images")
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--out", required=True)
    p.add_argument("--no-query", action="store_true", help="skip the hit test (objects only)")
    args = parser.parse_args(argv)
    {"run": cmd_run}[args.cmd](args)


if __name__ == "__main__":
    main()
