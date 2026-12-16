"""Lint the bundle sheet and turn what it finds into change-list rows, measured on the retrieval test.

    python -m bundle_lab.lint report            # data/work/bundles/lint.xlsx + the lint rows of changes.xlsx
    python -m bundle_lab.lint measure           # each group of rows on the retrieval test (dev only) -> trial_result

Checks (`report`; inputs: the sheet, `world.xlsx` and `import_keys.xlsx` of session 3, the
embedding cache, the last retrieval ranks of the base sheet, `lint_fixes.json`):
- `format`: stray or double spaces, non-breaking spaces, empty items and duplicates (also
  differing in case only) in descriptors and tags, rows without an id -> clean-up rows;
  typographic characters (non-breaking hyphen, curly quotes) -> fix rows; descriptors with
  commas or parentheses, likely typos (a word used once, one edit away from a frequent word),
  upper case (kept: the index lowercases) -> findings, fixed by hand in `lint_fixes.json`.
- `duplicate_across`: one descriptor in several bundles, also after hyphens, plural -s and
  spelling, and pairs of descriptors of different bundles whose embeddings almost coincide
  (cosine >= 0.93; the tag search embeds each descriptor on its own).
- `search_misroute`: descriptors whose own search does not return their bundle first.
- `wildcard`: values '*', '**any**' or '***ANY***', which the query API matches literally (only
  '***any***' means "any value") -> fix rows.
- `deprecated` and `unused`: sheet tags that the wiki or iD deprecate, or with (almost) no use
  in taginfo -> fix rows where `lint_fixes.json` has a checked fix, else findings.
- `import`: bundles that the documented import can never match -> findings (the import
  proposal is session 6's).
- `long_list`: bundles with many descriptors and very long descriptors -> findings.
- `geometry`: `area/point` against taginfo's nodes / ways / relations of the bundle's tags
  -> fix rows where a core bundle has none (area for land-cover-like keys mapped mostly as
  ways, else point) or says 'area' for tags mapped as nodes >= 90% ('point'); 'point' for tags
  mapped as nodes <= 5% is only a finding, since taginfo does not tell closed areas from lines.
  Only data generation reads this column (`is_area` = "can contain other objects").
- `enhancer`: SPOT_bundle_enhancer's merge and split candidates, mapped from the old
  534-bundle ids through `index_old`, each with a verdict; the accepted splits are rows.

`measure` applies each group of lint rows (and all of them together) to the base sheet,
rebuilds the local index and scores the retrieval test; only the dev part (and the descriptor
floor) is read and written into the rows, as decision 4 of the plan asks.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import uuid
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd

from .changes import (BASE_SHEET, CHANGES_XLSX, ITEM_FIELDS, StaleRow, apply_rows, clean, is_empty, join_items,
                      new_id, read_changes, write_changes)
from .retrieval import compare_key

ROOT = Path(os.environ.get("SPOT_CHATBOT_DIR") or Path(__file__).resolve().parents[2] / "api" / "tools" / "chat")   # the chat scripts (data/work, spot_api.chat)
WORK = ROOT / "data" / "work"
BUNDLES = WORK / "bundles"
WORLD_XLSX = BUNDLES / "world.xlsx"
IMPORT_XLSX = BUNDLES / "import_keys.xlsx"
LINT_XLSX = BUNDLES / "lint.xlsx"
CANDIDATES = BUNDLES / "candidates"
RETRIEVAL = BUNDLES / "retrieval"
FIXES = Path(__file__).with_name("lint_fixes.json")
ENHANCER = Path(os.environ.get("SPOT_ENHANCER_REPORT", ROOT.parent / "SPOT_bundle_enhancer" / "second_ever_report"))
SOURCE = "lint"
GROUPS = ["cleanup", "descriptors", "tag_syntax", "deprecated", "unused", "geometry", "split", "source_file"]
TYPOGRAPHY = {"‑": "-", "‐": "-", "–": "-", "’": "'", "‘": "'", "“": '"', "”": '"'}
WILDCARD = "***any***"
LONG_LIST, LONG_DESCRIPTOR = 40, 6          # descriptors per bundle, words per descriptor
NEAR = 0.93                                  # cosine of "almost the same" descriptors
DEPRECATED_KEEP = 1000                       # a deprecated tag with this many uses stays (data still has it)
NAMESPACE = uuid.UUID("5d0c4b0e-6f0e-4d63-9a59-3f2c1b7a2e11")


# ----- reading -------------------------------------------------------------- #

def read_base(sheet=BASE_SHEET) -> pd.DataFrame:
    return pd.read_excel(sheet)


def raw_items(cell, field: str) -> list[str]:
    return [] if is_empty(cell) else str(cell).split(ITEM_FIELDS[field])


def bundle_name(row) -> str:
    items = [clean(x) for x in raw_items(row.get("descriptors"), "descriptors") if clean(x)]
    return items[0] if items else ""


def ref(df: pd.DataFrame, i: int) -> str:
    """A row's id, or 'row:<n>' for a row without one."""
    value = df.at[i, "index"]
    return f"row:{i}" if is_empty(value) else str(value)


def parse_tag(item: str) -> list[tuple[str, str, str]]:
    """'k=v AND k2~v2' -> [(k, op, v), ...]; bracket lists are kept as one value."""
    out = []
    for part in item.split(" AND "):
        m = re.match(r'\s*([^=~<>]+?)\s*([=~<>])\s*(.+?)\s*$', part)
        if m:
            out.append((m.group(1), m.group(2), m.group(3)))
    return out


# ----- format ------------------------------------------------------------------ #

def cleaned_cell(cell, field: str) -> tuple[str, list[str]]:
    """The cell written cleanly, and what was wrong with it."""
    problems, out, seen = [], [], set()
    items = raw_items(cell, field)
    for n, item in enumerate(items):
        c = clean(item)
        if not c:
            problems.append("empty item")
            continue
        # tags are written "k=v, k=v": one space after a comma is the separator, not a stray space
        allowed = item[1:] if field == "tags" and n and item.startswith(" ") else item
        if allowed != allowed.strip(" "):
            problems.append(f"stray spaces: '{item}'")
        if "\xa0" in item or "  " in item.strip():
            problems.append(f"double or non-breaking space: '{c}'")
        low = c.lower()
        if low in seen:
            problems.append(f"duplicate: '{c}'")
            continue
        seen.add(low)
        out.append(c)
    if field == "tags" and isinstance(cell, str) and ",," in cell.replace(" ", ""):
        problems.append("double comma")
    return join_items(out, field), problems


def typography_fixes(item: str) -> str:
    return "".join(TYPOGRAPHY.get(ch, ch) for ch in item)


def singular(phrase: str) -> str:
    words = phrase.split()
    if not words:
        return phrase
    last = words[-1]
    for suffix, repl in (("ies", "y"), ("ses", "s"), ("xes", "x"), ("ches", "ch"), ("shes", "sh"), ("s", "")):
        if last.endswith(suffix) and len(last) > 3 and not last.endswith("ss"):
            last = last[: -len(suffix)] + repl
            break
    return " ".join(words[:-1] + [last])


def one_edit(a: str, b: str) -> bool:
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [k for k in range(len(a)) if a[k] != b[k]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                                  and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    return any(long_[:k] + long_[k + 1:] == short for k in range(len(long_)))


def likely_typos(descriptors_by_row: dict[int, list[str]]) -> list[tuple[int, str, str, str]]:
    """(row, descriptor, word, near word): a word used once, one edit away from a word used >= 3 times
    that is not just its plural."""
    count, where = Counter(), defaultdict(list)
    for i, ds in descriptors_by_row.items():
        for d in ds:
            for w in re.findall(r"[^\W\d_]+", d.lower()):
                count[w] += 1
                where[w].append((i, d))
    frequent = [w for w, c in count.items() if c >= 3 and len(w) >= 4]
    out = []
    for w, c in count.items():
        if c != 1 or len(w) < 5:
            continue
        near = [f for f in frequent if one_edit(w, f) and singular(w) != f and singular(f) != w]
        if near:
            i, d = where[w][0]
            out.append((i, d, w, near[0]))
    return out


# ----- the world ---------------------------------------------------------------- #

class World:
    """Counts and classes from session 3's workbooks, plus cached taginfo lookups for new tags."""

    def __init__(self, offline: bool = False):
        from .imports import LOCAL_2024_LIST, SCRIPT_LIST, classify, read_keys
        from .world import TAGINFO_CACHE, Fetcher
        tags = pd.read_excel(WORLD_XLSX, sheet_name="sheet_tags")
        self.tags = {(r["key"], str(r["value"])): r for r in tags.to_dict(orient="records")}
        self.keys = {r["key"]: r for r in pd.read_excel(WORLD_XLSX, sheet_name="sheet_keys").to_dict(orient="records")}
        self.deprecated = pd.read_excel(WORLD_XLSX, sheet_name="deprecated_sheet_tags")
        self.unused = pd.read_excel(WORLD_XLSX, sheet_name="unused_sheet_tags")
        self.blocked = pd.read_excel(IMPORT_XLSX, sheet_name="blocked_bundles")
        self.script, self.local = read_keys(SCRIPT_LIST), read_keys(LOCAL_2024_LIST)
        self._classify = classify
        self.fetch = Fetcher(TAGINFO_CACHE, offline=offline)

    def import_class(self, key: str) -> str:
        return self._classify(key, self.script, self.local)

    def counts(self, key: str, value: str) -> dict:
        r = self.tags.get((key, value))
        if r is not None:
            return {"all": int(r["count_all"]), "nodes": int(r["nodes"]), "ways": int(r["ways"]),
                    "relations": int(r["relations"])}
        from .world import TAGINFO
        try:
            data = self.fetch.get(f"{TAGINFO}/tag/stats", {"key": key, "value": value})["data"]
        except FileNotFoundError:
            return {}
        return {s["type"]: s["count"] for s in data}

    def describe(self, items: list[str]) -> str:
        parts = []
        for item in items:
            for k, op, v in parse_tag(item):
                if op == "=" and not v.startswith("[") and "*" not in v:
                    c = self.counts(k, v)
                    parts.append(f"{k}={v} {c.get('all', '?'):,}" if c else f"{k}={v} ?")
        return "; ".join(dict.fromkeys(parts))

    def needs_import(self, items: list[str]) -> str:
        keys = []
        for item in items:
            for k, _, _ in parse_tag(item):
                for key in re.findall(r'"([^"]+)"', k) or [k]:
                    if self.import_class(key) != "kept" and key not in keys:
                        keys.append(key)
        return ", ".join(f"{k} ({self.import_class(k)})" for k in keys)


# ----- report -------------------------------------------------------------------- #

def finding(check, df, i, item, detail, action="") -> dict:
    return {"check": check, "bundle_index": ref(df, i) if i is not None else "", "sheet_row": i,
            "bundle_name": bundle_name(df.loc[i]) if i is not None else "", "item": item, "detail": detail,
            "action": action}


def row(group, kind, bundle, name, field, before, after, evidence, risk, check, target="", needs_import="") -> dict:
    return {"group": group, "kind": kind, "bundle_index": bundle, "bundle_name": name, "field": field,
            "before": before, "after": after, "target_index": target, "evidence": evidence,
            "needs_import": needs_import, "needs_query": "", "risk": risk, "source": f"{SOURCE}:{check}",
            "trial_result": "", "team_decision": ""}


def geometry_share(df: pd.DataFrame, i: int, world: World) -> tuple[float | None, int, str]:
    """Share of nodes over the bundle's concrete tags (an AND group counts by its rarest member),
    the total, and the key with the most uses."""
    nodes = total = 0
    best_key, best = "", -1
    for item in raw_items(df.at[i, "tags"], "tags"):
        item = clean(item)
        if not item or "[" in item:
            continue
        members = [(k, v) for k, op, v in parse_tag(item) if op == "=" and "*" not in v]
        stats = [world.tags.get((k, v)) for k, v in members]
        stats = [s for s in stats if s is not None]
        if not stats:
            continue
        s = min(stats, key=lambda r: r["count_all"])
        n, a = int(s["nodes"]), int(s["nodes"]) + int(s["ways"]) + int(s["relations"])
        nodes, total = nodes + n, total + a
        if a > best:
            best, best_key = a, s["key"]
    return (nodes / total if total else None), total, best_key


def enhancer_candidates(df: pd.DataFrame) -> list[dict]:
    """The enhancer's merge and split suggestions with today's bundles and a verdict."""
    by_old = {int(r["index_old"]): i for i, r in df.iterrows() if r["index_old"] == r["index_old"]}
    verdicts = json.loads(FIXES.read_text("utf-8")).get("enhancer_verdicts", {})
    out = []
    merge_file, split_file = ENHANCER / "merge_suggestions.csv", ENHANCER / "split_suggestions.csv"
    if merge_file.exists():
        for r in pd.read_csv(merge_file).to_dict(orient="records"):
            a, b = int(r["bundle1_index"]), int(r["bundle2_index"])
            now = [by_old.get(a), by_old.get(b)]
            key = f"merge {a}+{b}"
            default = ("already merged: one of the two old bundles is gone from the sheet"
                       if None in now else "rejected: two different objects")
            out.append({"candidate": key, "kind": "merge", "old_index": f"{a}, {b}",
                        "bundles": ", ".join(ref(df, i) for i in now if i is not None),
                        "names": " + ".join(bundle_name(df.loc[i]) for i in now if i is not None),
                        "enhancer_reason": str(r.get("reasoning", ""))[:200],
                        "verdict": verdicts.get(key, default)})
    if split_file.exists():
        for r in pd.read_csv(split_file).to_dict(orient="records"):
            o = int(r["bundle_index"])
            i = by_old.get(o)
            key = f"split {o}"
            default = ("gone from the sheet" if i is None else
                       "not proposed: the enhancer's only reason is that the tags span several keys, which "
                       "is how the sheet lists alternative taggings of one object")
            out.append({"candidate": key, "kind": "split", "old_index": str(o),
                        "bundles": ref(df, i) if i is not None else "",
                        "names": bundle_name(df.loc[i]) if i is not None else "",
                        "enhancer_reason": str(r.get("reason", "")),
                        "verdict": verdicts.get(key, default)})
    return out


def report(sheet=BASE_SHEET, out=LINT_XLSX, ranks=RETRIEVAL / "base_ranks.csv", offline: bool = False) -> dict:
    df = read_base(sheet)
    world = World(offline=offline)
    fixes = json.loads(FIXES.read_text("utf-8"))["rows"]
    index_of = {ref(df, i): i for i in df.index}
    findings, rows = [], []
    curated_items = {(f["bundle"], f.get("field", ""), clean(x))
                     for f in fixes for x in str(f.get("before", "")).split(ITEM_FIELDS.get(f.get("field"), "|"))}

    # format: clean-up rows (whole cell), missing ids
    for i in df.index:
        for field in ("descriptors", "tags"):
            cell = df.at[i, field]
            if is_empty(cell):
                continue
            new, problems = cleaned_cell(cell, field)
            if problems and new != cell:
                for p in problems:
                    findings.append(finding("format", df, i, field, p, "clean-up row"))
                rows.append(row("cleanup", "fix", ref(df, i), bundle_name(df.loc[i]), field, cell, new,
                                "; ".join(dict.fromkeys(problems)), "low", "format"))
        if is_empty(df.at[i, "index"]) and not is_empty(df.at[i, "descriptors"]):
            new_id = str(uuid.uuid5(NAMESPACE, f"missing-id/{clean(df.at[i, 'descriptors'])}"))
            findings.append(finding("format", df, i, "index", "row without an id", "fix row"))
            rows.append(row("cleanup", "fix", f"row:{i}", bundle_name(df.loc[i]), "index", "", new_id,
                            "the row has no id; the tag search would index it under 'nan'", "low", "format"))

    # descriptors: typography, commas, parentheses, upper case, typos
    by_row = {i: [clean(x) for x in raw_items(df.at[i, "descriptors"], "descriptors") if clean(x)] for i in df.index}
    upper = 0
    for i, ds in by_row.items():
        typo_items = [d for d in ds if typography_fixes(d) != d]
        if typo_items:
            # a fixed spelling that the bundle already has (any case) is dropped, not written twice
            others = {d.lower() for d in ds if d not in typo_items}
            fixed = [typography_fixes(d) for d in typo_items if typography_fixes(d).lower() not in others]
            rows.append(row("descriptors", "fix", ref(df, i), bundle_name(df.loc[i]), "descriptors",
                            "|".join(typo_items), "|".join(fixed),
                            "typographic characters (non-breaking hyphen, curly quotes): users type - and '"
                            + ("" if len(fixed) == len(typo_items) else "; a fixed spelling the bundle already "
                               "has is dropped"),
                            "low", "format"))
            for d in typo_items:
                findings.append(finding("format", df, i, d, "typographic character", "fix row"))
        for d in ds:
            if re.search(r"[,;()\[\]]", d):
                handled = (ref(df, i), "descriptors", d) in curated_items or any(
                    d in str(f.get("before", "")) and f["bundle"] == ref(df, i) for f in fixes)
                findings.append(finding("format", df, i, d, "comma, semicolon or parentheses in a descriptor",
                                        "fixed in lint_fixes.json" if handled else "kept"))
            if any(ord(ch) > 127 for ch in typography_fixes(d)):
                findings.append(finding("format", df, i, d, "accented or non-Latin letters", "kept (a real spelling)"))
        upper += any(d != d.lower() for d in ds)
    for i, d, w, near in likely_typos(by_row):
        handled = any(f["bundle"] == ref(df, i) and d.lower() in str(f.get("before", "")).lower() for f in fixes)
        findings.append(finding("format", df, i, d, f"possible typo: '{w}' (near '{near}')",
                                "fixed in lint_fixes.json" if handled else "checked by hand: kept"))

    # one descriptor in several bundles
    owners = defaultdict(set)
    for i, ds in by_row.items():
        for d in ds:
            owners[singular(compare_key(typography_fixes(d)))].add(i)
    for key, rows_ in sorted(owners.items()):
        if len(rows_) > 1:
            for i in sorted(rows_):
                findings.append(finding("duplicate_across", df, i, key,
                                        f"same descriptor (after hyphens, case, plural -s) in rows {sorted(rows_)}"))
    for pair in near_duplicates(df, by_row):
        cos, a, ia, b, ib = pair
        findings.append(finding("duplicate_across", df, ia, a,
                                f"embedding cosine {cos:.3f} with '{b}' of row {ib} ({bundle_name(df.loc[ib])})"))

    # the search sends a descriptor elsewhere
    misrouted = 0
    if Path(ranks).exists():
        with open(ranks, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["source"] == "descriptors" and r["rank"] != "1":
                    misrouted += 1
                    findings.append(finding("search_misroute", df, None, r["phrase"],
                                            f"rank {r['rank']}, top bundle {r['top_bundle']}"))

    # wildcards written in another way
    for i in df.index:
        for item in raw_items(df.at[i, "tags"], "tags"):
            item = clean(item)
            parts = parse_tag(item)
            bad = [(k, op, v) for k, op, v in parts if v in ("*", "**any**") or (v.lower() == WILDCARD and v != WILDCARD)]
            if not bad:
                continue
            if (ref(df, i), "tags", item) in curated_items:
                findings.append(finding("wildcard", df, i, item, "wildcard written as '*' / '**any**'",
                                        "fixed in lint_fixes.json"))
                continue
            new = " AND ".join(f"{k}{op}{WILDCARD if (k, op, v) in bad else v}" for k, op, v in parts)
            keys = [k for k, _, _ in bad]
            evidence = (f"the query API reads only {WILDCARD} as 'any value' (osmquery construct_where_clause); "
                        f"'{bad[0][2]}' is matched literally, so this alternative matches nothing; key uses: "
                        + "; ".join(f"{k} {world.keys.get(k, {}).get('count_all', '?'):,}" for k in keys))
            findings.append(finding("wildcard", df, i, item, "wildcard written as '*' / '**any**' / upper case",
                                    "fix row"))
            rows.append(row("tag_syntax", "fix", ref(df, i), bundle_name(df.loc[i]), "tags", item, new, evidence,
                            "medium", "wildcard", needs_import=world.needs_import([new])))

    # deprecated and unused tags: findings for every one, rows from lint_fixes.json
    for r in world.deprecated.to_dict(orient="records"):
        tag = f"{r['key']}={r['value']}"
        dep_rows = [f for f in fixes if f["group"] == "deprecated"]
        quoted = f'"{r["value"]}"'

        def removes(f):
            before, after = str(f.get("before", "")), str(f.get("after", ""))
            return ((tag in before and tag not in after)
                    or (before.startswith(r["key"] + "=") and quoted in before and quoted not in after))
        if any(removes(f) for f in dep_rows):
            action = "fix row: removed"
        elif any(tag in str(f.get("why", "")) for f in dep_rows):
            action = f"kept ({int(r['count_all']):,} uses), see the fix row of the bundle"
        elif r["count_all"] >= DEPRECATED_KEEP:
            action = f"kept: {int(r['count_all']):,} uses"
        else:
            action = "kept: one combination of a key/value list of the bundle"
        for bid in str(r["bundle_ids"]).split(","):
            i = index_of.get(bid.strip())
            findings.append(finding("deprecated", df, i, tag, f"{r['deprecated']}; replacement: "
                                    f"{'' if is_empty(r['replacement']) else r['replacement']}; "
                                    f"uses {int(r['count_all']):,}", action))
    for r in world.unused.to_dict(orient="records"):
        tag = f"{r['key']}={r['value']}"
        handled = any(f["group"] in ("unused", "tag_syntax", "deprecated") and tag in str(f.get("before", ""))
                      for f in fixes) or r["value"] in ("*", "**any**")
        for bid in str(r["bundle_ids"]).split(","):
            i = index_of.get(bid.strip())
            note = ("fix row" if handled else
                    "kept: a combination of a key/value list" if i is not None and f'"{r["key"]}"' in str(df.at[i, "tags"])
                    else "kept: rare but real")
            findings.append(finding("unused", df, i, tag, f"{int(r['count_all'])} uses", note))

    # curated rows (deprecated, unused, descriptors, tag syntax, split)
    for f in fixes:
        if f.get("field") == "source_file":
            note = row(f["group"], f["kind"], "", "", "source_file", f["before"], f["after"], f["why"], "low",
                       f"{f['group']} (hand-checked)")
            note["trial_result"] = "no sheet change"
            rows.append(note)
            continue
        i = index_of.get(f["bundle"])
        if i is None:
            raise StaleRow(f"lint_fixes.json: bundle {f['bundle']} ({f.get('name')}) not in {sheet}")
        field = f.get("field", "bundle")
        after_items = []
        if field == "tags":
            after_items = [clean(x) for x in str(f.get("after", "")).split(",") if clean(x)]
        elif f["kind"] == "split":
            block = dict(line.split(":", 1) for line in f["after"].splitlines() if ":" in line)
            after_items = [clean(x) for x in block.get("tags", "").split(",") if clean(x)]
        evidence = f["why"]
        before_items = [clean(x) for x in str(f.get("before", "")).split(",") if clean(x)] if field == "tags" else []
        counted = world.describe(before_items + after_items + f.get("check", []))
        if counted:
            evidence += f". taginfo: {counted}"
        # removing a tag with (almost) no use, or one whose replacement the bundle has, changes little;
        # a new or replaced tag changes what matches
        risk = {"fix": "medium" if field == "tags" else "low", "split": "medium"}.get(f["kind"], "medium")
        if field == "tags" and not f.get("after"):
            risk = "low"
        rows.append(row(f["group"], f["kind"], f["bundle"], bundle_name(df.loc[i]),
                        "bundle" if f["kind"] == "split" else field, f.get("before", ""), f.get("after", ""),
                        evidence, risk, f"{f['group']} (hand-checked)", target=f.get("target", ""),
                        needs_import=world.needs_import(after_items)))

    # import: bundles that never match
    for r in world.blocked.to_dict(orient="records"):
        i = index_of.get(str(r["bundle_id"]))
        findings.append(finding("import", df, i, r["tags"][:120], f"status {r['status']}; blocked under the 47-key "
                                f"list {r['blocked_script_2023']}, under the 2024 list {r['blocked_local_2024']}",
                                "import proposal (session 6)"))

    # long lists and long descriptors
    for i, ds in by_row.items():
        if len(ds) > LONG_LIST:
            findings.append(finding("long_list", df, i, f"{len(ds)} descriptors",
                                    "each descriptor is embedded on its own, so no embedding is blurred; a long "
                                    "list takes more of the 10 kNN slots and is hard to review", "kept"))
        for d in ds:
            if len(d.split()) >= LONG_DESCRIPTOR:
                findings.append(finding("long_list", df, i, d, f"{len(d.split())} words", "kept"))

    # geometry
    geo_rows = 0
    for i in df.index:
        kind = clean(df.at[i, "core/prop"])
        if "core" not in kind:
            continue
        share, total, key = geometry_share(df, i, world)
        current = "" if is_empty(df.at[i, "area/point"]) else clean(df.at[i, "area/point"])
        if share is None:
            if not current:
                findings.append(finding("geometry", df, i, "", "no area/point and no countable tag", "kept"))
            continue
        line = key in LINE_KEYS
        proposal = None
        if not current:
            proposal = "area" if share < 0.5 and key in AREA_KEYS else "point"
        elif current == "area" and share >= 0.9:
            proposal = "point"
        elif current == "point" and share <= 0.05:
            findings.append(finding("geometry", df, i, current, f"taginfo: {share:.0%} of {total:,} objects are "
                                    f"nodes (main key {key}); ways and relations may be lines, so not proposed",
                                    "kept"))
        if proposal and proposal != current:
            geo_rows += 1
            evidence = (f"taginfo: {share:.0%} of {total:,} objects with the bundle's tags are nodes "
                        f"(main key {key}{', a key mostly on lines' if line else ''}); 'area' marks objects that can "
                        f"contain others in data generation")
            findings.append(finding("geometry", df, i, current or "(empty)", evidence, f"fix row: {proposal}"))
            rows.append(row("geometry", "fix", ref(df, i), bundle_name(df.loc[i]), "area/point", current, proposal,
                            evidence, "low", "geometry"))

    # the enhancer's candidates
    enhancer = enhancer_candidates(df)

    # ids, write
    order = {g: n for n, g in enumerate(GROUPS)}
    rows.sort(key=lambda r: order.get(r["group"], 99))
    for n, r in enumerate(rows, 1):
        r["id"] = f"L{n:03d}"
    check_rows(df, rows)
    write_changes(rows, SOURCE)
    find_df = pd.DataFrame(findings)
    summary = {
        "bundles": len(df), "findings": len(findings), "rows": len(rows),
        "findings_per_check": find_df["check"].value_counts().to_dict(),
        "rows_per_group": dict(Counter(r["group"] for r in rows)),
        "rows_per_kind": dict(Counter(r["kind"] for r in rows)),
        "bundles_with_upper_case": upper, "descriptors_misrouted_by_search": misrouted,
        "geometry_rows": geo_rows,
        "enhancer": dict(Counter(e["verdict"].split(":")[0] for e in enhancer)),
    }
    with pd.ExcelWriter(out, engine="openpyxl") as xl:
        pd.DataFrame([{"figure": k, "value": json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else v}
                      for k, v in summary.items()]).to_excel(xl, sheet_name="summary", index=False)
        find_df.to_excel(xl, sheet_name="findings", index=False)
        pd.DataFrame(enhancer).to_excel(xl, sheet_name="enhancer", index=False)
    return summary


AREA_KEYS = {"landuse", "leisure", "natural", "water", "place", "boundary", "military", "wetland", "landcover"}
LINE_KEYS = {"highway", "railway", "waterway", "barrier", "aerialway", "route", "cycleway", "sidewalk", "power",
             "busway", "piste:type", "lanes", "maxspeed", "oneway", "bridge", "tunnel", "natural"}


def near_duplicates(df: pd.DataFrame, by_row: dict[int, list[str]], threshold: float = NEAR) -> list[tuple]:
    """Descriptor pairs of different bundles with almost the same embedding (cached vectors only)."""
    import numpy as np
    keys_file, vec_file = BUNDLES / "emb" / "keys.json", BUNDLES / "emb" / "vectors.npy"
    if not keys_file.exists():
        return []
    keys = json.loads(keys_file.read_text("utf-8"))
    vectors = np.load(vec_file)
    position = {k: n for n, k in enumerate(keys)}
    names, owner = [], []
    for i, ds in by_row.items():
        for d in ds:
            if d.lower() in position:
                names.append(d)
                owner.append(i)
    x = vectors[[position[n.lower()] for n in names]].astype("float32")
    x /= np.linalg.norm(x, axis=1, keepdims=True)
    owner = np.array(owner)
    pairs = []
    for start in range(0, len(x), 1000):
        sims = x[start:start + 1000] @ x.T
        for a, b in zip(*np.where(sims >= threshold)):
            a += start
            if a < b and owner[a] != owner[b]:
                pairs.append((float(sims[a - start, b]), names[a], int(owner[a]), names[b], int(owner[b])))
    return sorted(pairs, reverse=True)


def check_rows(df: pd.DataFrame, rows: list[dict]) -> None:
    """Every row must apply on its own, and all together; the result must keep descriptors unique."""
    for r in rows:
        apply_rows(df, [r])
    result = apply_rows(df, rows)
    seen: dict[str, int] = {}
    for i, cell in result["descriptors"].items():
        for d in raw_items(cell, "descriptors"):
            key = clean(d).lower()
            if key in seen:
                where = "in two bundles" if seen[key] != i else "twice in one bundle (the index lowercases)"
                raise ValueError(f"after all rows, '{key}' is {where}")
            seen[key] = i


# ----- measure --------------------------------------------------------------------- #

DEV_KEYS = ("gold/dev", "gold_hand/dev", "user/dev", "wiki/dev", "descriptors/all")


def dev_scores(summary: dict, keys=DEV_KEYS, field: str = "scores") -> dict:
    return {k: v for k, v in summary.get(field, summary["scores"]).items() if k in keys}


def dev_ranks(name: str) -> dict[tuple[str, str], tuple[int, str]]:
    """(source, phrase) -> (rank, top bundle) for the dev part."""
    out = {}
    with open(RETRIEVAL / f"{name}_ranks.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["split"] == "dev":
                out[(r["source"], r["phrase"])] = (int(r["rank"]), r["top_bundle"])
    return out


def describe_delta(base: dict, cand: dict, moved: tuple[int, ...], keys=DEV_KEYS) -> str:
    parts = []
    for key in keys:
        if key in base and key in cand:
            b, c = base[key], cand[key]
            parts.append(f"{key.split('/')[0]} hit@1 {b['hit@1']:.3f}->{c['hit@1']:.3f}, "
                         f"MRR {b['mrr']:.3f}->{c['mrr']:.3f}" + (f" (n {b['n']}->{c['n']})" if b["n"] != c["n"] else ""))
    text = "; ".join(parts) + f"; dev phrases ranked better {moved[0]}, worse {moved[1]}"
    if len(moved) > 2 and moved[2]:
        text += (f" (of the worse, {moved[2]} now find first a bundle these rows split off or add: the test "
                 f"still expects the old bundle)")
    return text


def measure(sheet=BASE_SHEET, groups: list[str] | None = None) -> dict:
    from . import retrieval

    base_df = read_base(sheet)
    changes = read_changes()
    lint = changes[changes["source"].str.startswith(SOURCE)]
    todo = [g for g in GROUPS if g in set(lint["group"]) and g != "source_file"] if not groups else groups
    CANDIDATES.mkdir(parents=True, exist_ok=True)
    base = retrieval.run(str(sheet), "lint_base")
    base_dev, base_ranks = dev_scores(base), dev_ranks("lint_base")
    results = {"base": base_dev}
    runs = [(g, lint[lint["group"] == g]) for g in todo] + ([("all", lint)] if not groups else [])
    for g, part in runs:
        candidate = CANDIDATES / f"lint_{g}.xlsx"
        apply_rows(base_df, part.to_dict(orient="records")).to_excel(candidate, index=False,
                                                                      sheet_name="SPOT_OSM-tag-bundles")
        summary = retrieval.run(str(candidate), f"lint_{g}")
        cand_dev, cand_ranks = dev_scores(summary), dev_ranks(f"lint_{g}")
        new_ids = {new_id(r["id"]) for r in part.to_dict(orient="records")
                   if r["kind"] in ("split", "new_core", "new_property")}
        better = [k for k, r in cand_ranks.items() if k in base_ranks and rank_value(r[0]) > rank_value(base_ranks[k][0])]
        worse = [k for k, r in cand_ranks.items() if k in base_ranks and rank_value(r[0]) < rank_value(base_ranks[k][0])]
        to_new = sum(1 for k in worse if cand_ranks[k][1] in new_ids)
        results[g] = {"scores": cand_dev, "better": len(better), "worse": len(worse), "worse_to_new_bundle": to_new,
                      "rows": len(part), "text": describe_delta(base_dev, cand_dev, (len(better), len(worse), to_new))}
        print(f"{g}: {len(part)} rows; {results[g]['text']}")
    all_text = results.get("all", {}).get("text", "")
    for n, r in changes.iterrows():
        if r["source"].startswith(SOURCE) and r["group"] in results:
            text = f"group {r['group']}: {results[r['group']]['text']}"
            if all_text:
                text += f" | all lint rows: {all_text}"
            changes.at[n, "trial_result"] = text
    write_changes(changes.to_dict(orient="records"), "", CHANGES_XLSX)
    (BUNDLES / "lint_measure.json").write_text(json.dumps(results, indent=1), "utf-8")
    return results


def rank_value(rank: int) -> float:
    return 1 / rank if rank else 0.0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    r = sub.add_parser("report")
    r.add_argument("--sheet", default=str(BASE_SHEET))
    r.add_argument("--offline", action="store_true", help="taginfo from the cache only")
    m = sub.add_parser("measure")
    m.add_argument("--group", nargs="*")
    args = parser.parse_args()
    if args.action == "report":
        print(json.dumps(report(args.sheet, offline=args.offline), indent=1, ensure_ascii=False))
    else:
        measure(groups=args.group)


if __name__ == "__main__":
    main()
