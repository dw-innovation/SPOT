"""Search-side experiments on the local tag search: score fusion, embedding model, one vector per
descriptor or per bundle. Measured with the retrieval test on the candidate sheet; nothing live changes.

    python -m bundle_lab.search_exp ml-phrases     # sources user_ml and wiki_ml (non-English phrases), once
    python -m bundle_lab.search_exp run            # every variant -> data/work/session8/search_exp.json
    python -m bundle_lab.search_exp report         # search_exp.xlsx + data/work/bundles/team/search_proposals.md
    python -m bundle_lab.search_exp check-api --fusion norm --weight 0.2 --unit bundle   # patched API vs emulation

How it works. The live tag search sends one Elasticsearch request with a BM25 `match` on the
descriptor and a kNN clause (k 10, 100 candidates) on its embedding; Elasticsearch adds the two
scores, so a raw BM25 score (about 1.5-15) outweighs a cosine score (0.5-1). Here the two parts are
fetched apart and fused on the client, so any fusion can be scored on the same index:
- BM25: the lab's Elasticsearch index of the sheet (same analyzer), top 200 descriptors per phrase,
  with the operator `or` (as live) and `and` (every word must match);
- dense: exact cosine in numpy over every descriptor's vector (the lab's embedding caches, one per
  model; HNSW with 100 candidates over 9,000 vectors is near-exact, `sum_k10` checks it against
  the live-style query of `bundle_lab.retrieval`);
- fusions (per descriptor document, then reduced to bundles in rank order, 10 documents as the API):
  `sum_k<k>` (BM25 + (1 + cos) / 2 for the k nearest; `sum_k10` is the live query), `bm25and_sum_k10`,
  `knn`, `bm25`, `rrf<c>` (sum of 1 / (c + rank) over both lists), `norm<w>` (w * BM25 / the best
  BM25 of the phrase + (1 - w) * cos);
- models: `mpnet` (all-mpnet-base-v2, English, live), `pmpnet` (paraphrase-multilingual-mpnet-
  base-v2, 50+ languages), `e5` (multilingual-e5-base, "query: " in front of every text); all have
  768 dimensions, so the index mapping stays;
- units: `desc` (one vector per descriptor, as live), `bundle_max` (bundle level, best descriptor:
  isolates the bundle-level fusion), `bundle_mean` (one vector per bundle: the normalised mean of
  its descriptors' vectors), `bundle_text` (one vector of the bundle's descriptors as one text).
  At bundle level BM25 is the best BM25 of the bundle's descriptors and the 10 best bundles count.

Sources: the retrieval test (`retrieval.TESTSET`, strict and relabelled as in `bundle_lab.trial`),
the candidate sheet's descriptors, and two non-English sources in `testset_ml.jsonl` (kept apart
from the main test set): `user_ml`, the original non-English words of prompts whose English phrase
is a `user` test row (same expected bundle and split), and `wiki_ml`, iD preset names and terms in
de, fr, it, es, nl, uk and ru for presets that map to a bundle (split 70/30 by preset; 600 drawn per
language with a fixed seed out of about 22,000). Words that
are an English test phrase or a descriptor are left out. Choices are made on the dev part only.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import time
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from .retrieval import TESTSET, canon_imr, descriptor_rows, load_testset, norm, rank_of, summarise, write_testset
from .sheet import bundles, index_rows, read_sheet, tags_to_imr

ROOT = Path(os.environ.get("SPOT_CHATBOT_DIR") or Path(__file__).resolve().parents[2] / "api" / "tools" / "chat")   # the chat scripts (data/work, spot_api.chat)
WORK = ROOT / "data" / "work" / "bundles"
SESSION = ROOT / "data" / "work" / "session8"
TEAM = WORK / "team"
TESTSET_ML = WORK / "retrieval" / "testset_ml.jsonl"
KEEP_SHEET = WORK / "candidates" / "trial_keep.xlsx"
INDEX_NAME = "s8_keep"
RESULTS = SESSION / "search_exp.json"
DECIDING = ("gold", "gold_hand", "user", "wiki", "gap", "prop")
ML_SOURCES = ("user_ml", "wiki_ml")
ML_LANGS = ["de", "fr", "it", "es", "nl", "uk", "ru"]
BM25_SIZE, KNN_DEPTH, DOCS = 200, 100, 10
WIKI_ML_PER_LANG = 600
MODELS = {   # slug -> (Hugging Face cache folder, embedding cache folder under data/work/bundles, text prefix)
    "mpnet": ("models--sentence-transformers--all-mpnet-base-v2", "emb", ""),
    "pmpnet": ("models--sentence-transformers--paraphrase-multilingual-mpnet-base-v2", "emb_pmpnet", ""),
    "e5": ("models--intfloat--multilingual-e5-base", "emb_e5", "query: "),
}
FUSIONS = ["sum_k10", "sum_k50", "bm25and_sum_k10", "knn", "bm25", "rrf10", "rrf60",
           *[f"norm{w / 10:.1f}" for w in range(1, 10)]]
UNITS = ["desc", "bundle_max", "bundle_mean", "bundle_text"]


# ----- fusion (pure) ---------------------------------------------------------------------- #

def fuse(fusion: str, bm25: dict[int, float], cos: dict[int, float], knn: list[int], bm25_and: dict[int, float] | None = None,
         size: int = DOCS) -> list[int]:
    """Candidate ids (documents or bundles) in rank order.
    bm25: id -> BM25 score (the BM25 hits only); cos: id -> cosine for every candidate id;
    knn: ids by cosine, best first (at least 50); bm25_and: BM25 with every word required."""
    scores: dict[int, float] = {}
    if fusion.startswith("sum_k") or fusion.startswith("bm25and_sum_k"):
        k = int(fusion.rsplit("_k", 1)[1])
        lexical = bm25_and if fusion.startswith("bm25and") else bm25
        lexical = lexical or {}
        for i, s in lexical.items():
            scores[i] = s
        for i in knn[:k]:
            scores[i] = scores.get(i, 0.0) + (1 + cos[i]) / 2
        scores = {i: s for i, s in scores.items() if s >= 0.5}       # the API's confidence cut
    elif fusion == "knn":
        scores = {i: cos[i] for i in knn[:size]}
    elif fusion == "bm25":
        scores = dict(bm25)
    elif fusion.startswith("rrf"):
        c = int(fusion[3:])
        for r, i in enumerate(sorted(bm25, key=lambda i: -bm25[i]), 1):
            scores[i] = scores.get(i, 0.0) + 1 / (c + r)
        for r, i in enumerate(knn, 1):
            scores[i] = scores.get(i, 0.0) + 1 / (c + r)
    elif fusion.startswith("norm"):
        w = float(fusion[4:])
        top = max(bm25.values()) if bm25 else 0.0
        for i in set(bm25) | set(knn):
            scores[i] = w * (bm25.get(i, 0.0) / top if top else 0.0) + (1 - w) * cos[i]
    else:
        raise ValueError(fusion)
    return sorted(scores, key=lambda i: (-scores[i], i))[:size]


def to_bundles(doc_ids: list[int], doc_bundle: list[int]) -> list[int]:
    out, seen = [], set()
    for d in doc_ids:
        b = doc_bundle[d]
        if b not in seen:
            seen.add(b)
            out.append(b)
    return out


def dev_score(rows: list[dict], ranks: list[int], sources=DECIDING) -> float:
    return round(sum(1 / r for row, r in zip(rows, ranks) if r and row["split"] == "dev" and row["source"] in sources), 4)


# ----- non-English sources ------------------------------------------------------------------ #

def user_ml_rows(extract_rows: list[dict], user_rows: list[dict], english: set[str]) -> list[dict]:
    """Original non-English words of the extracted items whose English phrase is a user test row."""
    from .demand import norm_phrase
    by_phrase = {r["phrase"]: r for r in user_rows}
    counts: dict[str, Counter] = defaultdict(Counter)      # original -> English phrase counts
    langs: dict[str, Counter] = defaultdict(Counter)
    for row in extract_rows:
        lang = (row.get("lang") or "").lower()[:2]
        if not lang or lang == "en":
            continue
        for item in row.get("items", []):
            en, text = norm_phrase(item.get("en", "")), norm_phrase(item.get("text", ""))
            if en in by_phrase and text and text != en and len(text) <= 60:
                counts[text][en] += 1
                langs[text][lang] += 1
    out = []
    for text, ens in sorted(counts.items()):
        if norm(text) in english or text.rstrip("s") == ens.most_common(1)[0][0].rstrip("s"):
            continue          # an English word or plural, not a test of other languages
        en = ens.most_common(1)[0][0]
        u = by_phrase[en]
        out.append({"phrase": text, "source": "user_ml", "kind": u["kind"], "split": u["split"],
                    "lang": langs[text].most_common(1)[0][0], "prompts": sum(ens.values()), "english": en,
                    "expected_ids": u["expected_ids"], "expected_imrs": u["expected_imrs"]})
    return out


def wiki_ml_rows(presets: list[dict], preset_ids: dict[str, list[str]], imr: dict[str, str], english: set[str]) -> list[dict]:
    """iD preset names and terms in ML_LANGS -> the preset's bundles (split 70/30 by preset)."""
    from .retrieval import split_70_30
    split = split_70_30([p["preset"] for p in presets if preset_ids.get(p["preset"])])
    expected: dict[str, list[str]] = defaultdict(list)
    meta: dict[str, tuple[str, str]] = {}
    for p in presets:
        ids = preset_ids.get(p["preset"])
        if not ids:
            continue
        for lang in ML_LANGS:
            for phrase in [p.get(f"name_{lang}") or "", *(p.get(f"terms_{lang}") or [])]:
                phrase = norm(phrase)
                if not phrase or phrase in english or len(phrase) > 60:
                    continue
                meta.setdefault(phrase, (lang, split[p["preset"]]))
                expected[phrase] += [i for i in ids if i not in expected[phrase]]
    return [{"phrase": ph, "source": "wiki_ml", "kind": "core", "split": meta[ph][1], "lang": meta[ph][0],
             "expected_ids": ids, "expected_imrs": sorted({imr[i] for i in ids})} for ph, ids in sorted(expected.items())]


def sample_per_lang(rows: list[dict], n: int, seed: int = 20261126) -> list[dict]:
    """At most n rows per language, drawn with a fixed seed (keeps the run short)."""
    import random
    out = []
    for lang in sorted({r["lang"] for r in rows}):
        group = [r for r in rows if r["lang"] == lang]
        random.Random(seed).shuffle(group)
        out += group[:n]
    return sorted(out, key=lambda r: r["phrase"])


def make_ml_phrases(sheet=KEEP_SHEET) -> dict:
    from .demand import OUT as DEMAND_OUT, read_jsonl
    from .world import ID_SCHEMA, LANGS, WORLD_CACHE, Fetcher, id_presets, preset_bundles

    base = bundles(read_sheet(WORK / "base.xlsx"))
    imr = {b.id: canon_imr(tags_to_imr(b.tags)) for b in base}
    testset = load_testset()
    english = {norm(r["phrase"]) for r in testset} | {norm(d) for s in (base, bundles(read_sheet(sheet))) for b in s
                                                       for d in b.descriptors}
    user = user_ml_rows(read_jsonl(DEMAND_OUT / "extract.jsonl"), [r for r in testset if r["source"] == "user"], english)
    world = Fetcher(WORLD_CACHE, offline=True)
    translations = {lang: world.get(f"{ID_SCHEMA}/translations/{lang}.json") for lang in LANGS}
    presets = id_presets(world.get(f"{ID_SCHEMA}/presets.json"), translations)
    preset_ids = {p["preset"]: preset_bundles(p["tags"], base) for p in presets}
    wiki = sample_per_lang(wiki_ml_rows(presets, preset_ids, imr, english), WIKI_ML_PER_LANG)
    write_testset(user + wiki, TESTSET_ML)
    counts = Counter((r["source"], r["split"]) for r in user + wiki)
    langs = Counter((r["source"], r["lang"]) for r in user + wiki)
    print(f"ml phrases: {dict(counts)}; languages: {dict(langs)}")
    return {"counts": {f"{s}/{p}": n for (s, p), n in counts.items()}, "langs": {f"{s}/{l}": n for (s, l), n in langs.items()}}


# ----- the experiment --------------------------------------------------------------------- #

def bm25_lists(phrases: list[str], index: str, operator: str, cache: Path) -> dict[str, list[tuple[str, float]]]:
    """phrase -> [(descriptor, BM25 score)] from the lab's Elasticsearch, cached on disk."""
    from .index import ES_URL
    if cache.exists():
        stored = json.loads(cache.read_text("utf-8"))
        if set(phrases) <= set(stored):
            return stored
    def one(p):
        body = {"query": {"match": {"name": {"query": p, "operator": operator}}}, "_source": ["name"], "size": BM25_SIZE}
        req = urllib.request.Request(f"{ES_URL}/{index}/_search", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return p, [(h["_source"]["name"], h["_score"]) for h in json.load(r)["hits"]["hits"]]
    with ThreadPoolExecutor(max_workers=8) as pool:
        out = dict(pool.map(one, phrases))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(out, ensure_ascii=False), "utf-8")
    return out


def vectors(model: str, texts: list[str]) -> np.ndarray:
    """Normalised vectors of texts (prefix added for e5), embedded once into the model's cache."""
    from . import index as lab_index
    repo, cache, prefix = MODELS[model]
    keyed = [prefix + t.replace("\n", " ") for t in texts]
    folder = WORK / cache
    have = set(json.loads((folder / "keys.json").read_text("utf-8"))) if (folder / "keys.json").exists() else set()
    if not set(keyed) <= have:
        lab_index.embed(sorted(set(keyed) - have), model_repo=repo, cache=cache)
    keys = json.loads((folder / "keys.json").read_text("utf-8"))
    pos = {k: i for i, k in enumerate(keys)}
    vecs = np.load(folder / "vectors.npy")[[pos[k] for k in keyed]].astype("float32")
    return vecs / np.linalg.norm(vecs, axis=1, keepdims=True)


def bundle_text(descriptors) -> str:
    return ", ".join(descriptors)


def rank_rows(rows: list[dict], ranked: dict[str, list[int]], bundle_info: list[tuple[str, str]], also: dict | None) -> tuple[list[int], list[int]]:
    strict, rel = [], []
    for r in rows:
        lst = [bundle_info[b] for b in ranked[norm(r["phrase"])]]
        strict.append(rank_of(r, lst))
        extra = (also or {}).get((r["source"], r["phrase"]))
        rel.append(rank_of({**r, "expected_ids": r["expected_ids"] + extra}, lst) if extra else strict[-1])
    return strict, rel


def run(models=tuple(MODELS), fusions=tuple(FUSIONS), units=tuple(UNITS), sheet=KEEP_SHEET, rebuild: bool = True) -> dict:
    from . import index as lab_index
    from .trial import relabel_all

    started = time.time()
    sheet_bundles = bundles(read_sheet(sheet))
    docs = index_rows(sheet_bundles)
    bundle_ids = [b.id for b in sheet_bundles]
    bpos = {b: i for i, b in enumerate(bundle_ids)}
    bundle_info = [(b.id, canon_imr(tags_to_imr(b.tags))) for b in sheet_bundles]
    doc_names = [d["key"].strip().lower() for d in docs]
    doc_pos = {n: i for i, n in enumerate(doc_names)}
    doc_bundle = [bpos[d["cluster_id"]] for d in docs]
    members: list[list[int]] = [[] for _ in bundle_ids]
    for i, b in enumerate(doc_bundle):
        members[b].append(i)

    testset = load_testset()
    ml = load_testset(TESTSET_ML) if TESTSET_ML.exists() else []
    rows = testset + descriptor_rows(sheet_bundles) + ml
    also = relabel_all(testset)
    phrases = sorted({norm(r["phrase"]) for r in rows})
    if rebuild:
        lab_index.build(str(sheet), INDEX_NAME)
    bm = bm25_lists(phrases, INDEX_NAME, "or", SESSION / f"bm25_or_{INDEX_NAME}.json")
    bm_and = bm25_lists(phrases, INDEX_NAME, "and", SESSION / f"bm25_and_{INDEX_NAME}.json")
    bm_doc = {p: {doc_pos[n]: s for n, s in bm[p]} for p in phrases}
    bm_and_doc = {p: {doc_pos[n]: s for n, s in bm_and[p]} for p in phrases}
    print(f"BM25 lists ready ({time.time() - started:.0f} s)")

    results = json.loads(RESULTS.read_text("utf-8")) if RESULTS.exists() else {}
    for model in models:
        dv = vectors(model, doc_names)
        qv = vectors(model, phrases)
        unit_vecs = {}
        if "bundle_mean" in units:
            mean = np.stack([dv[m].mean(axis=0) for m in members])
            unit_vecs["bundle_mean"] = mean / np.linalg.norm(mean, axis=1, keepdims=True)
        if "bundle_text" in units:
            unit_vecs["bundle_text"] = vectors(model, [bundle_text(b.descriptors) for b in sheet_bundles])
        print(f"{model}: vectors ready ({time.time() - started:.0f} s)")
        ranked: dict[tuple[str, str], dict[str, list[int]]] = defaultdict(dict)
        for start in range(0, len(phrases), 1000):
            block = phrases[start:start + 1000]
            sims = qv[start:start + 1000] @ dv.T                           # phrases x documents
            usims = {u: qv[start:start + 1000] @ v.T for u, v in unit_vecs.items()}
            for j, p in enumerate(block):
                row = sims[j]
                knn = np.argpartition(-row, KNN_DEPTH)[:KNN_DEPTH]
                knn = [int(i) for i in knn[np.argsort(-row[knn], kind="stable")]]
                cand = set(knn) | set(bm_doc[p]) | set(bm_and_doc[p])
                cos = {i: float(row[i]) for i in cand}
                if "desc" in units:
                    for f in fusions:
                        ranked[("desc", f)][p] = to_bundles(fuse(f, bm_doc[p], cos, knn, bm_and_doc[p]), doc_bundle)
                # bundle level: best BM25 of the bundle's descriptors; cosine per unit
                bb, bb_and = defaultdict(float), defaultdict(float)
                for i, s in bm_doc[p].items():
                    bb[doc_bundle[i]] = max(bb[doc_bundle[i]], s)
                for i, s in bm_and_doc[p].items():
                    bb_and[doc_bundle[i]] = max(bb_and[doc_bundle[i]], s)
                for unit in [u for u in units if u != "desc"]:
                    if unit == "bundle_max":
                        bc = np.full(len(bundle_ids), -1.0)
                        np.maximum.at(bc, doc_bundle, row)
                    else:
                        bc = usims[unit][j]
                    bknn = np.argpartition(-bc, KNN_DEPTH)[:KNN_DEPTH]
                    bknn = [int(i) for i in bknn[np.argsort(-bc[bknn], kind="stable")]]
                    bcos = {i: float(bc[i]) for i in set(bknn) | set(bb) | set(bb_and)}
                    for f in fusions:
                        ranked[(unit, f)][p] = fuse(f, dict(bb), bcos, bknn, dict(bb_and))
        for (unit, f), lists in ranked.items():
            strict, rel = rank_rows(rows, lists, bundle_info, also)
            results[f"{model}/{unit}/{f}"] = {
                "model": model, "unit": unit, "fusion": f,
                "dev_score": dev_score(rows, strict), "dev_score_rel": dev_score(rows, rel),
                "dev_score_ml": dev_score(rows, strict, ML_SOURCES),
                "scores": summarise(rows, strict), "relabelled": summarise(rows, rel)}
            if (unit, f) == ("desc", "sum_k10") or f in ("norm0.2", "norm0.3"):
                write_ranks(f"{model}_{unit}_{f}", rows, strict, rel, lists, bundle_info)
        print(f"{model}: {len(ranked)} variants scored ({time.time() - started:.0f} s)")
        RESULTS.parent.mkdir(parents=True, exist_ok=True)
        RESULTS.write_text(json.dumps(results, indent=1), "utf-8")
    return results


def write_ranks(name: str, rows, strict, rel, lists, bundle_info) -> None:
    import csv
    path = SESSION / "ranks" / f"{name}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["source", "split", "kind", "phrase", "rank", "top_bundle", "rank_relabelled"])
        for r, s, x in zip(rows, strict, rel):
            top = lists[norm(r["phrase"])]
            w.writerow([r["source"], r["split"], r.get("kind", ""), r["phrase"], s, bundle_info[top[0]][0] if top else "", x])


# ----- the patched API against the emulation -------------------------------------------- #

def check_api(fusion: str, weight: float, k: int, unit: str = "desc", sources=("user", "wiki", "gap", "prop", "gold_hand", "user_ml", "wiki_ml"),
              url: str | None = None) -> dict:
    """Ask the running (patched) API for every phrase of these sources and compare its bundle
    ranks with the emulation's ranks file of that variant."""
    import csv
    from .index import API_URL
    url = url or API_URL
    name = {"sum": "sum_k10", "norm": f"norm{weight:.1f}", "rrf": f"rrf{k}"}[fusion]
    ref = {}
    with open(SESSION / "ranks" / f"mpnet_{'bundle_max' if unit == 'bundle' else 'desc'}_{name}.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["source"] in sources:
                ref[(r["source"], r["split"], r["phrase"])] = int(r["rank"])
    rows = [r for r in load_testset() + (load_testset(TESTSET_ML) if TESTSET_ML.exists() else []) if r["source"] in sources]
    phrases = sorted({norm(r["phrase"]) for r in rows})

    def one(p):
        q = urllib.parse.urlencode({"word": p, "limit": DOCS})
        with urllib.request.urlopen(f"{url}?{q}", timeout=60) as r:
            hits = json.load(r)
        out, seen = [], set()
        for h in hits:
            if h["cluster_id"] not in seen:
                seen.add(h["cluster_id"])
                out.append((h["cluster_id"], canon_imr(h["imr"])))
        return p, out
    import urllib.parse
    with ThreadPoolExecutor(max_workers=4) as pool:
        got = dict(pool.map(one, phrases))
    same = differ = 0
    api_ranks = []
    for r in rows:
        a = rank_of(r, got[norm(r["phrase"])])
        api_ranks.append(a)
        e = ref.get((r["source"], r["split"], r["phrase"]))
        same += a == e
        differ += a != e
    out = {"variant": name, "unit": unit, "phrases": len(rows), "same_rank": same, "different_rank": differ,
           "api_scores": summarise(rows, api_ranks)}
    (SESSION / f"check_api_{unit}_{name}.json").write_text(json.dumps(out, indent=1), "utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "api_scores"}))
    return out


# ----- report --------------------------------------------------------------------------- #

COLUMNS = [("user", "dev"), ("user", "holdout"), ("wiki", "dev"), ("wiki", "holdout"), ("gap", "dev"),
           ("prop", "dev"), ("gold", "dev"), ("gold_hand", "dev"), ("descriptors", "all"),
           ("user_ml", "dev"), ("user_ml", "holdout"), ("wiki_ml", "dev"), ("wiki_ml", "holdout")]


def table(results: dict):
    import pandas as pd
    out = []
    for key, r in results.items():
        row = {"variant": key, "model": r["model"], "unit": r["unit"], "fusion": r["fusion"],
               "dev_score": r["dev_score"], "dev_score_rel": r["dev_score_rel"], "dev_score_ml": r["dev_score_ml"]}
        for source, part in COLUMNS:
            s = r["scores"].get(f"{source}/{part}")
            if s:
                row[f"{source} {part} hit@1"] = s["hit@1"]
                row[f"{source} {part} MRR"] = s["mrr"]
        rel = r["relabelled"].get("user/dev")
        row["user dev hit@1 rel."] = rel["hit@1"] if rel else None
        out.append(row)
    return pd.DataFrame(out).sort_values(["model", "unit", "dev_score"], ascending=[True, True, False])


LIVE = "mpnet/desc/sum_k10"
REPORT_ROWS = [("user", "dev"), ("user", "holdout"), ("wiki", "dev"), ("wiki", "holdout"), ("gap", "dev"),
               ("gap", "holdout"), ("prop", "dev"), ("prop", "holdout"), ("gold", "dev"), ("gold", "holdout"),
               ("gold_hand", "dev"), ("descriptors", "all"), ("user_ml", "dev"), ("user_ml", "holdout"),
               ("wiki_ml", "dev"), ("wiki_ml", "holdout")]


def eligible(results: dict, key: str) -> bool:
    """The descriptor floor holds (every descriptor finds its own bundle, >= 0.999) and gold dev is not worse."""
    s, live = results[key]["scores"], results[LIVE]["scores"]
    return s["descriptors/all"]["hit@1"] >= 0.999 and s["gold/dev"]["hit@1"] >= live["gold/dev"]["hit@1"]


def best(results: dict, model: str | None = None, unit: str | None = None, score: str = "dev_score") -> str:
    keys = [k for k, r in results.items() if (model is None or r["model"] == model) and (unit is None or r["unit"] == unit)
            and eligible(results, k)]
    return max(keys, key=lambda k: (results[k][score], k))


def md_table(results: dict, keys: list[tuple[str, str]]) -> str:
    head = "| source / part | n | " + " | ".join(label for label, _ in keys) + " |"
    lines = [head, "|" + "---|" * (len(keys) + 2)]
    for source, part in REPORT_ROWS:
        cells = []
        for _, k in keys:
            v = results[k]["scores"].get(f"{source}/{part}")
            cells.append(f"{v['hit@1']:.3f} / {v['mrr']:.3f}" if v else "")
        n = results[keys[0][1]]["scores"].get(f"{source}/{part}", {}).get("n", "")
        lines.append(f"| {source} {part} | {n} | " + " | ".join(cells) + " |")
    rel = [f"{results[k]['relabelled']['user/dev']['hit@1']:.3f}" for _, k in keys]
    lines.append("| user dev, relabelled hit@1 | | " + " | ".join(rel) + " |")
    lines.append("| dev score (sum of 1/rank, English sources) | | " + " | ".join(f"{results[k]['dev_score']:.1f}" for _, k in keys) + " |")
    lines.append("| dev score, non-English sources | | " + " | ".join(f"{results[k]['dev_score_ml']:.1f}" for _, k in keys) + " |")
    return "\n".join(lines)


def live_agreement(es_ranks=WORK / "retrieval" / f"{INDEX_NAME}_ranks.csv",
                   emulated=SESSION / "ranks" / "mpnet_desc_sum_k10.csv") -> tuple[int, int]:
    """(phrases with the same rank, phrases compared): the live-style Elasticsearch query of
    `bundle_lab.retrieval` against its rebuild here."""
    import csv

    def load(path):
        with open(path, encoding="utf-8") as f:
            return {(r["source"], r["split"], r["phrase"]): r["rank"] for r in csv.DictReader(f)}
    a, b = load(es_ranks), load(emulated)
    common = [k for k in a if k in b]
    return sum(a[k] == b[k] for k in common), len(common)


def proposals_md(results: dict, check: dict | None, bench: str | None) -> str:
    s1, s1_desc = best(results, "mpnet"), best(results, "mpnet", "desc")
    s2 = best(results, "pmpnet", results[s1]["unit"])
    s2_alt = f"pmpnet/{results[s1]['unit']}/{results[s1]['fusion']}"
    e5 = best(results, "e5")
    mean = max([k for k in results if results[k]["unit"] == "bundle_mean" and results[k]["model"] == "mpnet"],
               key=lambda k: results[k]["dev_score"])
    text = max([k for k in results if results[k]["unit"] == "bundle_text" and results[k]["model"] == "mpnet"],
               key=lambda k: results[k]["dev_score"])
    r = results
    same, compared = live_agreement()

    def h1(k, src="user/dev"):
        return r[k]["scores"][src]["hit@1"]
    out = [f"""# Tag search: proposals for the search side

Local experiments only (`python -m bundle_lab.search_exp`): the live tag search, its index and its
code are unchanged. Measured on the kept candidate sheet of the change list
(`candidate_trial_keep.xlsx`, 896 bundles, 9,142 descriptors) with the retrieval test: phrase ->
expected bundle, hit@1 / MRR over the first 10 hits; the variant is chosen on the dev part only,
held-out figures are reported. The test's sources: `user` (phrases users asked for, judged),
`wiki` (iD preset names and terms), `gap` / `prop` (terms of the tags the new rows bring in),
`gold` / `gold_hand` (the benchmark's names), `descriptors` (every descriptor must find its own
bundle: a floor), and two non-English sources: `user_ml` (the users' own words in other languages
for the `user` phrases, {r[LIVE]['scores']['user_ml/all']['n']} words, mostly de, fr, uk, ru, it) and `wiki_ml`
(iD names in de, fr, it, es, nl, uk, ru, 600 per language).

How: the live query (one Elasticsearch request; BM25 on the descriptor plus kNN k 10 on its
embedding, the two scores added) is rebuilt on the client from a BM25 list and exact cosine
similarities, so every fusion is scored on the same index. The rebuilt live query gives the same
rank as the live-style query for {same:,} of {compared:,} phrases. A variant must keep the descriptor floor
(>= 0.999) and the gold dev score; among those, the highest dev score (sum of 1/rank over the dev
phrases of the English sources) wins. All variants: `search_exp.xlsx`.

## S1. Normalised score fusion, per bundle (same model, same index)

The live score adds a raw BM25 score (about 1.5-15) to a cosine score (0.5-1), so one shared word
beats a close meaning (on the candidate sheet, "street light" finds the road bundle first; with S1 the
street lamp bundle). Proposed: score = w x BM25 /
the best BM25 of the query + (1 - w) x cosine, w = {r[s1]['fusion'][4:]}, computed per bundle (the bundle's best
BM25 and its best cosine over its descriptors, one hit per bundle), from a BM25 list (200), the
cosine of those hits and the 100 nearest descriptors. Variant `{s1}`.

{md_table(r, [("today", LIVE), ("S1", s1), ("S1 per descriptor", s1_desc)])}

Cells: hit@1 / MRR; "today" is today's query on the candidate sheet. With S1, user hit@1 goes {h1(LIVE):.3f} -> {h1(s1):.3f} (dev) and {h1(LIVE, 'user/holdout'):.3f} -> {h1(s1, 'user/holdout'):.3f}
(held-out), wiki {h1(LIVE, 'wiki/dev'):.3f} -> {h1(s1, 'wiki/dev'):.3f} / {h1(LIVE, 'wiki/holdout'):.3f} -> {h1(s1, 'wiki/holdout'):.3f}, prop {h1(LIVE, 'prop/dev'):.3f} -> {h1(s1, 'prop/dev'):.3f};
gold and the descriptor floor stay; prop held-out falls by one of its 9 phrases. RRF, kNN only, BM25 only, BM25 with every word required and a
deeper kNN (k 50) all score below S1 (dev scores in `search_exp.xlsx`).
"""]
    if check:
        out.append(f"""Check: `tagsearch_fusion.py` (a drop-in `search_engine/search_ops.py` for the tag search API,
`FUSION=norm FUSION_WEIGHT={r[s1]['fusion'][4:]} FUSION_UNIT=bundle`) served locally gives the same bundle rank as the
emulation for {check['same_rank']:,} of {check['phrases']:,} test phrases (the rest: approximate kNN in
Elasticsearch, a bundle whose best descriptor is neither a BM25 hit nor among the 100 nearest);
its user dev hit@1 is {check['api_scores']['user/dev']['hit@1']:.3f}, wiki dev {check['api_scores']['wiki/dev']['hit@1']:.3f}.
""")
    if bench:
        out.append(bench + "\n")
    out.append(f"""Cost: three small searches per query instead of one (one `msearch` round trip); no reindex, no
mapping change. The returned score is on a new scale (0-1, cosine-like), which makes a "no
match" threshold possible (today's threshold of 0.5 never cuts: capability report finding 4);
the chat does not read the score. Risk: low; roll back by unsetting `FUSION`.

## S2. A multilingual embedding model with S1

`paraphrase-multilingual-mpnet-base-v2` (768 dimensions like today's model, so the index mapping
stays; reindex all descriptors with it and set `SENT_TRANSFORMER` for the API). Same fusion as S1
(`{s2_alt}`; the best eligible pmpnet variant at that unit is `{s2}`); `multilingual-e5-base` for
comparison (`{e5}`).

{md_table(r, [("today", LIVE), ("S1", s1), ("S2", s2_alt), ("e5", e5)])}

Words in other languages: `user_ml` hit@1 {h1(LIVE, 'user_ml/dev'):.3f} -> {h1(s2_alt, 'user_ml/dev'):.3f} (dev), {h1(LIVE, 'user_ml/holdout'):.3f} ->
{h1(s2_alt, 'user_ml/holdout'):.3f} (held-out); `wiki_ml` {h1(LIVE, 'wiki_ml/dev'):.3f} -> {h1(s2_alt, 'wiki_ml/dev'):.3f}. English user and wiki phrases stay at or
above today's figures but a little below S1 (user dev {h1(s1):.3f} -> {h1(s2_alt):.3f}, held-out {h1(s1, 'user/holdout'):.3f} ->
{h1(s2_alt, 'user/holdout'):.3f}; the small prop and gap held-out parts fall by one or two phrases). The descriptors stay English (the sheet's rule): BM25 still matches English
words only, the model carries the other languages. Whether S2 is worth it depends on how often
a non-English word reaches the tag search: the chat is told to use the user's words as the name
when they are no descriptor, so a German "Bushaltestelle" can reach it. e5 is below
paraphrase-multilingual-mpnet on English and similar on other languages: not proposed.
Cost: one reindex (about 9,000 descriptors, a few minutes on CPU), a model of 1.1 GB instead of
0.4 GB in the API image; query time similar (same size, base model). Risk: medium (all vectors
change); test on the chat's test sets before switching.

## Not proposed: one vector per bundle

- Mean of the bundle's descriptor vectors (`{mean}`): best dev score of all variants
  ({r[mean]['dev_score']:.1f} vs S1 {r[s1]['dev_score']:.1f}) and better wiki / gap / prop, but it breaks the floor: descriptors find
  their own bundle {r[mean]['scores']['descriptors/all']['hit@1']:.3f} (S1 1.000), gold dev {h1(mean, 'gold/dev'):.3f}, gold_hand dev {h1(mean, 'gold_hand/dev'):.3f}: an exact
  descriptor typed by the chat would sometimes go to another bundle. A per-descriptor index keeps
  each word reachable; the mean could come in as a third signal later.
- The bundle's descriptors as one text (`{text}`): worse than today on most sources (long lists
  blur the embedding, and the multilingual model reads only 128 tokens).

## Caveats

- Exact cosine in the emulation vs approximate kNN in Elasticsearch (checked above).
- `user_ml` holds the users' original words as the extraction model saw them, with some noise
  (English plurals, a few place names); counts only leave the git-ignored data.
- The retrieval test measures what the tag search returns first. The official benchmark reads
  the chat's names, not the tag search's answer, so it sees the search side only through the
  chat's tool notes.
""")
    return "\n".join(out)


def write_report() -> None:
    import pandas as pd
    results = json.loads(RESULTS.read_text("utf-8"))
    df = table(results)
    SESSION.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(SESSION / "search_exp.xlsx") as xw:
        df.to_excel(xw, sheet_name="variants", index=False)
    checks = sorted(SESSION.glob("check_api_bundle_*.json"))
    check = json.loads(checks[-1].read_text("utf-8")) if checks else None
    bench_file = SESSION / "bench_note.md"
    bench = bench_file.read_text("utf-8").strip() if bench_file.exists() else None
    TEAM.mkdir(parents=True, exist_ok=True)
    (TEAM / "search_proposals.md").write_text(proposals_md(results, check, bench), "utf-8")
    print(df[["variant", "dev_score", "dev_score_ml", "user dev hit@1", "user holdout hit@1", "wiki dev MRR",
              "descriptors all hit@1"]].head(60).to_string(index=False))
    print(f"S1 {best(results, 'mpnet')}; written {TEAM / 'search_proposals.md'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("ml-phrases")
    r = sub.add_parser("run")
    r.add_argument("--models", default=",".join(MODELS))
    r.add_argument("--units", default=",".join(UNITS))
    r.add_argument("--no-rebuild", action="store_true")
    sub.add_parser("report")
    c = sub.add_parser("check-api")
    c.add_argument("--fusion", choices=["sum", "norm", "rrf"], default="norm")
    c.add_argument("--weight", type=float, default=0.3)
    c.add_argument("--k", type=int, default=60)
    c.add_argument("--unit", choices=["desc", "bundle"], default="desc")
    args = parser.parse_args()
    if args.action == "ml-phrases":
        print(json.dumps(make_ml_phrases()))
    elif args.action == "run":
        run(models=tuple(args.models.split(",")), units=tuple(args.units.split(",")), rebuild=not args.no_rebuild)
        write_report()
    elif args.action == "report":
        write_report()
    else:
        check_api(args.fusion, args.weight, args.k, args.unit)


if __name__ == "__main__":
    main()
