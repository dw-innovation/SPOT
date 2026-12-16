"""Which bundle file feeds the live tag search? Compare the copies and probe the live service.

    python -m bundle_lab.lineage                  # sources below, 30 probes, writes data/work/bundles/lineage.md
    python -m bundle_lab.lineage --probes 0       # compare the files only, no request to the live service
    python -m bundle_lab.lineage --local 120      # also: local tag search vs. live on 120 gold phrases

Every source is reduced to descriptor -> (bundle id, IMR, descriptor set). The probe asks the
live tag search (read-only GET, one request every 1.2 s, cached on disk) for 30 descriptors chosen
where the sources disagree, and counts per source how many live answers it reproduces exactly.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .sheet import bundles, index_rows, read_sheet

ROOT = Path(os.environ.get("SPOT_CHATBOT_DIR") or Path(__file__).resolve().parents[2] / "api" / "tools" / "chat")   # the chat scripts (data/work, spot_api.chat)
HOME = Path(os.environ.get("SPOT_REPOS_DIR", ROOT.parent))   # the folder with the sibling checkouts
WORK = ROOT / "data" / "work" / "bundles"
LIVE_URL = "https://tags.findthatspot.io/api/search"
USER_AGENT = "spot-bundle-research/0.1"

SHEETS = {
    "chat_xlsx": ROOT / "data" / "SPOT_OSM-tag-bundles.xlsx",
    "benchmark_xlsx": HOME / "kid2-spot-datageneration/benchmarking/data/SPOT_OSM-tag-bundles-UPDATED-workInProgress.xlsx",
    "datagen_csv": HOME / "kid2-spot-datageneration/datageneration/data/SPOT_OSM-tag-bundles-UPDATED.csv",
    "datagen_csv_latin1": (HOME / "kid2-spot-datageneration/datageneration/data/SPOT_OSM-tag-bundles-UPDATED.csv",
                           "latin-1"),
    "monorepo_csv": HOME / "kid2-spot/SPOT_OSM-tag-bundles.csv",
}
INDEX_FILES = {
    "tagsearch_main_jsonl": ROOT / "data/work/src/tag-search-api/datasets/imr-tag-search-indices.jsonl",
    "tagsearch_local_jsonl": HOME / "kid2-spot-osm-tag-search-api/datasets/imr-tag-search-indices.jsonl",
}


def _canon_imr(imr) -> str:
    return json.dumps(imr, sort_keys=True, ensure_ascii=False)


def descriptor_map(rows) -> dict[str, tuple[str, str, frozenset]]:
    out = {}
    for r in rows:
        key = r["key"].strip().lower()
        out[key] = (str(r.get("cluster_id", "")), _canon_imr(r["imr"]),
                    frozenset(d.strip().lower() for d in r.get("descriptors") or []))
    return out


def load_sources(sheets=SHEETS, index_files=INDEX_FILES) -> dict[str, dict]:
    sources = {}
    for name, path in sheets.items():
        path, encoding = path if isinstance(path, tuple) else (path, None)
        if Path(path).exists():
            sources[name] = descriptor_map(index_rows(bundles(read_sheet(path, encoding))))
    for name, path in index_files.items():
        if Path(path).exists():
            with open(path, encoding="utf-8") as f:
                sources[name] = descriptor_map(json.loads(line) for line in f if line.strip())
    return sources


def live_search(word: str, limit: int = 5, cache_dir: Path = WORK / "live_probe") -> list:
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache = cache_dir / (urllib.parse.quote(word, safe="") + f"_{limit}.json")
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    query = urllib.parse.urlencode({"word": word, "limit": limit, "detail": "false"})
    request = urllib.request.Request(f"{LIVE_URL}?{query}", headers={"User-Agent": USER_AGENT})
    time.sleep(1.2)
    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.load(response)
    cache.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return result


def pick_probes(sources: dict, n: int, seed: int = 0) -> list[str]:
    """Descriptors where the copies disagree first, then random shared ones."""
    rng = random.Random(seed)
    new, old = sources["benchmark_xlsx"], sources.get("monorepo_csv", {})
    csv = sources.get("datagen_csv", {})
    groups = [
        sorted(d for d in new if d not in csv),                                    # sheet vs. csv spelling
        sorted(d for d in new if d not in old),                                    # newer sheet only
        sorted(d for d in new if d in old and new[d][1] != old[d][1]),             # tags changed
        sorted(d for d in new if d in old and new[d][2] != old[d][2] and new[d][1] == old[d][1]),
        sorted(new),
    ]
    quotas = [2, max(0, (n - 2) // 3), max(0, (n - 2) // 4), max(0, (n - 2) // 6), n]
    picked: list[str] = []
    for group, quota in zip(groups, quotas):
        pool = [d for d in group if d not in picked]
        picked += rng.sample(pool, min(quota, len(pool), n - len(picked)))
    return picked[:n]


def probe(sources: dict, words: list[str]) -> list[dict]:
    rows = []
    for word in words:
        hits = live_search(word)
        exact = next((h for h in hits if h.get("name", "").strip().lower() == word), None)
        row = {"descriptor": word, "live_found": exact is not None,
               "live_top": hits[0]["name"] if hits else None}
        for name, mapping in sources.items():
            mine = mapping.get(word)
            if exact is None or mine is None:
                row[name] = exact is None and mine is None
                continue
            live = (str(exact.get("cluster_id", "")), _canon_imr(exact["imr"]),
                    frozenset(d.strip().lower() for d in exact.get("descriptors") or []))
            row[name] = (mine[1] == live[1] and mine[2] == live[2])
            row[name + "_id"] = mine[0] == live[0]
        rows.append(row)
    return rows


def compare_local(n: int, local_url: str, seed: int = 0) -> list[dict]:
    """Top bundles of the local tag search vs. the live one, for gold phrases (unmapped ones first)."""
    retrieval_dir = WORK / "retrieval"
    unmapped = [l.split(":", 1)[1] for l in (retrieval_dir / "gold_unmapped.txt").read_text("utf-8").split("\n") if l]
    with open(retrieval_dir / "testset.jsonl", encoding="utf-8") as f:
        mapped = sorted({json.loads(l)["phrase"] for l in f if '"source": "gold"' in l})
    rng = random.Random(seed)
    words = sorted(set(unmapped))[:n] + rng.sample(mapped, max(0, min(len(mapped), n - len(set(unmapped)))))
    rows = []
    for word in words:
        live = live_search(word)
        query = urllib.parse.urlencode({"word": word, "limit": 5})
        with urllib.request.urlopen(f"{local_url}?{query}", timeout=30) as response:
            local = json.load(response)

        def ids(hits):
            out = []
            for h in hits:
                if h["cluster_id"] not in out:
                    out.append(h["cluster_id"])
            return out
        lv, lc = ids(live), ids(local)
        rows.append({"phrase": word, "unmapped": word in unmapped, "same_top1": lv[:1] == lc[:1],
                     "same_top_set": set(lv) == set(lc), "score_diff": round(abs((live[0]["score"] if live else 0)
                                                                              - (local[0]["score"] if local else 0)), 3)})
    return rows


def compare_sources(sources: dict, ref: str) -> list[str]:
    lines = []
    base = sources[ref]
    for name, mapping in sources.items():
        common = set(mapping) & set(base)
        lines.append(
            f"| {name} | {len({v[0] for v in mapping.values()})} | {len(mapping)} | {len(set(mapping) - set(base))} "
            f"| {len(set(base) - set(mapping))} | {sum(mapping[d][1] == base[d][1] for d in common)} "
            f"| {sum(mapping[d][2] == base[d][2] for d in common)} |")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--probes", type=int, default=30)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--local", type=int, default=0, help="gold phrases to compare local vs. live")
    parser.add_argument("--local-url", default="http://127.0.0.1:5081/search_osm_tag_v2")
    parser.add_argument("--out", default=str(WORK / "lineage.md"))
    args = parser.parse_args()

    sources = load_sources()
    ref = "benchmark_xlsx"
    md = ["# Bundle file lineage", "",
          f"Reference: `{ref}`. Descriptor level: each source reduced to descriptor -> (bundle id, IMR, descriptor set).",
          "", "| source | bundles | descriptors | only here | missing here | same IMR | same descriptor set |",
          "|---|---|---|---|---|---|---|", *compare_sources(sources, ref)]
    if args.probes:
        words = pick_probes(sources, args.probes, args.seed)
        rows = probe(sources, words)
        md += ["", f"## Live probe ({len(rows)} descriptors, {LIVE_URL})", "",
               "Exact = the live hit named like the descriptor has the same IMR and descriptor set; "
               "id = same bundle id.", "", "| source | exact | same id |", "|---|---|---|"]
        for name in sources:
            exact = sum(bool(r.get(name)) for r in rows)
            same_id = sum(bool(r.get(name + "_id")) for r in rows)
            md.append(f"| {name} | {exact}/{len(rows)} | {same_id}/{len(rows)} |")
        md += ["", "| descriptor | live has it | " + " | ".join(sources) + " |",
               "|---|---|" + "---|" * len(sources)]
        for r in rows:
            md.append(f"| {r['descriptor']} | {r['live_found']} | "
                      + " | ".join("yes" if r.get(n) else "no" for n in sources) + " |")
        (WORK / "live_probe.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    if args.local:
        rows = compare_local(args.local, args.local_url, args.seed)
        n = len(rows)
        md += ["", f"## Local tag search (base sheet) vs. live, {n} gold phrases", "",
               f"- same top bundle: {sum(r['same_top1'] for r in rows)}/{n} "
               f"(names that are no descriptor: {sum(r['same_top1'] for r in rows if r['unmapped'])}/"
               f"{sum(r['unmapped'] for r in rows)})",
               f"- same set of bundles in the top 5 hits: {sum(r['same_top_set'] for r in rows)}/{n}",
               f"- top score differs by more than 0.01: {sum(r['score_diff'] > 0.01 for r in rows)}/{n}"]
        (WORK / "local_vs_live.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
