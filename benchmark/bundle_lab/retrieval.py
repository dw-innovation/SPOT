"""The retrieval test: phrase -> expected bundle(s), scored against a local tag search, without an LLM.

    python -m bundle_lab.retrieval make-gold                          # once: the gold set's phrases
    python -m bundle_lab.retrieval run data/work/bundles/base.xlsx --name base

`run` rebuilds the local index from the sheet (`bundle_lab.index`), asks it for every phrase with
the tag search's own hybrid query (BM25 on the name + kNN on the embedding, scores added, as in
`search_ops.search_manual_mapping`) and prints hit@1, hit@5 and MRR per source and part
(dev / held-out). Results go to `data/work/bundles/retrieval/<name>.json` and `<name>_ranks.csv`.

Sources:
- `gold`: entity and property names of the official gold set (benchmarking/data/
  descriptor_updates_13052026.xlsx), each mapped to the bundles whose descriptor it is, as
  `spot_api/chat/compare.py` maps them (core bundles for entities, property bundles for properties).
  A name is held-out when it occurs only in held-out sentences (`benchmark_report.is_holdout`).
  Names that are no descriptor of the base sheet have no expected bundle; those labelled by hand in
  `bundle_lab/gold_hand_labels.json` form the source `gold_hand`, the rest are left out (listed in
  `data/work/bundles/retrieval/gold_unmapped.txt`).
- `descriptors`: every descriptor of the sheet under test, which should find its own bundle
  (a sanity floor; reported as part "all").
- `user`: object and attribute phrases from the prompt logs with the bundle a judge found right
  (`bundle_lab.demand write`; classes hit, wrong and attribute), split 70/30 by `split_70_30`.
- `wiki`: English iD preset names and search terms whose preset tags equal an alternative of a
  bundle, minus phrases that are already descriptors (`bundle_lab.world wiki-phrases`), split 70/30.
- `gap`: iD search terms of the tags that the change list's gap rows bring in (new bundles, tags
  added to a bundle) and missing user phrases those rows answer, expecting the receiving bundle
  (`bundle_lab.gaps report`); split 70/30 by a hash of the phrase. On the base sheet the new
  bundles do not exist, so these phrases measure what the gap rows add.
- `prop`: iD field labels and terms of the keys the change list's property rows bring in, and
  user phrases those rows answer that no other source holds (`bundle_lab.properties report`);
  split 70/30 by the same hash as `gap`.

Scoring: hits are reduced to bundles in rank order (first hit per bundle). A hit counts when the
bundle id is expected, or when its tags (IMR) equal an expected bundle's tags, so a test set
made on the base sheet still holds when a candidate sheet changes ids. hit@5 and MRR use the
first 10 hits the tag search returns (its default size); a bundle not among them scores 0.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .sheet import bundles, read_sheet, tags_to_imr

ROOT = Path(os.environ.get("SPOT_CHATBOT_DIR") or Path(__file__).resolve().parents[2] / "api" / "tools" / "chat")   # the chat scripts (data/work, spot_api.chat)
WORK = ROOT / "data" / "work" / "bundles"
TESTSET = WORK / "retrieval" / "testset.jsonl"
GOLD_FILE = Path(os.environ.get("SPOT_DESCRIPTOR_GOLD", ROOT.parent / "kid2-spot-datageneration/benchmarking/data/descriptor_updates_13052026.xlsx"))
GOLD_SHEET = "descriptor_updates_13052026"
BASE_SHEET = WORK / "base.xlsx"
SIZE, K, NUM_CANDIDATES = 10, 10, 100      # as in the tag search's search_ops.py
CONFIDENCE = 0.5


def norm(text) -> str:
    """The chat's normalisation of a search word (tag_search.py) and compare.py's name key."""
    return " ".join(str(text).lower().split())


def compare_key(text) -> str:
    return " ".join(str(text).casefold().replace("-", " ").replace("_", " ").split())


def canon_imr(imr) -> str:
    return json.dumps(imr, sort_keys=True, ensure_ascii=False)


# ----- test set ------------------------------------------------------------ #

def descriptor_index(sheet_bundles) -> tuple[dict, dict]:
    """compare_key(descriptor) -> {"core": [bundle ids], "prop": [bundle ids]}; id -> canonical IMR."""
    index: dict[str, dict[str, list[str]]] = defaultdict(lambda: {"core": [], "prop": []})
    imr = {}
    for b in sheet_bundles:
        imr[b.id] = canon_imr(tags_to_imr(b.tags))
        for d in b.descriptors:
            for kind in ("core", "prop"):
                if kind in b.kind and b.id not in index[compare_key(d)][kind]:
                    index[compare_key(d)][kind].append(b.id)
    return index, imr


def gold_phrases(gold_rows, sheet_bundles, is_holdout, hand_labels: dict | None = None) -> tuple[list[dict], list[str]]:
    """gold_rows: (sentence, parsed YAML) pairs. Returns test rows and the names without a bundle.
    hand_labels: "kind:name" -> bundle ids, for names that are no descriptor."""
    index, imr = descriptor_index(sheet_bundles)
    seen: dict[tuple[str, str], set[bool]] = defaultdict(set)
    for sentence, query in gold_rows:
        held = is_holdout(sentence)
        for entity in (query or {}).get("entities") or []:
            name = norm(entity.get("name", ""))
            if name and not name.startswith("brand:"):
                seen[(name, "core")].add(held)
            for prop in entity.get("properties") or []:
                if prop.get("name"):
                    seen[(norm(prop["name"]), "prop")].add(held)
    rows, unmapped = [], []
    for (name, kind), parts in sorted(seen.items()):
        ids = index.get(compare_key(name), {}).get(kind, [])
        source = "gold"
        if not ids:
            unmapped.append(f"{kind}:{name}")
            ids = [i for i in (hand_labels or {}).get(f"{kind}:{name}", []) if i in imr]
            source = "gold_hand"
            if not ids:
                continue
        rows.append({"phrase": name, "source": source, "kind": kind,
                     "split": "dev" if False in parts else "holdout",
                     "expected_ids": ids, "expected_imrs": sorted({imr[i] for i in ids})})
    return rows, unmapped


def make_gold(gold_file=GOLD_FILE, sheet=GOLD_SHEET, base=BASE_SHEET, out=TESTSET) -> None:
    import pandas as pd
    import yaml
    import sys
    sys.path.insert(0, str(ROOT))
    from benchmark_report import is_holdout

    df = pd.read_excel(gold_file, sheet_name=sheet)
    df = df[df["sentence"].notna() & df["YAML"].notna()]
    gold_rows = [(s, yaml.safe_load(y)) for s, y in zip(df["sentence"], df["YAML"])]
    hand = json.loads((Path(__file__).parent / "gold_hand_labels.json").read_text("utf-8"))["labels"]
    rows, unmapped = gold_phrases(gold_rows, bundles(read_sheet(base)), is_holdout, hand)
    others = [r for r in load_testset(out) if not r["source"].startswith("gold")] if Path(out).exists() else []
    write_testset(rows + others, out)
    counts = defaultdict(int)
    for r in rows:
        counts[(r["source"], r["kind"], r["split"])] += 1
    print(f"gold phrases: {dict(counts)}; no descriptor of the base sheet: {len(unmapped)} "
          f"({sum(r['source'] == 'gold_hand' for r in rows)} of them labelled by hand)")
    (Path(out).parent / "gold_unmapped.txt").write_text("\n".join(unmapped) + "\n", encoding="utf-8")


def load_testset(path=TESTSET) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_testset(rows: list[dict], path=TESTSET) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def split_70_30(items: list[str], seed: int = 20261126) -> dict[str, str]:
    """A fixed 70/30 dev/held-out split of phrases (for the user and wiki sources)."""
    ordered = sorted(set(items))
    random.Random(seed).shuffle(ordered)
    cut = round(len(ordered) * 0.7)
    return {p: ("dev" if i < cut else "holdout") for i, p in enumerate(ordered)}


def descriptor_rows(sheet_bundles) -> list[dict]:
    imr = {b.id: canon_imr(tags_to_imr(b.tags)) for b in sheet_bundles}
    owners: dict[str, list[str]] = defaultdict(list)
    for b in sheet_bundles:
        for d in b.descriptors:
            if b.id not in owners[norm(d)]:
                owners[norm(d)].append(b.id)
    return [{"phrase": p, "source": "descriptors", "kind": "any", "split": "all",
             "expected_ids": ids, "expected_imrs": sorted({imr[i] for i in ids})}
            for p, ids in sorted(owners.items())]


# ----- scoring --------------------------------------------------------------- #

def ranked_bundles(hits: list[dict]) -> list[tuple[str, str]]:
    """(bundle id, canonical IMR) per bundle, in rank order, after the confidence cut."""
    out, seen = [], set()
    for h in hits:
        if h.get("_score", 0) < CONFIDENCE:
            continue
        src = h["_source"]
        if src["cluster_id"] in seen:
            continue
        seen.add(src["cluster_id"])
        out.append((src["cluster_id"], canon_imr(src["imr"])))
    return out


def rank_of(row: dict, ranked: list[tuple[str, str]]) -> int:
    """1-based rank of the first expected bundle, 0 if absent."""
    ids, imrs = set(row["expected_ids"]), set(row["expected_imrs"])
    for i, (bid, imr) in enumerate(ranked, 1):
        if bid in ids or imr in imrs:
            return i
    return 0


def summarise(rows: list[dict], ranks: list[int]) -> dict:
    groups: dict[tuple[str, str], list[int]] = defaultdict(list)
    for r, rank in zip(rows, ranks):
        groups[(r["source"], r["split"])].append(rank)
        if r["split"] != "all":
            groups[(r["source"], "all")].append(rank)
    result = {}
    for (source, split), rs in sorted(groups.items()):
        n = len(rs)
        result[f"{source}/{split}"] = {
            "n": n,
            "hit@1": round(sum(r == 1 for r in rs) / n, 4),
            "hit@5": round(sum(1 <= r <= 5 for r in rs) / n, 4),
            "mrr": round(sum(1 / r for r in rs if r) / n, 4),
        }
    return result


def es_search(index: str, phrase: str, vector, es_url: str) -> list[dict]:
    body = {"query": {"match": {"name": phrase}},
            "knn": {"field": "embeddings", "query_vector": vector, "k": K, "num_candidates": NUM_CANDIDATES},
            "_source": ["imr", "name", "cluster_id", "descriptors"], "size": SIZE}
    request = urllib.request.Request(f"{es_url}/{index}/_search", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)["hits"]["hits"]


def run(sheet: str, name: str, sources: set[str] | None = None, rebuild: bool = True,
        also_expected: dict | None = None) -> dict:
    """also_expected: (source, phrase) -> more bundle ids that count as right (a relabel, e.g. for a
    bundle a change list splits off or adds); scored apart as `scores_relabelled`."""
    from . import index as lab_index
    import numpy as np

    sheet_bundles = bundles(read_sheet(sheet))
    rows = (load_testset() if TESTSET.exists() else []) + descriptor_rows(sheet_bundles)
    if sources:
        rows = [r for r in rows if r["source"] in sources]
    report = lab_index.build(sheet, name) if rebuild else {}
    phrases = sorted({norm(r["phrase"]) for r in rows})
    lab_index.embed(phrases)
    keys = json.loads((WORK / "emb" / "keys.json").read_text("utf-8"))
    vectors = np.load(WORK / "emb" / "vectors.npy")
    position = {k: i for i, k in enumerate(keys)}

    def search(p):
        return p, ranked_bundles(es_search(name, p, vectors[position[p]].tolist(), lab_index.ES_URL))

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = dict(pool.map(search, phrases))
    ranks = [rank_of(r, results[norm(r["phrase"])]) for r in rows]
    summary = {"sheet": str(sheet), "index": name, "build": report, "scores": summarise(rows, ranks)}
    relabelled = ranks
    if also_expected:
        relabelled = [rank_of({**r, "expected_ids": r["expected_ids"] + also_expected.get((r["source"], r["phrase"]), [])},
                              results[norm(r["phrase"])]) for r in rows]
        summary["scores_relabelled"] = summarise(rows, relabelled)
    out_dir = WORK / "retrieval"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{name}.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), "utf-8")
    with open(out_dir / f"{name}_ranks.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["source", "split", "kind", "phrase", "rank", "top_bundle", "rank_relabelled"])
        for r, rank, rel in zip(rows, ranks, relabelled):
            top = results[norm(r["phrase"])]
            w.writerow([r["source"], r["split"], r.get("kind", ""), r["phrase"], rank, top[0][0] if top else "", rel])
    return summary


def print_summary(summary: dict) -> None:
    print(f"sheet {summary['sheet']}  index {summary['index']}  {summary.get('build', {})}")
    print(f"{'source/part':<22}{'n':>6}{'hit@1':>8}{'hit@5':>8}{'MRR':>8}")
    for key, s in summary["scores"].items():
        print(f"{key:<22}{s['n']:>6}{s['hit@1']:>8.3f}{s['hit@5']:>8.3f}{s['mrr']:>8.3f}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("make-gold")
    r = sub.add_parser("run")
    r.add_argument("sheet")
    r.add_argument("--name", default="base", help="local index name (lowercase)")
    r.add_argument("--sources", help="comma-separated, e.g. gold,user (default: all)")
    r.add_argument("--no-rebuild", action="store_true", help="score the existing index of that name")
    args = parser.parse_args()
    if args.action == "make-gold":
        make_gold()
    else:
        sources = set(args.sources.split(",")) if args.sources else None
        print_summary(run(args.sheet, args.name, sources, rebuild=not args.no_rebuild))


if __name__ == "__main__":
    main()
