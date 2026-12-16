"""The tag search's scoring on the tag list itself (Lodestar session 26): S1 (normalised fusion per
bundle), a "no match" threshold on its 0-1 scale (TS4), the analyzer (TS14), k and ties (TS15) and
the multilingual model (S2), measured on the retrieval test; nothing live changes.

    python -m bundle_lab.tagsearch_tune negatives                 # the "no match" phrases, once
    python -m bundle_lab.tagsearch_tune run [--models mpnet,pmpnet]   # every variant, emulated
    python -m bundle_lab.tagsearch_tune calibrate                 # the threshold per variant
    python -m bundle_lab.tagsearch_tune api --url <tag search> --name <run>   # a running tag search

How it works. As `search_exp`, but on the tag list (`--sheet`, default the tag search worktree's
`datasets/SPOT_OSM-tag-bundles.csv`) and with the scores kept, so a threshold can be chosen:
- BM25 comes from the lab's Elasticsearch (`spot-bundles-es`), one small index per analyzer
  variant holding only the descriptors' names: `today` (the tag search's analyzer: lowercase,
  asciifolding, snowball, then the word splitter, which then has nothing left to split), `words`
  (the splitter first, on the original case, keeping the original word), and `joined` (`words`
  plus a field of the word pairs and triples written together, so "street light" meets
  "streetlight"; both fields are searched, their scores added);
- the cosine is exact (numpy, the lab's embedding caches), for every descriptor;
- `live` is today's query (BM25 + (1 + cos) / 2 of the 10 nearest descriptors, the 0.5 cut, per
  descriptor, then bundles in rank order); `s1_w<w>` is the normalised fusion per bundle:
  w * (the bundle's best BM25 / the phrase's best BM25) + (1 - w) * (the bundle's best cosine),
  ties broken by the cosine, then the bundle id (TS15: never by the file's order).

Negatives (`retrieval/negatives.jsonl`, git-ignored): the phrases of the prompt logs a judge called
`not_osm` (not a map object: prices, events, ...; `demand.xlsx`) and invented words (a fixed seed,
none of them a dictionary word or a descriptor), split 70/30. A good threshold drops them and keeps
the right first answers. `calibrate` picks, per variant, the highest threshold that keeps every
descriptor's own bundle (floor 0.999) and at least 99% of the right first answers of the dev part,
and reports what it does on held-out.

`api` asks a running tag search (`/search_osm_tag_v2`, limit 10, with the service token of
`SERVICE_TOKEN_SECRET`) for the same phrases and scores its answers the same way, with the
threshold the service applies, so the emulation and the service can be compared.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from .retrieval import TESTSET, canon_imr, descriptor_rows, load_testset, norm, rank_of, split_70_30, summarise, write_testset
from .sheet import bundles, read_sheet, tags_to_imr

ROOT = Path(os.environ.get("SPOT_CHATBOT_DIR") or Path(__file__).resolve().parents[2] / "api" / "tools" / "chat")   # the chat scripts (data/work, spot_api.chat)
WORK = ROOT / "data" / "work" / "bundles"
SESSION = ROOT / "data" / "work" / "session26"
TAG_LIST = Path(os.environ.get("SPOT_TAG_LIST_CSV", Path(os.environ.get("LODESTAR_ROOT", ROOT.parent / "lodestar")) / "kid2-spot-osm-tag-search-api/datasets/SPOT_OSM-tag-bundles.csv"))
NEGATIVES = WORK / "retrieval" / "negatives.jsonl"
TESTSET_ML = WORK / "retrieval" / "testset_ml.jsonl"
DECIDING = ("gold", "gold_hand", "user", "wiki", "gap", "prop")
BM25_SIZE, KNN_DEPTH, DOCS = 200, 100, 10
WEIGHTS = (0.1, 0.2, 0.3, 0.4)

ANALYZERS = {
    "today": {"filter": ["lowercase", "asciifolding", "snowball", "word_delimiter_graph"]},
    "words": {"filter": ["split_words", "lowercase", "asciifolding", "snowball"]},
}
SPLIT_WORDS = {"type": "word_delimiter_graph", "preserve_original": True}
JOINED = {"type": "shingle", "min_shingle_size": 2, "max_shingle_size": 3, "token_separator": "",
          "output_unigrams": False}


def index_body(variant: str) -> dict:
    """Settings and mappings of a names-only index for one analyzer variant."""
    analyzers = {"name_today": {"type": "custom", "tokenizer": "standard", **ANALYZERS["today"]},
                 "name_words": {"type": "custom", "tokenizer": "standard", **ANALYZERS["words"]},
                 "name_joined": {"type": "custom", "tokenizer": "standard",
                                 "filter": ["lowercase", "asciifolding", "joined_words", "snowball"]}}
    props = {"name": {"type": "text", "analyzer": "name_today"}}
    if variant in ("words", "joined"):
        props["name"]["fields"] = {"words": {"type": "text", "analyzer": "name_words"}}
    if variant == "joined":
        props["name"]["fields"]["joined"] = {"type": "text", "analyzer": "name_joined"}
    return {"settings": {"number_of_shards": 1, "number_of_replicas": 0,
                         "analysis": {"filter": {"split_words": SPLIT_WORDS, "joined_words": JOINED},
                                      "analyzer": analyzers}},
            "mappings": {"properties": {**props, "pos": {"type": "integer"}}}}


def query_body(variant: str, phrase: str) -> dict:
    if variant == "today":
        return {"match": {"name": phrase}}
    should = [{"match": {"name.words": phrase}}]
    if variant == "joined":
        should.append({"match": {"name.joined": phrase}})
    return {"bool": {"should": should}}


def _es(method: str, path: str, body=None, ndjson: bool = False):
    from .index import ES_URL
    data = None
    if body is not None:
        data = body.encode() if ndjson else json.dumps(body).encode()
    req = urllib.request.Request(f"{ES_URL}{path}", data=data, method=method,
                                 headers={"Content-Type": "application/x-ndjson" if ndjson else "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def build_names_index(variant: str, names: list[str], tag: str) -> str:
    from .index import es_up
    es_up()
    name = f"s26_{tag}_{variant}"
    try:
        _es("DELETE", f"/{name}")
    except Exception:  # noqa: BLE001 - not there yet
        pass
    _es("PUT", f"/{name}", index_body(variant))
    for start in range(0, len(names), 2000):
        lines = []
        for pos in range(start, min(start + 2000, len(names))):
            lines.append(json.dumps({"index": {"_id": str(pos)}}))
            lines.append(json.dumps({"name": names[pos], "pos": pos}, ensure_ascii=False))
        answer = _es("POST", f"/{name}/_bulk?refresh=true", "\n".join(lines) + "\n", ndjson=True)
        if answer.get("errors"):
            raise RuntimeError(f"bulk errors in {name}")
    return name


def bm25(variant: str, index: str, phrases: list[str], cache: Path) -> dict[str, dict[int, float]]:
    """phrase -> {descriptor position: BM25}, top 200, cached on disk."""
    if cache.exists():
        stored = json.loads(cache.read_text("utf-8"))
        if set(phrases) <= set(stored):
            return {p: {int(k): v for k, v in stored[p].items()} for p in phrases}

    def one(p):
        hits = _es("POST", f"/{index}/_search", {"query": query_body(variant, p), "size": BM25_SIZE, "_source": ["pos"]})
        return p, {h["_source"]["pos"]: h["_score"] for h in hits["hits"]["hits"]}
    with ThreadPoolExecutor(max_workers=8) as pool:
        out = dict(pool.map(one, phrases))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(out, ensure_ascii=False), "utf-8")
    return out


# ----- fusion (pure) ---------------------------------------------------------------------- #

def live_rank(bm: dict[int, float], row: np.ndarray, doc_bundle: list[int], k: int = 10, cut: float = 0.5,
              size: int = DOCS) -> list[tuple[int, float]]:
    """Today's query: BM25 + (1 + cos) / 2 of the k nearest descriptors, the cut, then bundles."""
    k = min(k, len(row))
    knn = np.argpartition(-row, k - 1)[:k]
    scores = dict(bm)
    for i in knn:
        scores[int(i)] = scores.get(int(i), 0.0) + (1 + float(row[i])) / 2
    docs = sorted((i for i, s in scores.items() if s >= cut), key=lambda i: (-scores[i], i))[:size]
    out, seen = [], set()
    for d in docs:
        if doc_bundle[d] not in seen:
            seen.add(doc_bundle[d])
            out.append((doc_bundle[d], scores[d]))
    return out


def s1_rank(bm: dict[int, float], row: np.ndarray, doc_bundle: np.ndarray, n_bundles: int, weight: float,
            size: int = DOCS) -> list[tuple[int, float]]:
    """S1: per bundle, w * best BM25 / the phrase's best + (1 - w) * best cosine; ties by cosine."""
    bc = np.full(n_bundles, -1.0)
    np.maximum.at(bc, doc_bundle, row)
    bb = np.zeros(n_bundles)
    for i, s in bm.items():
        b = doc_bundle[i]
        bb[b] = max(bb[b], s)
    top = bb.max()
    score = (1 - weight) * bc + (weight * bb / top if top > 0 else 0.0)
    order = np.lexsort((np.arange(n_bundles), -bc, -score))[:size]
    return [(int(b), float(score[b])) for b in order]


# ----- data ------------------------------------------------------------------------------- #

def invented_words(n: int, known: set[str], seed: int = 20261128) -> list[str]:
    """Pronounceable words that are no dictionary word and no descriptor (one or two words)."""
    rnd = random.Random(seed)
    onsets = ["b", "bl", "br", "d", "dr", "f", "fl", "g", "gr", "k", "kl", "m", "n", "p", "pl", "r", "s", "sk",
              "st", "t", "tr", "v", "z", "sh", "ch"]
    vowels = ["a", "e", "i", "o", "u", "ai", "ou", "ee"]
    codas = ["", "n", "r", "l", "k", "sk", "nt", "x", "m", "rd"]
    out: list[str] = []
    while len(out) < n:
        words = []
        for _ in range(1 if rnd.random() < 0.7 else 2):
            words.append("".join(rnd.choice(onsets) + rnd.choice(vowels) for _ in range(rnd.randint(1, 3)))
                         + rnd.choice(codas))
        phrase = " ".join(words)
        if all(w not in known for w in words) and phrase not in known and phrase not in out:
            out.append(phrase)
    return out


def dictionary_words() -> set[str]:
    words: set[str] = set()
    for path in ("/usr/share/dict/american-english", "/usr/share/dict/british-english", "/usr/share/dict/ngerman",
                 "/usr/share/dict/words"):
        p = Path(path)
        if p.exists():
            words |= {w.strip().lower() for w in p.read_text("utf-8", errors="ignore").splitlines()}
    return words


def make_negatives(sheet=TAG_LIST, invented: int = 300) -> list[dict]:
    import pandas as pd
    known = dictionary_words() | {norm(d) for b in bundles(read_sheet(sheet)) for d in b.descriptors}
    demand = pd.read_excel(WORK / "demand.xlsx", sheet_name="classified")
    not_osm = sorted({norm(p) for p in demand.loc[demand["class"] == "not_osm", "phrase"].astype(str)} - known)
    words = invented_words(invented, known)
    split = split_70_30(not_osm + words)
    rows = [{"phrase": p, "source": "neg_not_osm", "kind": "none", "split": split[p], "expected_ids": [],
             "expected_imrs": []} for p in not_osm]
    rows += [{"phrase": p, "source": "neg_invented", "kind": "none", "split": split[p], "expected_ids": [],
              "expected_imrs": []} for p in words]
    write_testset(rows, NEGATIVES)
    print(f"{len(not_osm)} not_osm, {len(words)} invented -> {NEGATIVES}")
    return rows


def all_rows(sheet_bundles, with_ml: bool = True) -> list[dict]:
    rows = load_testset(TESTSET) + descriptor_rows(sheet_bundles)
    if with_ml and TESTSET_ML.exists():
        rows += load_testset(TESTSET_ML)
    if NEGATIVES.exists():
        rows += load_testset(NEGATIVES)
    return rows


# ----- the emulation ------------------------------------------------------------------------ #

def run(sheet=TAG_LIST, models=("mpnet", "pmpnet"), variants=("today", "words", "joined"), tag: str = "list") -> dict:
    from .search_exp import vectors

    sheet_bundles = bundles(read_sheet(sheet))
    names = [d.strip().lower() for b in sheet_bundles for d in b.descriptors]
    doc_bundle = np.array([bi for bi, b in enumerate(sheet_bundles) for _ in b.descriptors])
    info = [(b.id, canon_imr(tags_to_imr(b.tags))) for b in sheet_bundles]
    rows = all_rows(sheet_bundles)
    phrases = sorted({norm(r["phrase"]) for r in rows})
    lists = {}
    for v in variants:
        index = build_names_index(v, names, tag)
        lists[v] = bm25(v, index, phrases, SESSION / "bm25" / f"{tag}_{v}.json")
    out = {"sheet": str(sheet), "bundles": len(sheet_bundles), "descriptors": len(names), "variants": {}}
    top1 = {}
    for model in models:
        dv = vectors(model, names)
        qv = vectors(model, phrases)
        sims = qv @ dv.T
        ppos = {p: i for i, p in enumerate(phrases)}
        configs = [("live", "today", None)] + [(f"s1_w{w}", v, w) for v in variants for w in WEIGHTS]
        for fusion, v, w in configs:
            key = f"{model}/{v}/{fusion}"
            ranked = {}
            for p in phrases:
                row = sims[ppos[p]]
                ranked[p] = (live_rank(lists[v][p], row, doc_bundle) if w is None
                             else s1_rank(lists[v][p], row, doc_bundle, len(sheet_bundles), w))
            ranks = [rank_of(r, [info[b] for b, _ in ranked[norm(r["phrase"])]]) for r in rows]
            out["variants"][key] = {"scores": summarise(rows, ranks),
                                    "dev_score": round(sum(1 / k for r, k in zip(rows, ranks)
                                                           if k and r["split"] == "dev" and r["source"] in DECIDING), 2)}
            top1[key] = [[r["source"], r["split"], r["phrase"], k,
                          ranked[norm(r["phrase"])][0][1] if ranked[norm(r["phrase"])] else None,
                          info[ranked[norm(r["phrase"])][0][0]][0] if ranked[norm(r["phrase"])] else ""]
                         for r, k in zip(rows, ranks)]
        print(f"{model}: {len(configs)} variants")
    SESSION.mkdir(parents=True, exist_ok=True)
    (SESSION / f"tune_{tag}.json").write_text(json.dumps(out, indent=1), "utf-8")
    (SESSION / f"tune_{tag}_top1.json").write_text(json.dumps(top1, ensure_ascii=False), "utf-8")
    return out


# ----- the threshold ------------------------------------------------------------------------ #

def sweep(top1: list[list], split: str, t: float) -> dict:
    """What a threshold t does on one part: right first answers kept, descriptors kept, negatives
    and wrong first answers dropped."""
    def part(r):
        return r[1] == split or (split == "all" and r[1] != "all")
    right = [r for r in top1 if r[0] in DECIDING and part(r) and r[3] == 1]
    wrong = [r for r in top1 if r[0] in DECIDING and part(r) and r[3] != 1 and r[4] is not None]
    desc = [r for r in top1 if r[0] == "descriptors"]
    neg = [r for r in top1 if r[0].startswith("neg_") and part(r)]
    ml = [r for r in top1 if r[0] in ("user_ml", "wiki_ml") and part(r)]
    keep = lambda r: r[4] is not None and r[4] >= t  # noqa: E731
    share = lambda xs, f: round(sum(map(f, xs)) / len(xs), 4) if xs else None  # noqa: E731
    return {"t": round(t, 3), "right_kept": share(right, keep), "descriptors_kept": share(desc, lambda r: r[3] == 1 and keep(r)),
            "negatives_dropped": share(neg, lambda r: not keep(r)),
            "not_osm_dropped": share([r for r in neg if r[0] == "neg_not_osm"], lambda r: not keep(r)),
            "invented_dropped": share([r for r in neg if r[0] == "neg_invented"], lambda r: not keep(r)),
            "wrong_dropped": share(wrong, lambda r: not keep(r)),
            "ml_right_kept": share([r for r in ml if r[3] == 1], keep),
            "ml_wrong_dropped": share([r for r in ml if r[3] != 1], lambda r: not keep(r)),
            "n": {"right": len(right), "wrong": len(wrong), "neg": len(neg), "desc": len(desc)}}


def choose(top1: list[list], floor: float = 0.999, keep_right: float = 0.99, lo: float = 0.0, hi: float = 1.5,
           step: float = 0.005) -> dict:
    best = None
    for i in range(int(round((hi - lo) / step)) + 1):
        t = round(lo + i * step, 6)
        dev = sweep(top1, "dev", t)
        if (dev["descriptors_kept"] or 0) >= floor and (dev["right_kept"] or 0) >= keep_right:
            best = t
    if best is None:
        return {"t": None}
    return {"t": round(best, 3), "dev": sweep(top1, "dev", best), "holdout": sweep(top1, "holdout", best)}


def calibrate(tag: str = "list", keys: list[str] | None = None) -> dict:
    top1 = json.loads((SESSION / f"tune_{tag}_top1.json").read_text("utf-8"))
    out = {}
    for key in keys or [k for k in top1 if "/s1_w" in k]:
        out[key] = {f"keep{int(k * 100)}": choose(top1[key], keep_right=k) for k in (0.99, 0.98, 0.95)}
    (SESSION / f"calibrate_{tag}.json").write_text(json.dumps(out, indent=1), "utf-8")
    return out


# ----- a running tag search ------------------------------------------------------------------ #

def api(url: str, name: str, sheet=TAG_LIST, workers: int = 4) -> dict:
    import os
    import sys
    sys.path.insert(0, str(ROOT))
    import _path  # noqa: F401  (the chat scripts' own: puts api/ on the import path)
    from spot_api.common import service_auth

    os.environ.setdefault("SERVICE_TOKEN_SECRET", "lodestar-local-only")
    sheet_bundles = bundles(read_sheet(sheet))
    info = {b.id: canon_imr(tags_to_imr(b.tags)) for b in sheet_bundles}
    rows = all_rows(sheet_bundles)
    phrases = sorted({norm(r["phrase"]) for r in rows})

    def one(p):
        q = urllib.parse.urlencode({"word": p, "limit": DOCS})
        req = urllib.request.Request(f"{url}?{q}", headers=service_auth.auth_header("monitor"))
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    hits = json.load(r)
                break
            except Exception:  # noqa: BLE001 - a lone failure is asked again
                if attempt == 2:
                    raise
        out, seen = [], set()
        for h in hits:
            if h["cluster_id"] not in seen:
                seen.add(h["cluster_id"])
                out.append((h["cluster_id"], canon_imr(h["imr"]), h["score"]))
        return p, out
    with ThreadPoolExecutor(max_workers=workers) as pool:
        got = dict(pool.map(one, phrases))
    ranks = [rank_of(r, [(b, i) for b, i, _ in got[norm(r["phrase"])]]) for r in rows]
    top1 = [[r["source"], r["split"], r["phrase"], k, got[norm(r["phrase"])][0][2] if got[norm(r["phrase"])] else None,
             got[norm(r["phrase"])][0][0] if got[norm(r["phrase"])] else ""] for r, k in zip(rows, ranks)]
    empty = defaultdict(lambda: [0, 0])
    for r in rows:
        empty[r["source"]][0] += not got[norm(r["phrase"])]
        empty[r["source"]][1] += 1
    out = {"url": url, "scores": summarise(rows, ranks), "empty": {k: v for k, v in empty.items()},
           "dev_score": round(sum(1 / k for r, k in zip(rows, ranks) if k and r["split"] == "dev" and r["source"] in DECIDING), 2)}
    SESSION.mkdir(parents=True, exist_ok=True)
    (SESSION / f"api_{name}.json").write_text(json.dumps(out, indent=1), "utf-8")
    (SESSION / f"api_{name}_top1.json").write_text(json.dumps(top1, ensure_ascii=False), "utf-8")
    return out


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m bundle_lab.tagsearch_tune")
    sub = p.add_subparsers(dest="action", required=True)
    sub.add_parser("negatives")
    r = sub.add_parser("run")
    r.add_argument("--sheet", default=str(TAG_LIST))
    r.add_argument("--models", default="mpnet,pmpnet")
    r.add_argument("--variants", default="today,words,joined")
    r.add_argument("--tag", default="list")
    c = sub.add_parser("calibrate")
    c.add_argument("--tag", default="list")
    a = sub.add_parser("api")
    a.add_argument("--url", required=True)
    a.add_argument("--name", required=True)
    a.add_argument("--sheet", default=str(TAG_LIST))
    args = p.parse_args()
    if args.action == "negatives":
        make_negatives()
    elif args.action == "run":
        out = run(args.sheet, tuple(args.models.split(",")), tuple(args.variants.split(",")), args.tag)
        for k, v in out["variants"].items():
            s = v["scores"]
            print(k, v["dev_score"], *(f"{x}={s.get(x, {}).get('hit@1')}" for x in
                                        ("user/dev", "user/holdout", "wiki/dev", "gap/dev", "prop/dev", "descriptors/all", "user_ml/dev")))
    elif args.action == "calibrate":
        print(json.dumps(calibrate(args.tag), indent=1)[:6000])
    else:
        out = api(args.url, args.name, args.sheet)
        print(json.dumps({k: v for k, v in out.items() if k != "scores"}, indent=1))
        for k in ("user/dev", "user/holdout", "wiki/dev", "wiki/holdout", "gap/dev", "prop/dev", "gold/dev", "descriptors/all"):
            print(k, out["scores"].get(k))


if __name__ == "__main__":
    main()
