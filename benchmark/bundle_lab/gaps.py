"""Fill the gaps: new bundles, tags and descriptors for what users ask and the world maps, as change rows.

    python -m bundle_lab.gaps report      # gaps.xlsx, the gap rows (G...) of changes.xlsx, retrieval source `gap`
    python -m bundle_lab.gaps measure     # each kind of gap row on the retrieval test (dev only) -> trial_result

Inputs: the hand-checked entries of `bundle_lab/gap_rows.json`; the base sheet with the lint rows
of session 4 applied (the "lint candidate": gap rows are written on top of those fixes, so a gap
row that touches a cell a lint row changed is stale without it); `demand.xlsx` (session 2);
`world.xlsx` and `import_keys.xlsx` (session 3) and the cached taginfo of `lint.World`; the
retrieval test set.

`report`:
- every entry becomes a change row (`split`, `new_core`, `fix` = tags added to a bundle,
  `descriptor_add`, `descriptor_move`) with its evidence: taginfo counts of the tags it brings
  in, the iD presets of those tags, the user phrases it answers with their prompt counts, and
  the expected gain = prompt share x world count (distinct prompts asking for one of its phrases,
  summed over phrases, / 14,239 distinct prompts, times the uses of the tags it brings in, or of
  the receiving bundle's tags for a descriptor row). Rows go to `changes.xlsx` ranked by gain;
- checks: each row applies alone on the lint candidate and all together, lint and gap rows
  together apply to the base sheet, descriptors stay unique, and no descriptor a gap row writes
  is a held-out phrase of any retrieval source (decision 4 of the plan), except the iD preset name
  of the receiving bundle's own tag (its canonical name, e.g. "Dormitory" for building=dormitory);
- adds the retrieval source `gap`: the English iD search terms of the presets whose tags equal
  a tag alternative a row brings in, and the `answers` of a row that no other source holds
  (missing user phrases), each expecting the receiving bundle, minus phrases that are
  descriptors; split 70/30 by a hash of the phrase (`gap_split`), so the split is fixed before
  descriptors are chosen. A row's `answers` that another source already holds are relabelled
  instead: the receiving bundle counts as right too (`relabel`);
- writes `data/work/bundles/gaps.xlsx`: the ranked rows, the uncovered tags of `world.xlsx` with
  their user demand, the wrong and missing user phrases with the row that handles them or why
  none does, and the not_osm phrases (for the Report).

`measure`: the base sheet, the lint candidate, each group of gap rows on the lint candidate and
all gap rows together; dev figures only, strict and relabelled; the result goes into each row.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import pandas as pd

from .changes import (BASE_SHEET, CHANGES_XLSX, apply_rows, clean, is_empty, new_id, read_changes, split_items,
                      write_changes)
from .lint import BUNDLES, CANDIDATES, RETRIEVAL, World, bundle_name, check_rows, describe_delta, parse_tag
from .retrieval import TESTSET, compare_key, load_testset, norm, write_testset

ENTRIES = Path(__file__).with_name("gap_rows.json")
DEMAND_XLSX = BUNDLES / "demand.xlsx"
WORLD_XLSX = BUNDLES / "world.xlsx"
GAPS_XLSX = BUNDLES / "gaps.xlsx"
SOURCE = "gaps"
GROUPS = ["split", "new_core", "tags", "descriptor_add", "descriptor_move"]
GROUP_OF = {"split": "split", "new_core": "new_core", "new_property": "new_property", "fix": "tags",
            "descriptor_add": "descriptor_add", "descriptor_move": "descriptor_move"}
DISTINCT_PROMPTS = 14_239           # distinct prompts read in session 2 (plan, "Facts")
SEED = 20261126
DEV_KEYS = ("gold/dev", "gold_hand/dev", "user/dev", "wiki/dev", "gap/dev", "descriptors/all")


# ----- pure helpers ---------------------------------------------------------------- #

def gap_split(phrase: str) -> str:
    """dev / holdout for a phrase of the `gap` source: 70/30 by a hash, independent of the other phrases."""
    h = int(hashlib.sha256(f"{SEED}:{compare_key(phrase)}".encode()).hexdigest()[:8], 16)
    return "dev" if h % 100 < 70 else "holdout"


def block(descriptors: str, tags: str, geometry: str = "", kind: str = "") -> str:
    lines = [f"descriptors: {descriptors}", f"tags: {tags}"]
    if geometry:
        lines.append(f"area/point: {geometry}")
    if kind:
        lines.append(f"core/prop: {kind}")
    return "\n".join(lines)


def alternatives(items: list[str]) -> list[frozenset]:
    """Each tag item ('k=v' or 'k=v AND k2=v2') as a set of (key, value) pairs; lists and operators other
    than '=' are skipped."""
    out = []
    for item in items:
        members = parse_tag(item)
        if members and all(op == "=" and not v.startswith("[") and "*" not in v for _, op, v in members):
            out.append(frozenset((k, v) for k, _, v in members))
    return out


def entry_parts(e: dict) -> dict:
    """What an entry writes: new descriptors, descriptors that leave a bundle, tags it brings in."""
    kind = e["kind"]
    moved = split_items(e.get("move", ""), "descriptors")
    if kind in ("split", "new_core", "new_property"):
        listed = split_items(e["descriptors"], "descriptors")
        new = [d for d in listed if compare_key(d) not in {compare_key(m) for m in moved}]
        tags = split_items(e["tags"], "tags")
    elif kind == "descriptor_add":
        new, tags = split_items(e["add"], "descriptors"), []
    elif kind == "descriptor_move":
        new, tags = [], []
    elif kind == "fix":
        before = {clean(t) for t in split_items(e.get("before", ""), "tags")}
        new, tags = [], [t for t in split_items(e["tags"], "tags") if clean(t) not in before]
    else:
        raise ValueError(f"{e.get('id')}: unknown kind {kind!r}")
    return {"new_descriptors": new, "moved": moved, "tags": tags}


def resolve(df: pd.DataFrame, ref: str) -> str:
    """A bundle id from a full id or a unique prefix of one."""
    ids = [str(i) for i in df["index"] if str(i).startswith(str(ref))]
    if len(ids) != 1:
        raise ValueError(f"bundle {ref!r} matches {len(ids)} bundles")
    return ids[0]


def receiver(e: dict, df: pd.DataFrame) -> str:
    """The bundle that answers the entry's phrases after it applies."""
    if e["kind"] in ("split", "new_core", "new_property"):
        return new_id(e["id"])
    if e["kind"] == "descriptor_move":
        return resolve(df, e["target"])
    return resolve(df, e["bundle"])


def to_row(e: dict, df: pd.DataFrame) -> dict:
    """A change row (without evidence) from an entry; `df` is the sheet the row is written against."""
    kind = e["kind"]
    row = {"id": e["id"], "kind": kind, "group": GROUP_OF[kind], "bundle_index": "", "bundle_name": e.get("name", ""),
           "field": "descriptors", "before": "", "after": "", "target_index": "", "evidence": "",
           "needs_import": "", "needs_query": e.get("needs_query", ""), "risk": e.get("risk", "medium"),
           "source": f"{SOURCE}:{e.get('check', kind)}", "trial_result": "", "team_decision": ""}
    if kind in ("new_core", "new_property"):
        row.update(field="bundle", after=block(e["descriptors"], e["tags"], e.get("area/point", "point"),
                                               "prop" if kind == "new_property" else ""),
                   bundle_name=e.get("name") or split_items(e["descriptors"], "descriptors")[0])
    elif kind == "split":
        i = resolve(df, e["bundle"])
        row.update(bundle_index=i, before=e.get("move", ""),
                   after=block(e["descriptors"], e["tags"], e.get("area/point", "")))
    elif kind == "descriptor_add":
        row.update(bundle_index=resolve(df, e["bundle"]), after=e["add"])
    elif kind == "descriptor_move":
        row.update(bundle_index=resolve(df, e["bundle"]), before=e["move"], target_index=resolve(df, e["target"]))
    elif kind == "fix":
        row.update(bundle_index=resolve(df, e["bundle"]), field="tags", before=e.get("before", ""), after=e["tags"])
    if row["bundle_index"] and not row["bundle_name"]:
        row["bundle_name"] = bundle_name(df[df["index"].astype(str) == row["bundle_index"]].iloc[0])
    return row


def held_out_phrases(testset: list[dict]) -> set[str]:
    return {compare_key(r["phrase"]) for r in testset if r["split"] == "holdout"}


def guard(entries: list[dict], held: set[str], names: dict[str, set[str]] | None = None) -> list[str]:
    """Descriptors written by the entries that are held-out test phrases (must be empty). names: entry id
    -> compare keys of the iD preset names of the receiving bundle's own tags; the canonical name of a
    tag may be a descriptor even when it is also a held-out phrase (it is chosen without the test)."""
    bad = []
    for e in entries:
        for d in entry_parts(e)["new_descriptors"]:
            if compare_key(d) in held and compare_key(d) not in (names or {}).get(e["id"], set()):
                bad.append(f"{e['id']}: '{d}'")
    return bad


def preset_names(entries: list[dict], df: pd.DataFrame, candidate: pd.DataFrame, presets: list[dict]) -> dict:
    """entry id -> compare keys of the names of presets whose tags equal an alternative of the receiving
    bundle in the candidate sheet."""
    out = {}
    for e in entries:
        cell = candidate.loc[candidate["index"].astype(str) == receiver(e, df), "tags"]
        alts = set(alternatives(split_items(cell.iloc[0], "tags"))) if len(cell) else set()
        out[e["id"]] = {compare_key(p["name"]) for p in presets if frozenset(p["tags"].items()) in alts}
    return out


def gap_phrases(entries: list[dict], df: pd.DataFrame, presets: list[dict], tested: set[str],
                descriptors: set[str]) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Phrases of the `gap` source -> expected bundle ids, and answers held by other sources -> extra ids.
    presets: {"tags": {k: v}, "name": str, "terms": [str]}; tested: compare keys of phrases in the
    other sources; descriptors: compare keys of every descriptor of the candidate sheet."""
    phrases: dict[str, list[str]] = defaultdict(list)
    relabel: dict[str, list[str]] = defaultdict(list)
    for e in entries:
        target = receiver(e, df)
        wanted = set(alternatives(entry_parts(e)["tags"]))
        found = [t for p in presets if frozenset(p["tags"].items()) in wanted for t in p["terms"]]
        for phrase in found + e.get("answers", []):
            p = norm(phrase)
            if not p or len(p) > 60:
                continue
            if compare_key(p) in tested and phrase in e.get("answers", []):
                if target not in relabel[p]:
                    relabel[p].append(target)
            elif compare_key(p) not in tested and compare_key(p) not in descriptors and target not in phrases[p]:
                phrases[p].append(target)
    return dict(phrases), dict(relabel)


def world_count(items: list[str], counts) -> int:
    """Uses of the concrete tags of `items`: an AND group counts by its rarest concrete member (wildcards
    and lists are skipped), and the sum is capped by a tag every group shares (e.g. oneway=yes in
    'highway=primary AND oneway=yes, highway=secondary AND oneway=yes'): an upper bound, as taginfo
    has no counts of combinations here."""
    groups = []
    for item in items:
        members = [(k, v) for k, op, v in parse_tag(item) if op == "=" and not v.startswith("[") and "*" not in v]
        if members:
            groups.append(set(members))
    total = 0
    for g in groups:
        values = [counts(k, v).get("all") for k, v in g]
        values = [v for v in values if v is not None]
        if values:
            total += min(values)
    shared = set.intersection(*groups) if len(groups) > 1 else set()
    for k, v in shared:
        c = counts(k, v).get("all")
        if c is not None:
            total = min(total, c)
    return total


def demand_of(phrases: list[str], prompts: dict[str, int]) -> tuple[int, list[tuple[str, int]]]:
    seen, found = set(), []
    for p in phrases:
        k = compare_key(p)
        if k in prompts and k not in seen:
            seen.add(k)
            found.append((norm(p), prompts[k]))
    found.sort(key=lambda x: -x[1])
    return sum(n for _, n in found), found


# ----- inputs ------------------------------------------------------------------- #

def load_entries(path=ENTRIES) -> dict:
    return json.loads(Path(path).read_text("utf-8"))


def lint_candidate(base: pd.DataFrame, changes: pd.DataFrame) -> pd.DataFrame:
    lint = changes[changes["source"].str.startswith("lint")]
    return apply_rows(base, lint.to_dict(orient="records"))


def read_presets() -> list[dict]:
    p = pd.read_excel(WORLD_XLSX, sheet_name="id_presets")
    out = []
    for r in p.to_dict(orient="records"):
        tags = {}
        for part in str(r["tags"]).split(","):
            if "=" in part:
                k, v = part.split("=", 1)
                tags[k.strip()] = v.strip()
        terms = [t.strip() for t in str(r["terms_en"]).split("|")] if not is_empty(r["terms_en"]) else []
        out.append({"tags": tags, "name": str(r["name_en"]), "terms": [t for t in terms if t and t != "nan"]})
    return out


def prompt_counts() -> dict[str, int]:
    phrases = pd.read_excel(DEMAND_XLSX, sheet_name="all_phrases")
    out: dict[str, int] = {}
    for p, n in zip(phrases["phrase"], phrases["prompts"]):
        k = compare_key(p)
        out[k] = max(out.get(k, 0), int(n))
    return out


def relabel_map(entries: list[dict], df: pd.DataFrame, testset: list[dict]) -> dict:
    """(source, phrase) -> extra ids, for retrieval.run(also_expected=...)."""
    _, relabel = gap_phrases(entries, df, [], {compare_key(r["phrase"]) for r in testset if r["source"] != "gap"},
                             set())
    out = {}
    for r in testset:
        if r["source"] != "gap" and norm(r["phrase"]) in relabel:
            out[(r["source"], r["phrase"])] = relabel[norm(r["phrase"])]
    return out


# ----- report ------------------------------------------------------------------- #

def report(offline: bool = False) -> dict:
    data = load_entries()
    entries = data["rows"]
    base = pd.read_excel(BASE_SHEET)
    changes = read_changes()
    lint_rows = changes[changes["source"].str.startswith("lint")].to_dict(orient="records")
    lint_df = apply_rows(base, lint_rows)
    world = World(offline=offline)
    prompts = prompt_counts()
    presets = read_presets()
    testset = [r for r in load_testset()] if TESTSET.exists() else []
    others = [r for r in testset if r["source"] != "gap"]

    rows = [to_row(e, lint_df) for e in entries]
    check_rows(lint_df, rows)                              # alone, together, descriptors unique
    candidate = apply_rows(base, lint_rows + rows)         # lint and gap rows together on the base sheet
    descriptors = {compare_key(d) for cell in pd.concat([base["descriptors"], candidate["descriptors"]])
                   for d in split_items(cell, "descriptors")}
    tested = {compare_key(r["phrase"]) for r in others}
    pool, _ = gap_phrases(entries, lint_df, presets, tested, set())
    held = held_out_phrases(others) | {compare_key(p) for p in pool if gap_split(p) == "holdout"}
    bad = guard(entries, held, preset_names(entries, lint_df, candidate, presets))
    if bad:
        raise ValueError("descriptors that are held-out test phrases: " + "; ".join(bad))
    phrases, relabel = gap_phrases(entries, lint_df, presets, tested, descriptors)

    ranked = []
    for e, row in zip(entries, rows):
        parts = entry_parts(e)
        target = receiver(e, lint_df)
        if parts["tags"]:
            items, what = parts["tags"], "the tags it brings in"
        else:
            cell = candidate.loc[candidate["index"].astype(str) == target, "tags"]
            items, what = split_items(cell.iloc[0] if len(cell) else "", "tags"), "the receiving bundle's tags"
        uses = world_count(items, world.counts)
        asked, found = demand_of(e.get("answers", []) + parts["new_descriptors"] + parts["moved"], prompts)
        share = asked / DISTINCT_PROMPTS
        gain = share * uses
        names = sorted({p["name"] for p in presets if frozenset(p["tags"].items()) in set(alternatives(parts["tags"]))})
        evidence = []
        if parts["tags"]:
            evidence.append(f"taginfo: {world.describe(parts['tags'])}")
        if names:
            evidence.append(f"iD preset: {', '.join(names)}")
        evidence.append("users: " + (", ".join(f"'{p}' {n}" for p, n in found[:6]) +
                                     f" (sum {asked} of {DISTINCT_PROMPTS:,} distinct prompts)" if found else "none"))
        evidence.append(f"expected gain {gain:,.1f} = prompt share {share:.4f} x {uses:,} uses of {what}")
        if e.get("why"):
            evidence.append(e["why"])
        row["evidence"] = "; ".join(evidence)
        row["needs_import"] = world.needs_import(parts["tags"]) if parts["tags"] else ""
        new_name = split_items(e.get("descriptors", ""), "descriptors")[:1]
        ranked.append({"id": e["id"], "kind": e["kind"], "group": row["group"], "bundle": row["bundle_name"],
                       "new_bundle": new_name[0] if new_name else "", "prompts": asked, "prompt_share": round(share, 5), "world_uses": uses, "gain": round(gain, 2),
                       "needs_import": row["needs_import"], "answers": ", ".join(e.get("answers", []))})
    order = sorted(range(len(rows)), key=lambda n: (-ranked[n]["gain"], -ranked[n]["world_uses"], rows[n]["id"]))
    rows = [rows[n] for n in order]
    ranked = [dict(ranked[n], rank=k + 1) for k, n in enumerate(order)]
    write_changes(rows, SOURCE)

    gap_rows = [{"phrase": p, "source": "gap", "kind": "core", "split": gap_split(p), "expected_ids": ids,
                 "expected_imrs": []} for p, ids in sorted(phrases.items())]
    write_testset(others + gap_rows)

    tables = side_tables(entries, data.get("skipped", {}), testset=others, prompts=prompts, presets=presets)
    with pd.ExcelWriter(GAPS_XLSX, engine="openpyxl") as xl:
        pd.DataFrame(ranked).to_excel(xl, sheet_name="ranked", index=False)
        for name, table in tables.items():
            table.to_excel(xl, sheet_name=name, index=False)
    summary = {"rows": len(rows), "per_kind": pd.Series([r["kind"] for r in rows]).value_counts().to_dict(),
               "gap_phrases": pd.Series([r["split"] for r in gap_rows]).value_counts().to_dict(),
               "relabelled_phrases": len(relabel), "bundles_after": len(candidate)}
    print(json.dumps(summary, indent=1))
    return summary


def side_tables(entries, skipped: dict, testset: list[dict], prompts: dict, presets: list[dict]) -> dict:
    classified = pd.read_excel(DEMAND_XLSX, sheet_name="classified")
    split = {}
    for r in testset:
        split.setdefault(compare_key(r["phrase"]), set()).add(r["split"])
    handled: dict[str, list[str]] = defaultdict(list)
    brings: dict[tuple[str, str], list[str]] = defaultdict(list)
    for e in entries:
        parts = entry_parts(e)
        for p in e.get("answers", []) + parts["new_descriptors"] + parts["moved"]:
            handled[compare_key(p)].append(e["id"])
        for alt in alternatives(parts["tags"]):
            for kv in alt:
                brings[kv].append(e["id"])
    wm = classified[classified["class"].isin(["wrong", "missing"])].sort_values("prompts", ascending=False)
    wrong_missing = []
    for r in wm.to_dict(orient="records"):
        k = compare_key(r["phrase"])
        parts = split.get(k, set())
        verdict = skipped.get(r["phrase"], "")
        if not verdict and "holdout" in parts:
            verdict = "held-out test phrase: never written as a descriptor (decision 4)"
        if not verdict and not handled.get(k):
            verdict = "left: a brand or place name, a 'near X' phrase, or vague"
        wrong_missing.append({"phrase": r["phrase"], "prompts": r["prompts"], "class": r["class"],
                              "test_part": "/".join(sorted(parts)) or "not in the test", "judge_tag": r["judge_tag"],
                              "right_bundle": r["right_bundle"], "right_rank": r["right_rank"],
                              "handled_by": ", ".join(dict.fromkeys(handled.get(k, []))), "verdict": verdict})
    uncovered = pd.read_excel(WORLD_XLSX, sheet_name="top_uncovered")
    judged = defaultdict(int)
    for t, n in zip(classified["judge_tag"], classified["prompts"]):
        judged[str(t)] += int(n)
    rows = []
    for r in uncovered.to_dict(orient="records"):
        kv = (str(r["key"]), str(r["value"]))
        words = [w for p in presets if p["tags"] == {kv[0]: kv[1]} for w in [p["name"], *p["terms"]]]
        asked, _ = demand_of(words, prompts)
        rows.append({**{c: r[c] for c in ("key", "value", "count_all", "key_has_any_bundle", "deprecated")},
                     "judge_prompts": judged.get(f"{kv[0]}={kv[1]}", 0), "id_word_prompts": asked,
                     "handled_by": ", ".join(brings.get(kv, []))})
    not_osm = classified[classified["class"] == "not_osm"].sort_values("prompts", ascending=False)[
        ["phrase", "prompts", "users", "type", "non_en_share"]]
    return {"uncovered_demand": pd.DataFrame(rows), "wrong_missing": pd.DataFrame(wrong_missing), "not_osm": not_osm}


# ----- measure ------------------------------------------------------------------- #

def ranks_of(name: str, column: str = "rank_relabelled") -> dict[tuple[str, str], tuple[int, str]]:
    import csv
    out = {}
    with open(RETRIEVAL / f"{name}_ranks.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["split"] in ("dev", "all"):
                out[(r["source"], r["phrase"])] = (int(r.get(column) or r["rank"]), r["top_bundle"])
    return out


def dev(summary: dict, field: str) -> dict:
    return {k: v for k, v in summary.get(field, summary["scores"]).items() if k in DEV_KEYS}


def measure(groups: list[str] | None = None) -> dict:
    from . import retrieval
    from .lint import rank_value

    entries = load_entries()["rows"]
    base = pd.read_excel(BASE_SHEET)
    changes = read_changes()
    lint_df = lint_candidate(base, changes)
    gaps = changes[changes["source"].str.startswith(SOURCE)]
    testset = load_testset()
    also = relabel_map(entries, lint_df, testset)
    CANDIDATES.mkdir(parents=True, exist_ok=True)
    lint_path = CANDIDATES / "gaps_lint.xlsx"
    lint_df.to_excel(lint_path, index=False, sheet_name="SPOT_OSM-tag-bundles")
    results = {}
    for name, path in (("gaps_base", BASE_SHEET), ("gaps_lint", lint_path)):
        s = retrieval.run(str(path), name, also_expected=also)
        results[name] = {"strict": dev(s, "scores"), "relabelled": dev(s, "scores_relabelled")}
    ref, ref_ranks = results["gaps_lint"], ranks_of("gaps_lint")
    todo = groups or [g for g in GROUPS if g in set(gaps["group"])] + ["all"]
    for g in todo:
        part = gaps if g == "all" else gaps[gaps["group"] == g]
        path = CANDIDATES / f"gaps_{g}.xlsx"
        apply_rows(lint_df, part.to_dict(orient="records")).to_excel(path, index=False,
                                                                     sheet_name="SPOT_OSM-tag-bundles")
        s = retrieval.run(str(path), f"gaps_{g}", also_expected=also)
        strict, rel = dev(s, "scores"), dev(s, "scores_relabelled")
        cand_ranks = ranks_of(f"gaps_{g}")
        new_ids = {new_id(r["id"]) for r in part.to_dict(orient="records") if r["kind"] in ("split", "new_core")}
        better = [k for k, r in cand_ranks.items() if k in ref_ranks and rank_value(r[0]) > rank_value(ref_ranks[k][0])]
        worse = [k for k, r in cand_ranks.items() if k in ref_ranks and rank_value(r[0]) < rank_value(ref_ranks[k][0])]
        to_new = sum(1 for k in worse if cand_ranks[k][1] in new_ids)
        text = describe_delta(ref["strict"], strict, (len(better), len(worse), to_new), keys=DEV_KEYS)
        rel_parts = [f"{k.split('/')[0]} hit@1 {ref['relabelled'][k]['hit@1']:.3f}->{rel[k]['hit@1']:.3f}, "
                     f"MRR {ref['relabelled'][k]['mrr']:.3f}->{rel[k]['mrr']:.3f}"
                     for k in ("user/dev", "wiki/dev", "gold/dev") if k in rel and rel[k] != strict.get(k)]
        if rel_parts:
            text += "; relabelled: " + "; ".join(rel_parts)
        results[g] = {"rows": len(part), "strict": strict, "relabelled": rel, "better": len(better),
                      "worse": len(worse), "worse_to_new_bundle": to_new,
                      "worse_phrases": sorted(f"{s_}:{p}" for s_, p in worse)[:80], "text": text}
        print(f"{g}: {len(part)} rows; {text}")
    all_text = results.get("all", {}).get("text", "")
    for n, r in changes.iterrows():
        if r["source"].startswith(SOURCE) and r["group"] in results:
            text = f"on the lint candidate, group {r['group']}: {results[r['group']]['text']}"
            if all_text and r["group"] != "all":
                text += f" | all gap rows: {all_text}"
            changes.at[n, "trial_result"] = text
    write_changes(changes.to_dict(orient="records"), "", CHANGES_XLSX)
    (BUNDLES / "gaps_measure.json").write_text(json.dumps(results, indent=1, ensure_ascii=False), "utf-8")
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    r = sub.add_parser("report")
    r.add_argument("--offline", action="store_true", help="taginfo from the cache only")
    m = sub.add_parser("measure")
    m.add_argument("--group", nargs="*")
    args = parser.parse_args()
    if args.action == "report":
        report(offline=args.offline)
    else:
        measure(groups=args.group)


if __name__ == "__main__":
    main()
