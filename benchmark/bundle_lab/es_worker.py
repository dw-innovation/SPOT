"""Runs inside the tag search API image: embeds texts and fills an Elasticsearch index.

Started by `bundle_lab.index`, not by hand:

    python /lab/es_worker.py index --file /work/index/base.jsonl --index base --cache /work/emb
    python /lab/es_worker.py embed --file /work/queries.txt --cache /work/emb

`index` does what the tag search's `app/search_engine/index.py` does (same settings, mappings
and document fields: name, imr, cluster_id, description, embeddings, descriptors), but encodes
in batches and keeps every vector in an on-disk cache keyed by the text, so a sheet that changes
a few descriptors is re-indexed in seconds. `embed` only fills the cache (for the retrieval
test's query phrases). Only the standard library, numpy, elasticsearch and
sentence-transformers are used: they are in the image.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import numpy as np

MODEL_PATH = os.getenv("SENT_TRANSFORMER", "/hfmodel")
ES_HOST = os.getenv("SEARCH_ENGINE_HOST", "http://localhost:9200")


class Cache:
    """text -> vector, stored as one .npy file plus a JSON list of the texts."""

    def __init__(self, folder: str):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.keys_file = self.folder / "keys.json"
        self.keys: list[str] = json.loads(self.keys_file.read_text("utf-8")) if self.keys_file.exists() else []
        self.vectors = np.load(self.folder / "vectors.npy") if self.keys else np.zeros((0, 768), "float32")
        self.position = {k: i for i, k in enumerate(self.keys)}

    def get(self, text: str):
        i = self.position.get(text)
        return None if i is None else self.vectors[i]

    def fill(self, texts: list[str], batch_size: int = 64) -> int:
        missing = sorted({t for t in texts if t not in self.position})
        if not missing:
            return 0
        from sentence_transformers import SentenceTransformer
        model = SentenceTransformer(MODEL_PATH)
        new = model.encode(missing, batch_size=batch_size, show_progress_bar=False).astype("float32")
        self.vectors = np.vstack([self.vectors, new])
        for t in missing:
            self.position[t] = len(self.keys)
            self.keys.append(t)
        np.save(self.folder / "vectors.npy", self.vectors)
        self.keys_file.write_text(json.dumps(self.keys, ensure_ascii=False), "utf-8")
        return len(missing)


def read_jsonl(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def build_index(rows: list[dict], index: str, cache: Cache, settings: dict, mappings: dict) -> int:
    from elasticsearch import Elasticsearch, helpers
    es = Elasticsearch(ES_HOST, request_timeout=120)
    names = [r["key"].strip().lower() for r in rows]
    added = cache.fill(names)
    es.indices.delete(index=index, ignore_unavailable=True)
    es.indices.create(index=index, settings=settings, mappings=mappings)
    # No timed refreshes while loading: segment boundaries (and so the HNSW graph after the merge)
    # would depend on timing, and the same sheet would give slightly different kNN hits per build.
    es.indices.put_settings(index=index, settings={"index": {"refresh_interval": "-1"}})
    actions = ({
        "_index": index,
        "_source": {
            "name": name, "imr": r["imr"], "cluster_id": r["cluster_id"], "description": name,
            "embeddings": cache.get(name).tolist(), "descriptors": r["descriptors"],
        },
    } for name, r in zip(names, rows))
    helpers.bulk(es, actions, chunk_size=500)
    es.indices.refresh(index=index)
    es.indices.forcemerge(index=index, max_num_segments=1)   # one segment: the same HNSW graph every time
    es.indices.put_settings(index=index, settings={"index": {"refresh_interval": None}})
    es.indices.refresh(index=index)
    count = es.count(index=index)["count"]
    print(json.dumps({"index": index, "docs": count, "new_vectors": added}))
    return count


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["index", "embed"])
    parser.add_argument("--file", required=True)
    parser.add_argument("--cache", required=True)
    parser.add_argument("--index")
    parser.add_argument("--settings", default="/configs/settings.json")
    parser.add_argument("--mappings", default="/configs/mappings.json")
    args = parser.parse_args()
    cache = Cache(args.cache)
    if args.action == "embed":
        with open(args.file, encoding="utf-8") as f:
            texts = [line.rstrip("\n") for line in f if line.strip()]
        print(json.dumps({"texts": len(texts), "new_vectors": cache.fill(texts)}))
        return
    settings = json.loads(Path(args.settings).read_text())
    mappings = json.loads(Path(args.mappings).read_text())
    build_index(read_jsonl(args.file), args.index, cache, settings, mappings)


if __name__ == "__main__":
    main()
