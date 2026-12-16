"""The trial of the change list: apply, measure on the retrieval test, keep or drop each row.

    python -m bundle_lab.trial measure        # the runs below, leave-one-out of suspect rows (resumable)
    python -m bundle_lab.trial verdicts       # keep / drop per row -> changes.xlsx, the kept candidate, trial.xlsx
    python -m bundle_lab.trial report         # trial.xlsx again from the results on disk
    python -m bundle_lab.trial splits A_eval.xlsx ... --vs B_eval.xlsx ... [--write]   # the split rows on the benchmark

`measure` scores, dev and held-out, strict and relabelled (the answers the gap and property rows
count as right, as in `gaps` and `properties`):
- `s7_base` (the base sheet) and `s7_all` (all rows);
- `s7_alone_<kind>`: the base sheet plus the rows of one kind; rows that build on rows of another
  kind no longer apply there and are left out (counted);
- `s7_without_<kind>`: all rows but one kind (and the rows that build on it);
- `s7_noimport`: all rows but those with a `needs_import` entry;
- leave-one-out of each suspect row: all rows but that one. A row is suspect when it edits the
  descriptors of, or creates, a bundle that a dev phrase now finds first instead of its expected
  bundle, or edits the expected bundle of a dev phrase that ranks worse than on the base sheet.

`verdicts` (dev part only: held-out data never decides):
- drop a suspect row when leaving it out raises the dev score both strict and relabelled (the sum
  of 1/rank over the dev phrases of every source but `descriptors`, whose phrases change with the
  sheet); rows that build on a dropped row are dropped with it;
- split rows are judged on the official benchmark, not on the retrieval test (the test still
  expects the old bundle for phrases the split-off bundle now answers); they stay in the candidate,
  and `splits --write` keeps a split unless the entity match of a dev benchmark sentence that
  names either bundle falls (candidate runs against baseline runs);
- every other row is kept: rows that do not touch descriptors (tags, geometry, kind) leave every
  rank as it is, and descriptor rows that are not suspect made no dev phrase worse.
It writes `trial_verdict` into `changes.xlsx`, the kept candidate (`candidates/trial_keep.xlsx`,
plus `trial_keep_noimport.xlsx`), scores both, and writes `data/work/bundles/trial.xlsx` (runs,
rows, the held-out phrases that became descriptors).

Held-out figures are given twice: as they are, and without the held-out phrases that are a
descriptor of the sheet under test but not of the base sheet (new descriptors that equal a test
phrase by the iD-name exception of sessions 5 and 6).
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
import os
from pathlib import Path

import pandas as pd

from .apply import apply_selected, select, write_sheet
from .changes import BASE_SHEET, CHANGES_XLSX, new_id, read_changes, split_items, write_changes
from .retrieval import compare_key, load_testset, norm, summarise

ROOT = Path(os.environ.get("SPOT_CHATBOT_DIR") or Path(__file__).resolve().parents[2] / "api" / "tools" / "chat")   # the chat scripts (data/work, spot_api.chat)
BUNDLES = ROOT / "data" / "work" / "bundles"
RETRIEVAL = BUNDLES / "retrieval"
CANDIDATES = BUNDLES / "candidates"
SESSION = ROOT / "data" / "work" / "session7"
LOO_FILE = SESSION / "loo.jsonl"
RUNS_FILE = SESSION / "runs.json"
TRIAL_XLSX = BUNDLES / "trial.xlsx"
KEEP_SHEET = CANDIDATES / "trial_keep.xlsx"
KEEP_NOIMPORT = CANDIDATES / "trial_keep_noimport.xlsx"
DECIDING = ("gold", "gold_hand", "user", "wiki", "gap", "prop")       # sources of the dev score
SPLIT_NOTE = "judged on the benchmark"


# ----- pure helpers ---------------------------------------------------------------- #

def touches_descriptors(row: dict) -> bool:
    """Rows that can move a rank: the index holds descriptors only (tags, geometry and kind are not searched)."""
    return row["kind"] != "fix" or str(row.get("field", "")).strip() == "descriptors"


def touched_bundles(row: dict) -> set[str]:
    out = {str(row.get("bundle_index") or ""), str(row.get("target_index") or "")}
    if row["kind"] in ("split", "new_core", "new_property"):
        out.add(new_id(row["id"]))
    return out - {""}


def row_key(r: dict) -> tuple[str, str, str, str]:
    return r["source"], r["split"], r.get("kind", ""), r["phrase"]


def read_ranks(name: str) -> dict[tuple, dict]:
    """(source, split, kind, phrase) -> {rank, rel, top} of a retrieval run."""
    out = {}
    with open(RETRIEVAL / f"{name}_ranks.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out[row_key(r)] = {"rank": int(r["rank"]), "rel": int(r.get("rank_relabelled") or r["rank"]),
                               "top": r["top_bundle"]}
    return out


def rr(rank: int) -> float:
    return 1 / rank if rank else 0.0


def dev_score(ranks: dict[tuple, dict]) -> tuple[float, float]:
    """Sum of 1/rank over the dev phrases of the deciding sources, strict and relabelled."""
    strict = rel = 0.0
    for (source, split, _, _), r in ranks.items():
        if split == "dev" and source in DECIDING:
            strict += rr(r["rank"])
            rel += rr(r["rel"])
    return round(strict, 4), round(rel, 4)


def compare(ref: dict[tuple, dict], cand: dict[tuple, dict], column: str = "rank") -> tuple[int, int]:
    """Dev phrases of the deciding sources ranked better and worse in `cand` than in `ref`."""
    better = worse = 0
    for k, r in cand.items():
        if k[1] == "dev" and k[0] in DECIDING and k in ref:
            a, b = rr(ref[k][column]), rr(r[column])
            better += b > a
            worse += b < a
    return better, worse


def suspects(rows: list[dict], base: dict, full: dict, expected: dict[tuple, set[str]]) -> dict[str, list[str]]:
    """Row id -> dev phrases that rank worse with all rows than on the base sheet through a bundle it
    touches (the bundle found first instead, or the expected one)."""
    worse = [k for k, r in full.items() if k[1] == "dev" and k[0] in DECIDING and k in base
             and (rr(r["rank"]) < rr(base[k]["rank"]) or rr(r["rel"]) < rr(base[k]["rel"]))]
    out: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        if not touches_descriptors(row):
            continue
        mine = touched_bundles(row)
        for k in worse:
            if full[k]["top"] in mine or expected.get(k, set()) & mine:
                out[row["id"]].append(f"{k[0]}:{k[3]}")
    return dict(out)


def verdict(row: dict, suspect: list[str] | None, loo: dict | None, split_ids=frozenset()) -> str:
    if str(row.get("field", "")).strip() == "source_file":
        return "keep: a note about another file (no sheet change)"
    if row["kind"] == "split":
        return f"keep for now: a split, {SPLIT_NOTE} (the retrieval test expects the old bundle)"
    if not touches_descriptors(row):
        return "keep: no effect on the retrieval test (tags, geometry and kind are not searched); judge on the evidence"
    if not suspect:
        return "keep: no dev phrase ranks worse through the bundles it touches"
    if loo is None:
        return "keep: suspect, not measured"
    ds, dr = loo["delta_strict"], loo["delta_rel"]
    text = (f"leaving it out changes the dev score by {-ds:+.2f} strict, {-dr:+.2f} relabelled "
            f"(sum of 1/rank; {loo['better_without']} dev phrases better, {loo['worse_without']} worse without it)")
    with_split = sorted(set(loo.get("also_left_out", [])) & set(split_ids))
    if ds < 0 and dr < 0 and with_split:
        return (f"keep: leaving it out also leaves out the split row {', '.join(with_split)} that builds on it, "
                f"so it is judged with that split on the benchmark; " + text)
    if ds < 0 and dr < 0:
        return "drop: " + text
    if ds < 0 or dr < 0:
        return "keep (mixed): " + text
    return "keep: " + text


def heldout_new_descriptors(testset: list[dict], sheet: pd.DataFrame, base: pd.DataFrame) -> set[str]:
    """Held-out phrases that are a descriptor of `sheet` but not of `base`."""
    def keys(df):
        return {compare_key(d) for cell in df["descriptors"] for d in split_items(cell, "descriptors")}
    new = keys(sheet) - keys(base)
    return {r["phrase"] for r in testset if r["split"] == "holdout" and compare_key(r["phrase"]) in new}


def scores_without(name: str, testset: list[dict], phrases: set[str], column: str) -> dict:
    """Held-out scores of a run without some phrases."""
    ranks = read_ranks(name)
    rows, values = [], []
    for r in testset:
        k = row_key(r)
        if r["split"] == "holdout" and r["phrase"] not in phrases and k in ranks:
            rows.append(r)
            values.append(ranks[k][column])
    return {k: v for k, v in summarise(rows, values).items() if k.endswith("/holdout")}


# ----- runs -------------------------------------------------------------------------- #

def relabel_all(testset: list[dict]) -> dict:
    """The answers the gap and property rows count as right, (source, phrase) -> extra ids."""
    from .gaps import lint_candidate, load_entries as gap_entries, relabel_map
    from .lint import World
    from .properties import gap_candidate, id_fields, load_entries as prop_entries, prop_phrases

    base = pd.read_excel(BASE_SHEET)
    changes = read_changes()
    also = relabel_map(gap_entries()["rows"], lint_candidate(base, changes), testset)
    tested = {compare_key(r["phrase"]) for r in testset if r["source"] != "prop"}
    _, relabel = prop_phrases(prop_entries()["rows"], gap_candidate(base, changes), *id_fields(World(offline=True)),
                              tested, set())
    for r in testset:
        if r["source"] != "prop" and norm(r["phrase"]) in relabel:
            also[(r["source"], r["phrase"])] = also.get((r["source"], r["phrase"]), []) + relabel[norm(r["phrase"])]
    return also


def score(name: str, df: pd.DataFrame, also: dict, keep_index: bool = False, sources=None) -> dict:
    from . import retrieval
    path = SESSION / "sheets" / f"{name}.xlsx"
    write_sheet(df, path)
    s = retrieval.run(str(path), name, sources=set(sources) if sources else None, also_expected=also)
    if keep_index is False:
        drop_index(name)
    return {"scores": s["scores"], "relabelled": s["scores_relabelled"]}


def drop_index(name: str) -> None:
    """Delete a scored index of the lab's Elasticsearch (the ranks are on disk; many indices fill its heap)."""
    import urllib.request
    from .index import ES_URL
    try:
        urllib.request.urlopen(urllib.request.Request(f"{ES_URL}/{name}", method="DELETE"), timeout=30).close()
    except OSError:
        pass


def load_runs() -> dict:
    return json.loads(RUNS_FILE.read_text("utf-8")) if RUNS_FILE.exists() else {}


def save_runs(runs: dict) -> None:
    RUNS_FILE.parent.mkdir(parents=True, exist_ok=True)
    RUNS_FILE.write_text(json.dumps(runs, indent=1, ensure_ascii=False), "utf-8")


def run_variant(runs: dict, name: str, base: pd.DataFrame, rows: list[dict], also: dict, redo: bool = False) -> dict:
    if name in runs and not redo:
        return runs[name]
    result = apply_selected(base, rows, skip_stale=True)
    runs[name] = {"rows": len(result.applied), "left_out_stale": [r for r, _ in result.skipped],
                  "bundles": len(result.sheet), **score(name, result.sheet, also)}
    save_runs(runs)
    print(f"{name}: {len(result.applied)} rows, {len(result.skipped)} stale, {len(result.sheet)} bundles")
    return runs[name]


def measure(loo: bool = True, limit: int | None = None) -> dict:
    base = pd.read_excel(BASE_SHEET)
    changes = read_changes()
    rows = changes.to_dict(orient="records")
    testset = load_testset()
    also = relabel_all(testset)
    runs = load_runs()
    run_variant(runs, "s7_base", base, [], also)
    run_variant(runs, "s7_all", base, rows, also)
    for kind in sorted(set(changes["kind"])):
        run_variant(runs, f"s7_alone_{kind}", base, [r for r in rows if r["kind"] == kind], also)
        run_variant(runs, f"s7_without_{kind}", base, [r for r in rows if r["kind"] != kind], also)
    run_variant(runs, "s7_noimport", base, select(changes, "all", without_import=True).to_dict(orient="records"),
                also)
    if not loo:
        return runs
    expected = {row_key(r): set(r["expected_ids"]) | set(also.get((r["source"], r["phrase"]), [])) for r in testset}
    sus = suspects([r for r in rows if r["kind"] != "split"], read_ranks("s7_base"), read_ranks("s7_all"), expected)
    print(f"{len(sus)} suspect rows")
    done = {}
    if LOO_FILE.exists():
        done = {d["id"]: d for d in map(json.loads, LOO_FILE.read_text("utf-8").splitlines()) if d}
    full = read_ranks("s7_all")
    full_score = dev_score(full)
    todo = [rid for rid in sus if rid not in done][:limit]
    for n, rid in enumerate(todo, 1):
        result = apply_selected(base, [r for r in rows if r["id"] != rid], skip_stale=True)
        score("s7_loo", result.sheet, also, sources=DECIDING)
        without = read_ranks("s7_loo")
        ws = dev_score(without)
        better, worse = compare(full, without)
        entry = {"id": rid, "delta_strict": round(full_score[0] - ws[0], 4), "delta_rel": round(full_score[1] - ws[1], 4),
                 "better_without": better, "worse_without": worse,
                 "also_left_out": [r for r, _ in result.skipped], "phrases": sus[rid][:20]}
        with open(LOO_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        print(f"[{n}/{len(todo)}] {rid}: strict {entry['delta_strict']:+.2f}, relabelled {entry['delta_rel']:+.2f}")
    return runs


# ----- verdicts ------------------------------------------------------------------- #

def verdicts() -> dict:
    base = pd.read_excel(BASE_SHEET)
    changes = read_changes()
    rows = changes.to_dict(orient="records")
    testset = load_testset()
    also = relabel_all(testset)
    expected = {row_key(r): set(r["expected_ids"]) | set(also.get((r["source"], r["phrase"]), [])) for r in testset}
    sus = suspects([r for r in rows if r["kind"] != "split"], read_ranks("s7_base"), read_ranks("s7_all"), expected)
    loo = {d["id"]: d for d in map(json.loads, LOO_FILE.read_text("utf-8").splitlines()) if d} \
        if LOO_FILE.exists() else {}
    splits = {r["id"] for r in rows if r["kind"] == "split"}
    text = {r["id"]: verdict(r, sus.get(r["id"]), loo.get(r["id"]), splits) for r in rows}
    # rows that only applied on top of a dropped row go with it
    dropped = [rid for rid, t in text.items() if t.startswith("drop")]
    kept = apply_selected(base, [r for r in rows if r["id"] not in dropped], skip_stale=True)
    for rid, reason in kept.skipped:
        text[rid] = f"drop: builds on a dropped row ({reason})"
    changes["trial_verdict"] = changes["id"].map(text)
    write_changes(changes.to_dict(orient="records"), "", CHANGES_XLSX)
    write_sheet(kept.sheet, KEEP_SHEET)
    noimport = apply_selected(base, select(changes, "keep", without_import=True).to_dict(orient="records"),
                              skip_stale=True)
    write_sheet(noimport.sheet, KEEP_NOIMPORT)
    runs = load_runs()
    for name, df, applied in (("s7_keep", kept.sheet, kept.applied), ("s7_keep_noimport", noimport.sheet,
                                                                      noimport.applied)):
        runs[name] = {"rows": len(applied), "left_out_stale": [], "bundles": len(df),
                      **score(name, df, also, keep_index=name == "s7_keep")}
        save_runs(runs)
    report(runs, changes, sus, loo, testset, base)
    return {"drop": sorted(t for t in text if text[t].startswith("drop")), "runs": list(runs)}


def report(runs: dict, changes: pd.DataFrame, sus: dict, loo: dict, testset: list[dict], base: pd.DataFrame) -> None:
    table = []
    for name, r in runs.items():
        sheet = pd.read_excel(SESSION / "sheets" / f"{name}.xlsx")
        gone = heldout_new_descriptors(testset, sheet, base)
        clean = scores_without(name, testset, gone, "rank")
        clean_rel = scores_without(name, testset, gone, "rel")
        for key in sorted(r["scores"]):
            source, part = key.split("/")
            if part == "all":
                continue
            row = {"run": name, "rows": r["rows"], "left_out_stale": len(r["left_out_stale"]), "bundles": r["bundles"],
                   "source": source, "part": part, "n": r["scores"][key]["n"]}
            for label, s in (("strict", r["scores"]), ("relabelled", r["relabelled"])):
                row.update({f"{label} hit@1": s[key]["hit@1"], f"{label} hit@5": s[key]["hit@5"],
                            f"{label} MRR": s[key]["mrr"]})
            if part == "holdout" and key in clean:
                row.update({"held-out phrases that became descriptors": ", ".join(sorted(
                    p for p in gone if any(t["phrase"] == p and t["source"] == source and t["split"] == "holdout"
                                           for t in testset))),
                    "n without them": clean[key]["n"], "strict hit@1 without them": clean[key]["hit@1"],
                    "strict MRR without them": clean[key]["mrr"],
                    "relabelled hit@1 without them": clean_rel[key]["hit@1"],
                    "relabelled MRR without them": clean_rel[key]["mrr"]})
            table.append(row)
    rows = []
    for r in changes.to_dict(orient="records"):
        d = loo.get(r["id"], {})
        rows.append({"id": r["id"], "kind": r["kind"], "group": r["group"], "bundle_name": r["bundle_name"],
                     "needs_import": r["needs_import"], "suspect_phrases": len(sus.get(r["id"], [])),
                     "loo_delta_strict": d.get("delta_strict", ""), "loo_delta_relabelled": d.get("delta_rel", ""),
                     "better_without": d.get("better_without", ""), "worse_without": d.get("worse_without", ""),
                     "also_left_out": ", ".join(d.get("also_left_out", [])),
                     "suspect_phrase_list": "; ".join(sus.get(r["id"], [])[:20]),
                     "trial_verdict": r["trial_verdict"]})
    with pd.ExcelWriter(TRIAL_XLSX, engine="openpyxl") as writer:
        pd.DataFrame(table).to_excel(writer, sheet_name="runs", index=False)
        pd.DataFrame(rows).to_excel(writer, sheet_name="rows", index=False)
    counts = Counter(t.split(":")[0] for t in changes["trial_verdict"])
    print(f"verdicts: {dict(counts)}; written to {TRIAL_XLSX}")


def write_report() -> None:
    """trial.xlsx again from the runs and verdicts on disk (no index is rebuilt)."""
    base = pd.read_excel(BASE_SHEET)
    changes = read_changes()
    testset = load_testset()
    also = relabel_all(testset)
    expected = {row_key(r): set(r["expected_ids"]) | set(also.get((r["source"], r["phrase"]), [])) for r in testset}
    rows = changes.to_dict(orient="records")
    sus = suspects([r for r in rows if r["kind"] != "split"], read_ranks("s7_base"), read_ranks("s7_all"), expected)
    loo = {d["id"]: d for d in map(json.loads, LOO_FILE.read_text("utf-8").splitlines()) if d}
    report(load_runs(), changes, sus, loo, testset, base)


# ----- the split rows on the benchmark --------------------------------------------- #

def split_names(sheet: pd.DataFrame, changes: pd.DataFrame) -> dict[str, set[str]]:
    """Split row id -> the descriptors (compare keys) of the bundle split off and of the bundle it left."""
    out = {}
    index = {str(i): n for n, i in enumerate(sheet["index"].astype(str))}
    for r in changes[changes["kind"] == "split"].to_dict(orient="records"):
        names = set()
        for bid in (new_id(r["id"]), str(r["bundle_index"])):
            if bid in index:
                names |= {compare_key(d) for d in split_items(sheet.at[index[bid], "descriptors"], "descriptors")}
        out[r["id"]] = names
    return out


def split_sentences(evals: list[str], vs: list[str], sheet=KEEP_SHEET) -> pd.DataFrame:
    """Per split row: the benchmark sentences whose gold names a descriptor of either bundle, and their
    perfect-match share in the candidate runs (`evals`) and the baseline runs (`vs`)."""
    import yaml
    from .retrieval import GOLD_FILE, GOLD_SHEET
    import sys
    sys.path.insert(0, str(ROOT))
    from benchmark_report import is_holdout

    names = split_names(pd.read_excel(sheet), read_changes())
    gold = pd.read_excel(GOLD_FILE, sheet_name=GOLD_SHEET)
    gold = gold[gold["sentence"].notna() & gold["YAML"].notna()]
    entity_names = [(s, {compare_key(e.get("name", "")) for e in (yaml.safe_load(y) or {}).get("entities") or []})
                    for s, y in zip(gold["sentence"], gold["YAML"])]

    def matches(files):
        hit = defaultdict(lambda: defaultdict(list))
        for f in files:
            df = pd.read_excel(f)
            # the scorer writes the gold rows in order (it asserts the sentences match), lowercased
            for n, perfect, entity in zip(range(len(df)), df["is_perfect_match"], df["entity_perfect_result"]):
                hit[n]["perfect"].append(float(perfect))
                hit[n]["entity"].append(float(entity))
        return hit

    def mean(values):
        return round(sum(values) / len(values), 2) if values else ""

    cand, ref = matches(evals), matches(vs)
    out = []
    for rid, keys in names.items():
        for n, (s, ents) in enumerate(entity_names):
            if ents & keys:
                out.append({"row": rid, "gold row": n + 1, "part": "held-out" if is_holdout(s) else "dev",
                            "gold names": ", ".join(sorted(ents & keys)),
                            "candidate perfect": mean(cand[n]["perfect"]), "baseline perfect": mean(ref[n]["perfect"]),
                            "candidate entities": mean(cand[n]["entity"]), "baseline entities": mean(ref[n]["entity"])})
    return pd.DataFrame(out)


def split_verdict(table: pd.DataFrame, runs: tuple[int, int]) -> str:
    """A split's verdict from its benchmark sentences: kept unless the entity match of a dev sentence that
    names either bundle falls (perfect-match changes on such sentences come from other parts of the query)."""
    if table.empty:
        return "keep: a split; no benchmark sentence names either bundle, judge on the evidence"
    dev = table[table["part"] == "dev"]                          # held-out sentences are reported, never decide
    worse = dev[dev["candidate entities"] < dev["baseline entities"]]
    perfect = (f"perfect match {table['baseline perfect'].mean():.2f} -> {table['candidate perfect'].mean():.2f}, "
               f"entities {table['baseline entities'].mean():.2f} -> {table['candidate entities'].mean():.2f}")
    text = (f"{len(table)} benchmark sentences name either bundle ({(table['part'] == 'dev').sum()} dev); mean over "
            f"{runs[1]} baseline and {runs[0]} candidate runs: {perfect}")
    if len(worse):
        return f"drop: a split; the entity match falls on {len(worse)} of its dev benchmark sentences; {text}"
    return f"keep: a split; no dev benchmark sentence that names either bundle loses its entity match; {text}"


def write_split_verdicts(evals: list[str], vs: list[str]) -> pd.DataFrame:
    table = split_sentences(evals, vs)
    changes = read_changes()
    for n, r in changes.iterrows():
        if r["kind"] == "split":
            part = table[table["row"] == r["id"]] if len(table) else table
            changes.at[n, "trial_verdict"] = split_verdict(part, (len(evals), len(vs)))
    write_changes(changes.to_dict(orient="records"), "", CHANGES_XLSX)
    return changes[changes["kind"] == "split"][["id", "trial_verdict"]]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    m = sub.add_parser("measure")
    m.add_argument("--no-loo", action="store_true")
    m.add_argument("--limit", type=int, help="at most this many leave-one-out runs now")
    sub.add_parser("verdicts")
    sub.add_parser("report")
    s = sub.add_parser("splits")
    s.add_argument("evals", nargs="+")
    s.add_argument("--vs", nargs="+", required=True)
    s.add_argument("--write", action="store_true", help="write the split rows' trial_verdict")
    args = parser.parse_args()
    if args.action == "measure":
        measure(loo=not args.no_loo, limit=args.limit)
    elif args.action == "verdicts":
        print(json.dumps(verdicts(), indent=1))
    elif args.action == "report":
        write_report()
    elif args.write:
        print(write_split_verdicts(args.evals, args.vs).to_string(index=False))
    else:
        print(split_sentences(args.evals, args.vs).to_string(index=False))


if __name__ == "__main__":
    main()
