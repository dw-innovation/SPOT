"""Turn scene dicts already made elsewhere (a vision model run outside the
hub, so with no hub cost) into result rows `image_lab.score` can read, the same way
`image_lab.run` does for a hub model's own call.

Comparison models run outside the hub read the dev
images with the same system prompt and JSON schema as the hub models (see `image_lab.run.
SYSTEM_PROMPT` / `SCENE_SCHEMA`) and write one `{id: {objects, key_objects, visible_text, scene}}`
JSON file. This module maps each scene to a SPOT query (`image_lab.run.scene_to_query`) and, with
`--run-query`, the hit test (`image_lab.run.hit_test`), and writes the result rows with
`cost_usd: 0.0` (no hub spend; the cost per image is reported separately from list prices, since
the model ran outside the hub).

Command line:
    python -m spot_api.chat.image_lab.score_scenes --scenes scenes.json \
        --truth truth.jsonl --out scored.jsonl \
        --run-query
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def score_scenes(scenes: dict, truth_rows: list[dict], descriptors, tag_search, run_query: bool) -> list[dict]:
    from .run import hit_test, scene_to_query

    truth_by_id = {t["id"]: t for t in truth_rows}
    rows = []
    for img_id, scene in scenes.items():
        truth = truth_by_id.get(img_id)
        if truth is None:
            continue
        query = scene_to_query(scene, descriptors, tag_search)
        row = {"id": img_id, "objects": list(scene.get("objects") or []),
              "key_objects": list(scene.get("key_objects") or []), "query": query,
              "cost_usd": 0.0, "seconds": 0.0}
        if run_query and query is not None:
            row.update(hit_test(query, truth, descriptors))
        rows.append(row)
    return rows


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenes", required=True)
    parser.add_argument("--truth", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-query", action="store_true")
    args = parser.parse_args(argv)

    from spot_api.chat.descriptors import get_descriptors
    from spot_api.chat.tag_search import get_tag_search

    scenes = json.loads(Path(args.scenes).read_text())
    truth_rows = [json.loads(line) for line in Path(args.truth).read_text().splitlines() if line.strip()]
    rows = score_scenes(scenes, truth_rows, get_descriptors(), get_tag_search(), args.run_query)
    with open(args.out, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{len(rows)} rows -> {args.out}")


if __name__ == "__main__":
    main()
