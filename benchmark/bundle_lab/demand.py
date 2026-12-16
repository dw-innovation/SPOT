"""What users ask for: object and attribute phrases from the prompt logs, run through the local tag search.

    python -m bundle_lab.demand extract [--model GPT-oss-120b] [--limit N]   # phrases per distinct prompt (hub)
    python -m bundle_lab.demand search                                     # count, embed, local tag search
    python -m bundle_lab.demand judge [--model GPT-5-mini] [--min-prompts 2]  # classify frequent phrases (hub)
    python -m bundle_lab.demand write                                      # demand.xlsx, retrieval test, summary
    python -m bundle_lab.demand sample [--n 100]                           # rows for the hand check

Input: the prompt logs in `docs/results/prompt_logs/` (`prompts_tagged.parquet`, all prompts, and
`coding/coded.parquet`, the coded sample), git-ignored. Prompts are taken once per distinct
normalised text, the coded WRONG_TAG / OSM_ATTRIBUTE / VISUAL_APPEARANCE / NAME_SCRIPT /
IMAGE_GEOLOCATION prompts first, then the rest of the coded sample, then everything else, so a hub
shut-off loses the least useful part. Prompt texts go only to the LLM hub; everything written
goes to `data/work/` (git-ignored), and results are appended as they come, so a run can resume.

Steps:
- `extract`: a cheap text model reads batches of numbered prompts and returns, with structured
  output, the objects (kinds of map features), attributes (properties of an object) and proper
  names each one asks for, with a short generic English form (translated when needed) and the
  prompt's language. Places, streets and people are left out.
- `search`: English forms are normalised (`norm_phrase`) and counted per distinct prompt; each
  phrase goes through the local tag search (`bundle_lab.index`, the base sheet) with the search's
  own hybrid query.
- `judge`: for each phrase asked in at least `--min-prompts` distinct prompts, a stronger model
  sees the phrase and the search's top 10 bundles and answers: can an OSM tag hold it, is it an
  attribute, which candidate (if any) is a correct bundle, and which key=value it means.
  `classify` turns that into hit / wrong / missing / attribute / not_osm (a tag the judge names
  that some bundle of the sheet holds counts as "wrong", the right bundle exists but did not win).
- `write`: `data/work/bundles/demand.xlsx`, the labelled phrases as retrieval-test source
  `user` (split 70/30 with `retrieval.split_70_30`), and `data/work/session2/summary.json`.

Hub tokens are counted from each response's `usage` and priced with `hub_usage.PRICES`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import threading
import time
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import hub_usage
from .retrieval import TESTSET, canon_imr, load_testset, split_70_30, write_testset
from .sheet import bundles, read_sheet, tags_to_imr

ROOT = Path(os.environ.get("SPOT_CHATBOT_DIR") or Path(__file__).resolve().parents[2] / "api" / "tools" / "chat")   # the chat scripts (data/work, spot_api.chat)
LOGS = ROOT / "docs" / "results" / "prompt_logs"
WORK = ROOT / "data" / "work"
OUT = WORK / "session2"
BASE_SHEET = WORK / "bundles" / "base.xlsx"
DEMAND_XLSX = WORK / "bundles" / "demand.xlsx"
PRIORITY_CODES = ("WRONG_TAG", "OSM_ATTRIBUTE", "VISUAL_APPEARANCE", "NAME_SCRIPT", "IMAGE_GEOLOCATION")
CLASSES = ("hit", "wrong", "missing", "attribute", "not_osm")
MAX_PROMPT_CHARS = 700

_write_lock = threading.Lock()


# ----- phrases ---------------------------------------------------------------- #

_ARTICLE = re.compile(r"^(a|an|the|some|any)\s+")
_EDGE = re.compile(r"^[\W_]+|[\W_]+$")


def norm_phrase(text) -> str:
    """Lowercase, NFKC, collapsed spaces, no leading article, no punctuation at the ends."""
    text = unicodedata.normalize("NFKC", str(text)).lower().replace("’", "'")
    text = " ".join(text.split())
    text = _EDGE.sub("", text)
    text = _ARTICLE.sub("", text)
    return " ".join(text.split())


def prompt_id(norm_text: str) -> str:
    return hashlib.sha1(norm_text.encode("utf-8")).hexdigest()[:12]


def ordered_prompts() -> list[dict]:
    """Distinct prompts (by the logs' `norm`), most useful first: priority codes, other coded, the rest."""
    import pandas as pd

    full = pd.read_parquet(LOGS / "prompts_tagged.parquet")
    full = full[full["norm"].notna() & (full["norm"].str.strip() != "")]
    users = full.groupby("norm")["user"].agg(lambda s: sorted({u for u in s if isinstance(u, str)}))
    first = full.sort_values("timestamp").drop_duplicates("norm")
    coded = pd.read_parquet(LOGS / "coding" / "coded.parquet")
    codes = dict(zip(coded["norm"], coded["codes"].fillna("")))

    def tier(norm_text: str) -> int:
        c = codes.get(norm_text)
        if c is None:
            return 2
        return 0 if any(p in c.split(";") for p in PRIORITY_CODES) else 1

    rows = [{"pid": prompt_id(n), "norm": n, "text": str(t)[:MAX_PROMPT_CHARS], "tier": tier(n),
             "codes": codes.get(n, ""), "users": len(users.get(n, [])), "user_ids": users.get(n, [])}
            for n, t in zip(first["norm"], first["inputSentence"].fillna(first["norm"]))]
    rows.sort(key=lambda r: (r["tier"], r["pid"]))
    return rows


# ----- hub -------------------------------------------------------------------- #

def client():
    from openai import OpenAI
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    return OpenAI(api_key=os.getenv("LLM_API_KEY") or "missing", base_url=os.getenv("LLM_BASE_URL") or None,
                  timeout=180, max_retries=2)


def call(cli, model: str, system: str, user: str, schema: dict, reasoning: str | None) -> tuple[dict, dict]:
    """One structured-output call; returns (parsed JSON, usage dict). Retries on hub errors."""
    kwargs = {"extra_body": {"cache": {"no-cache": True}}}
    if reasoning:
        kwargs["reasoning_effort"] = reasoning
    delay = 10
    for attempt in range(6):
        try:
            response = cli.chat.completions.create(
                model=model, messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                response_format={"type": "json_schema", "json_schema": {"name": "out", "strict": True, "schema": schema}},
                **kwargs)
            u = response.usage
            usage = {"model": model, "prompt_tokens": u.prompt_tokens or 0, "completion_tokens": u.completion_tokens or 0}
            return json.loads(response.choices[0].message.content), usage
        except Exception as error:   # noqa: BLE001 - hub errors vary; the last one is raised
            if attempt == 5:
                raise
            print(f"  hub error ({type(error).__name__}: {str(error)[:120]}), retry in {delay} s")
            time.sleep(delay)
            delay = min(delay * 2, 300)
    raise RuntimeError("unreachable")


def records(data, key: str) -> list[dict]:
    """The list of per-item answers, also when a model drops the outer object; malformed items are skipped."""
    items = data.get(key, []) if isinstance(data, dict) else data if isinstance(data, list) else []
    return [r for r in items if isinstance(r, dict) and isinstance(r.get("n"), int)]


def append(path: Path, row: dict) -> None:
    with _write_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def spend(path: Path) -> dict:
    """Calls, tokens and USD at list prices, per model, from a usage log."""
    out: dict = defaultdict(lambda: defaultdict(float))
    for row in read_jsonl(path):
        u = out[row["model"]]
        u["calls"] += 1
        u["prompt_tokens"] += row["prompt_tokens"]
        u["completion_tokens"] += row["completion_tokens"]
    total = 0.0
    result = {}
    for model, u in out.items():
        p = hub_usage.price(model)
        usd = (u["prompt_tokens"] * p[0] + u["completion_tokens"] * p[1]) / 1e6 if p else None
        total += usd or 0
        result[model] = {k: int(v) for k, v in u.items()} | {"usd": round(usd, 4) if p else None}
    return {"models": result, "usd": round(total, 4)}


# ----- extract ------------------------------------------------------------------ #

EXTRACT_SYSTEM = """You read requests that people typed into SPOT, a tool that finds places in OpenStreetMap \
from a description. For each numbered request, list what the person wants to find or describes:
- "object": a kind of physical feature, place, facility or thing (e.g. pharmacy, water tower, bus stop, \
church, playground, parked car, graffiti). Use the generic kind, never a proper name.
- "attribute": a property asked of an object (e.g. opening hours, phone number, wheelchair accessible, \
red roof, number of floors, height, made of wood, cuisine, operator, open now).
- "name": a proper name of a brand, chain, shop, building or landmark.
Never list cities, regions, countries, streets, addresses, coordinates, or names of people; skip them. Skip \
distances, directions, counts and words about the tool itself.
For each item give "text" as written (lowercase, original language) and "en": a short generic English phrase, \
singular, lowercase, as one would type it into a map search (translated when needed; for attributes, the \
property itself without numbers, e.g. "3 floors" -> "number of floors", "red roof" -> "red roof"). \
Give "lang", the ISO 639-1 code of the request's language ("en", "de", ...). A request that asks for no \
map feature gets an empty list. Answer for every number."""

EXTRACT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["requests"],
    "properties": {"requests": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["n", "lang", "items"],
        "properties": {
            "n": {"type": "integer"},
            "lang": {"type": "string"},
            "items": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["text", "en", "type"],
                "properties": {"text": {"type": "string"}, "en": {"type": "string"},
                               "type": {"type": "string", "enum": ["object", "attribute", "name"]}}}}}}}}}


def extract(model: str, batch: int, workers: int, limit: int | None, reasoning: str | None) -> None:
    path, usage_path = OUT / "extract.jsonl", OUT / "usage_extract.jsonl"
    done = {r["pid"] for r in read_jsonl(path)}
    todo = [p for p in ordered_prompts() if p["pid"] not in done]
    if limit is not None:
        todo = todo[:limit]
    print(f"{len(done)} prompts done, {len(todo)} to do, model {model}, {batch} per call")
    cli = client()
    batches = [todo[i:i + batch] for i in range(0, len(todo), batch)]
    counter = {"n": 0}

    def work(chunk: list[dict]) -> None:
        text = "\n".join(f"{i}. {p['text'].replace(chr(10), ' ')}" for i, p in enumerate(chunk, 1))
        try:
            data, usage = call(cli, model, EXTRACT_SYSTEM, text, EXTRACT_SCHEMA, reasoning)
        except Exception as error:   # noqa: BLE001
            print(f"  batch failed for good: {str(error)[:200]}")
            return
        append(usage_path, usage | {"step": "extract", "prompts": len(chunk)})
        by_n = {r.get("n"): r for r in records(data, "requests")}
        for i, p in enumerate(chunk, 1):
            r = by_n.get(i)
            if r is None:
                continue   # left for a rerun
            items = [x for x in r.get("items") or [] if isinstance(x, dict) and x.get("en")]
            append(path, {"pid": p["pid"], "tier": p["tier"], "lang": str(r.get("lang", "")), "items": items,
                          "model": model})
        counter["n"] += 1
        if counter["n"] % 20 == 0:
            print(f"  {counter['n']}/{len(batches)} calls, {spend(usage_path)['usd']} USD so far")

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(work, batches))
    print(f"extract: {len(read_jsonl(path))} prompts in {path}; spend {json.dumps(spend(usage_path))}")


# ----- search -------------------------------------------------------------------- #

def phrase_table() -> dict[str, dict]:
    """norm(en) -> counts over distinct prompts, by type and language, with the original forms."""
    prompts = {p["pid"]: p for p in ordered_prompts()}
    table: dict[str, dict] = {}
    for row in read_jsonl(OUT / "extract.jsonl"):
        p = prompts.get(row["pid"])
        if p is None:
            continue
        lang = (row.get("lang") or "").lower()[:2] or "?"
        seen = set()
        for item in row.get("items", []):
            key = norm_phrase(item.get("en", ""))
            if not key or (key, item.get("type")) in seen:
                continue
            seen.add((key, item.get("type")))
            t = table.setdefault(key, {"phrase": key, "prompts": 0, "types": Counter(), "langs": Counter(),
                                       "codes": Counter(), "users": set(), "originals": Counter(), "tiers": Counter()})
            t["prompts"] += 1
            t["types"][item.get("type", "?")] += 1
            t["langs"][lang] += 1
            t["tiers"][p["tier"]] += 1
            t["users"].update(p["user_ids"])
            for c in filter(None, p["codes"].split(";")):
                t["codes"][c] += 1
            if lang != "en":
                t["originals"][norm_phrase(item.get("text", ""))] += 1
    return table


def search_all(phrases: list[str], index_name: str = "base") -> dict[str, list[tuple[str, str, float]]]:
    """phrase -> [(bundle id, canonical IMR, score)] in rank order, from the local index."""
    import numpy as np
    from . import index as lab_index
    from .retrieval import CONFIDENCE, es_search

    lab_index.es_up()
    try:
        with __import__("urllib.request").request.urlopen(f"{lab_index.ES_URL}/{index_name}/_count", timeout=10):
            pass
    except Exception:
        print(f"building the local index {index_name} from {BASE_SHEET}")
        lab_index.build(str(BASE_SHEET), index_name)
    lab_index.embed(phrases)
    keys = json.loads((WORK / "bundles" / "emb" / "keys.json").read_text("utf-8"))
    vectors = np.load(WORK / "bundles" / "emb" / "vectors.npy")
    position = {k: i for i, k in enumerate(keys)}

    def one(p):
        out, seen = [], set()
        for h in es_search(index_name, p, vectors[position[p]].tolist(), lab_index.ES_URL):
            src = h["_source"]
            if h.get("_score", 0) < CONFIDENCE or src["cluster_id"] in seen:
                continue
            seen.add(src["cluster_id"])
            out.append((src["cluster_id"], canon_imr(src["imr"]), round(float(h["_score"]), 3)))
        return p, out

    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(pool.map(one, phrases))


def do_search() -> None:
    table = phrase_table()
    phrases = sorted(table)
    print(f"{len(phrases)} distinct phrases from {len(read_jsonl(OUT / 'extract.jsonl'))} prompts; searching")
    results = search_all(phrases)
    with open(OUT / "phrases.jsonl", "w", encoding="utf-8") as f:
        for p in sorted(phrases, key=lambda k: -table[k]["prompts"]):
            t = table[p]
            f.write(json.dumps({
                "phrase": p, "prompts": t["prompts"], "users": len(t["users"]),
                "type": t["types"].most_common(1)[0][0], "types": dict(t["types"]),
                "langs": dict(t["langs"]), "codes": dict(t["codes"]), "tiers": {str(k): v for k, v in t["tiers"].items()},
                "originals": [o for o, _ in t["originals"].most_common(5)],
                "ranked": results.get(p, [])}, ensure_ascii=False) + "\n")
    print(f"wrote {OUT / 'phrases.jsonl'}")


# ----- judge --------------------------------------------------------------------- #

JUDGE_SYSTEM = """You check SPOT's tag search. SPOT maps a phrase that a user asked for to an OpenStreetMap \
tag bundle (a set of tags with descriptor words). For each numbered phrase you see the search's ranked \
candidate bundles (descriptors, then tags). Answer per phrase:
- "osm": true if some OpenStreetMap tag (an object's main tag, or a property key such as opening_hours, \
phone, wheelchair, roof:colour) can hold what the phrase means; false for things OSM does not map \
(people, cars, shadows, events, ratings, prices, views, weather, temporary things).
- "attribute": true if the phrase is a property of an object (opening hours, colour, material, height, \
accessibility, operator, cuisine, ...) rather than a kind of object.
- "correct": the number of the first candidate whose tags would find what the user means (a bundle that is \
broader but still contains it counts, e.g. "oak tree" -> a tree bundle); 0 if no candidate fits.
- "tag": the single OpenStreetMap key=value that best holds the phrase (key=* for a property key), "" if none.
Judge by the tags, not only the descriptor words."""

JUDGE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["phrases"],
    "properties": {"phrases": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["n", "osm", "attribute", "correct", "tag"],
        "properties": {"n": {"type": "integer"}, "osm": {"type": "boolean"}, "attribute": {"type": "boolean"},
                       "correct": {"type": "integer"}, "tag": {"type": "string"}}}}}}


def sheet_info(sheet=BASE_SHEET) -> tuple[dict, dict]:
    """bundle id -> (descriptors, tags, kind); "key=value" and "key=*" -> bundle ids."""
    info, tag_index = {}, defaultdict(list)
    for b in bundles(read_sheet(sheet)):
        info[b.id] = {"descriptors": list(b.descriptors), "tags": b.tags, "kind": b.kind,
                      "imr": canon_imr(tags_to_imr(b.tags))}
        for t in tag_pairs(b.tags):
            if b.id not in tag_index[t]:
                tag_index[t].append(b.id)
    return info, tag_index


def tag_pairs(tags: str) -> set[str]:
    """Every key=value of a bundle's tags; property placeholders become key=*."""
    out = set()

    def walk(node):
        if isinstance(node, list):
            for n in node:
                walk(n)
        elif isinstance(node, dict):
            if "key" in node:
                v = node["value"]
                out.add(f"{node['key']}=*" if v.startswith("***") else f"{node['key']}={v}")
            for k in ("or", "and"):
                if k in node:
                    walk(node[k])

    walk(tags_to_imr(tags))
    return out


def norm_tag(tag: str) -> str:
    tag = tag.strip().strip('"\'`').replace(" = ", "=").replace(" ", "_") if tag else ""
    if "=" not in tag:
        return f"{tag}=*" if tag else ""
    k, v = tag.split("=", 1)
    return f"{k.strip().lower()}={v.strip() or '*'}"


def classify(judged: dict, ranked: list, tag_index: dict) -> tuple[str, list[str], int]:
    """(class, ids of the right bundle(s), rank of the right bundle or 0) from the judge's answer."""
    tag = norm_tag(judged.get("tag", ""))
    correct = int(judged.get("correct") or 0)
    by_tag = list(tag_index.get(tag, [])) if tag else []
    if not by_tag and tag and not tag.endswith("=*"):
        by_tag = list(tag_index.get(tag.split("=")[0] + "=*", [])) if judged.get("attribute") else []
    if 1 <= correct <= len(ranked):
        right = [ranked[correct - 1][0]]
    else:
        right = by_tag
    rank = next((i for i, r in enumerate(ranked, 1) if r[0] in right), 0)
    if not judged.get("osm"):
        return "not_osm", [], 0
    if judged.get("attribute"):
        return "attribute", right, rank
    if rank == 1:
        return "hit", right, 1
    if right:
        return "wrong", right, rank
    return "missing", [], 0


def candidate_text(ranked: list, info: dict, n: int = 10) -> str:
    lines = []
    for i, (bid, _imr, _score) in enumerate(ranked[:n], 1):
        b = info.get(bid, {})
        lines.append(f"   {i}) {' | '.join(b.get('descriptors', [])[:6])}  ->  {b.get('tags', '')}")
    return "\n".join(lines) or "   (no candidates)"


def judge(model: str, min_prompts: int, batch: int, workers: int, reasoning: str | None, limit: int | None) -> None:
    path, usage_path = OUT / "judge.jsonl", OUT / "usage_judge.jsonl"
    done = {r["phrase"] for r in read_jsonl(path)}
    rows = [r for r in read_jsonl(OUT / "phrases.jsonl")
            if r["prompts"] >= min_prompts and r["type"] != "name" and r["phrase"] not in done]
    if limit is not None:
        rows = rows[:limit]
    info, _ = sheet_info()
    print(f"{len(done)} phrases judged, {len(rows)} to do, model {model}")
    cli = client()
    batches = [rows[i:i + batch] for i in range(0, len(rows), batch)]

    def work(chunk):
        text = "\n\n".join(f"{i}. \"{r['phrase']}\" (asked as {r['type']})\n{candidate_text(r['ranked'], info)}"
                           for i, r in enumerate(chunk, 1))
        try:
            data, usage = call(cli, model, JUDGE_SYSTEM, text, JUDGE_SCHEMA, reasoning)
        except Exception as error:   # noqa: BLE001
            print(f"  batch failed for good: {str(error)[:200]}")
            return
        append(usage_path, usage | {"step": "judge", "phrases": len(chunk)})
        by_n = {r.get("n"): r for r in records(data, "phrases")}
        for i, r in enumerate(chunk, 1):
            a = by_n.get(i)
            if a is not None and all(k in a for k in ("osm", "attribute", "correct", "tag")):
                append(path, {"phrase": r["phrase"], "model": model, "osm": bool(a["osm"]),
                              "attribute": bool(a["attribute"]), "correct": int(a["correct"] or 0),
                              "tag": str(a["tag"] or "")})

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(work, batches))
    print(f"judge: {len(read_jsonl(path))} phrases in {path}; spend {json.dumps(spend(usage_path))}")


# ----- write --------------------------------------------------------------------- #

def labelled() -> list[dict]:
    info, tag_index = sheet_info()
    phrases = {r["phrase"]: r for r in read_jsonl(OUT / "phrases.jsonl")}
    out = []
    for j in read_jsonl(OUT / "judge.jsonl"):
        r = phrases.get(j["phrase"])
        if r is None:
            continue
        cls, right, rank = classify(j, r["ranked"], tag_index)
        top = r["ranked"][0] if r["ranked"] else None
        total = sum(r["langs"].values()) or 1
        out.append({
            "phrase": r["phrase"], "prompts": r["prompts"], "users": r["users"], "type": r["type"],
            "non_en_share": round(1 - r["langs"].get("en", 0) / total, 3),
            "langs": ", ".join(f"{k} {v}" for k, v in sorted(r["langs"].items(), key=lambda x: -x[1])[:5]),
            "class": cls, "right_rank": rank, "judge_tag": norm_tag(j.get("tag", "")),
            "right_ids": right, "right_bundle": " | ".join(info[right[0]]["descriptors"][:4]) if right else "",
            "right_kind": info[right[0]]["kind"] if right else "",
            "best_bundle": " | ".join(info.get(top[0], {}).get("descriptors", [])[:4]) if top else "",
            "best_tags": info.get(top[0], {}).get("tags", "") if top else "",
            "best_id": top[0] if top else "", "score": top[2] if top else 0.0,
            "originals": ", ".join(r.get("originals", [])),
            "codes": ", ".join(f"{k} {v}" for k, v in sorted(r["codes"].items(), key=lambda x: -x[1])[:4]),
        })
    return out


def user_testset_rows(rows: list[dict], info: dict) -> list[dict]:
    """Labelled phrases with a right bundle -> retrieval-test rows (source user, split 70/30)."""
    usable = [r for r in rows if r["right_ids"] and r["class"] in ("hit", "wrong", "attribute")]
    split = split_70_30([r["phrase"] for r in usable])
    out = []
    for r in usable:
        kind = "prop" if r["class"] == "attribute" else "core"
        out.append({"phrase": r["phrase"], "source": "user", "kind": kind, "split": split[r["phrase"]],
                    "prompts": r["prompts"], "class": r["class"], "expected_ids": r["right_ids"],
                    "expected_imrs": sorted({info[i]["imr"] for i in r["right_ids"]})})
    return out


def write() -> None:
    import pandas as pd

    rows = labelled()
    info, _ = sheet_info()
    all_phrases = read_jsonl(OUT / "phrases.jsonl")
    df = pd.DataFrame(rows).sort_values("prompts", ascending=False)
    allp = pd.DataFrame([{"phrase": r["phrase"], "prompts": r["prompts"], "users": r["users"], "type": r["type"],
                          "langs": json.dumps(r["langs"]), "top_bundle": " | ".join(
                              info.get(r["ranked"][0][0], {}).get("descriptors", [])[:4]) if r["ranked"] else "",
                          "score": r["ranked"][0][2] if r["ranked"] else 0.0} for r in all_phrases])
    counts = Counter(r["class"] for r in rows)
    weighted = Counter()
    for r in rows:
        weighted[r["class"]] += r["prompts"]
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    def clean(frame):
        return frame.apply(lambda col: col.map(lambda v: ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v))

    df, allp = clean(df), clean(allp)
    DEMAND_XLSX.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(DEMAND_XLSX) as xl:
        df.drop(columns=["right_ids"]).to_excel(xl, sheet_name="classified", index=False)
        allp.to_excel(xl, sheet_name="all_phrases", index=False)
        pd.DataFrame([{"class": c, "phrases": counts[c], "prompt_mentions": weighted[c]} for c in CLASSES]).to_excel(
            xl, sheet_name="summary", index=False)
    test_rows = user_testset_rows(rows, info)
    kept = [r for r in load_testset(TESTSET) if r["source"] != "user"] if TESTSET.exists() else []
    write_testset(kept + test_rows, TESTSET)
    extracted = read_jsonl(OUT / "extract.jsonl")
    summary = {
        "prompts_extracted": len(extracted),
        "prompts_with_items": sum(bool(r["items"]) for r in extracted),
        "phrases": len(all_phrases),
        "phrases_by_type": dict(Counter(r["type"] for r in all_phrases)),
        "classified": len(rows), "per_class": {c: counts[c] for c in CLASSES},
        "per_class_prompt_mentions": {c: weighted[c] for c in CLASSES},
        "user_testset": dict(Counter((r["kind"], r["split"]) for r in test_rows).items()).__repr__(),
        "spend_extract": spend(OUT / "usage_extract.jsonl"), "spend_judge": spend(OUT / "usage_judge.jsonl"),
    }
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), "utf-8")
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    print(f"wrote {DEMAND_XLSX} and {len(test_rows)} user rows into {TESTSET}")


def sample(n: int, seed: int = 20261126) -> None:
    """A seeded random sample of classified phrases with the candidates, for the hand check."""
    info, _ = sheet_info()
    phrases = {r["phrase"]: r for r in read_jsonl(OUT / "phrases.jsonl")}
    rows = labelled()
    picked = random.Random(seed).sample(rows, min(n, len(rows)))
    path = OUT / "hand_check.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        for r in picked:
            f.write(json.dumps({"phrase": r["phrase"], "type": r["type"], "class": r["class"],
                                "judge_tag": r["judge_tag"], "right_rank": r["right_rank"],
                                "candidates": candidate_text(phrases[r["phrase"]]["ranked"], info, 5),
                                "hand": ""}, ensure_ascii=False) + "\n")
    print(f"wrote {len(picked)} rows to {path}; fill in `hand` and run `agreement`")


def agreement() -> None:
    rows = read_jsonl(OUT / "hand_check.jsonl")
    checked = [r for r in rows if r.get("hand")]
    agree = sum(r["hand"] == r["class"] for r in checked)
    confusion = Counter((r["class"], r["hand"]) for r in checked if r["hand"] != r["class"])
    result = {"checked": len(checked), "agree": agree, "agreement": round(agree / max(len(checked), 1), 3),
              "disagreements (model, hand)": {f"{a} -> {b}": c for (a, b), c in confusion.most_common()}}
    (OUT / "hand_check_result.json").write_text(json.dumps(result, indent=1), "utf-8")
    print(json.dumps(result, indent=1))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    e = sub.add_parser("extract")
    e.add_argument("--model", default="GPT-oss-120b")
    e.add_argument("--batch", type=int, default=20)
    e.add_argument("--workers", type=int, default=6)
    e.add_argument("--reasoning", default="low")
    e.add_argument("--limit", type=int)
    sub.add_parser("search")
    j = sub.add_parser("judge")
    j.add_argument("--model", default="GPT-5-mini")
    j.add_argument("--min-prompts", type=int, default=2)
    j.add_argument("--batch", type=int, default=10)
    j.add_argument("--workers", type=int, default=6)
    j.add_argument("--reasoning", default="low")
    j.add_argument("--limit", type=int)
    sub.add_parser("write")
    s = sub.add_parser("sample")
    s.add_argument("--n", type=int, default=100)
    sub.add_parser("agreement")
    args = parser.parse_args()
    reasoning = getattr(args, "reasoning", None)
    reasoning = None if reasoning in (None, "", "none") else reasoning
    if args.action == "extract":
        extract(args.model, args.batch, args.workers, args.limit, reasoning)
    elif args.action == "search":
        do_search()
    elif args.action == "judge":
        judge(args.model, args.min_prompts, args.batch, args.workers, reasoning, args.limit)
    elif args.action == "write":
        write()
    elif args.action == "sample":
        sample(args.n)
    else:
        agreement()


if __name__ == "__main__":
    main()
