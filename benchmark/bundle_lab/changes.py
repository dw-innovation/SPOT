"""The change list: proposed edits to the bundle sheet, one row each, and the engine that applies them.

    python -m bundle_lab.changes summary                       # rows per kind, group and source
    python -m bundle_lab.changes apply --out data/work/bundles/candidates/x.xlsx [--group g ...] [--source s]

Every proposal of the plan is a row of `data/work/bundles/changes.xlsx` (sheet `changes`, columns
`COLUMNS`). Sessions write their own rows (`source` says which tool wrote them) and leave the
others alone; `team_decision` stays empty for the team.

How a row edits a sheet (`apply_rows`):
- `field` descriptors or tags (kinds fix, descriptor_add, descriptor_remove): `before` and `after`
  are lists of items ("|" between descriptors, "," between tags). Every item equal to one in
  `before` is removed and the `after` items take its place (item by item when both lists are
  equally long, else all where the first one was), unless already there. `before` empty adds,
  `after` empty removes. Items compare after collapsing spaces; a cell that a row edits is
  written back with clean separators and without exact duplicates. A row whose `before` is the
  whole cell exactly as it stands (a clean-up row) replaces the cell with `after`.
- `descriptor_move`: the `before` descriptors leave `bundle_index` and join `target_index`.
- other fields (area/point, core/prop, index): `before` must equal the cell, `after` replaces it.
- `remove`: the bundle goes. `merge`: `bundle_index` joins `target_index` (descriptors and tags
  added there) and goes.
- `split`: the `before` descriptors leave `bundle_index` for a new bundle described in `after`
  ("descriptors: ...", "tags: ...", optional "area/point: ...", "core/prop: ..." lines); its tags
  leave the old bundle too. `new_core` / `new_property`: a new bundle from `after` alone. A new
  bundle's id is a UUID derived from the row id, so the same list gives the same sheet.
- `field` source_file: a note about another file (no sheet change), skipped.

A row whose `before` is not found raises `StaleRow`, so an outdated list never applies silently.
"""

from __future__ import annotations

import argparse
import os
import uuid
from collections import Counter
from pathlib import Path

import pandas as pd

ROOT = Path(os.environ.get("SPOT_CHATBOT_DIR") or Path(__file__).resolve().parents[2] / "api" / "tools" / "chat")   # the chat scripts (data/work, spot_api.chat)
WORK = ROOT / "data" / "work" / "bundles"
CHANGES_XLSX = WORK / "changes.xlsx"
BASE_SHEET = WORK / "base.xlsx"

COLUMNS = ["id", "kind", "group", "bundle_index", "bundle_name", "field", "before", "after", "target_index",
           "evidence", "needs_import", "needs_query", "risk", "source", "trial_result", "trial_verdict",
           "team_decision"]
KINDS = {"fix", "remove", "split", "merge", "new_core", "new_property",
         "descriptor_add", "descriptor_remove", "descriptor_move"}
ITEM_FIELDS = {"descriptors": "|", "tags": ","}
CELL_FIELDS = {"area/point", "core/prop", "index"}
NAMESPACE = uuid.UUID("5d0c4b0e-6f0e-4d63-9a59-3f2c1b7a2e11")

COLUMN_HELP = {
    "id": "row id (L... lint, session 4; later sessions use their own prefix)",
    "kind": "fix, remove, split, merge, new_core, new_property, descriptor_add, descriptor_remove, descriptor_move",
    "group": "the group the row was measured with on the retrieval test",
    "bundle_index": "the bundle's id (UUID) in the base sheet; empty for new bundles",
    "bundle_name": "the bundle's first descriptor, for reading only",
    "field": "descriptors, tags, area/point, core/prop, index, bundle (whole bundle) or source_file (no sheet change)",
    "before": "the items (descriptors: | between them; tags: , between them) or the cell value that goes",
    "after": "what comes in their place (for split / new_*: 'descriptors: ...' and 'tags: ...' lines)",
    "target_index": "descriptor_move and merge: the bundle that receives",
    "evidence": "taginfo counts, wiki / iD, user prompts (counts only), retrieval ranks",
    "needs_import": "keys of the new tags that the documented import does not keep (class from import_keys.xlsx)",
    "needs_query": "new query logic the row needs (empty: none)",
    "risk": "low (no effect on matching), medium (changes what matches), high (changes meaning)",
    "source": "the tool and check that wrote the row",
    "trial_result": "the group's retrieval figures, dev part only (base -> candidate)",
    "trial_verdict": "the trial's keep / drop for the row and why (session 7, `bundle_lab.trial`)",
    "team_decision": "for the team: accept / reject / change",
}


class StaleRow(ValueError):
    """A row's `before` is not in the sheet (the list or the sheet changed since it was written)."""


def clean(text) -> str:
    return " ".join(str(text).split()) if isinstance(text, str) or text == text else ""


def is_empty(value) -> bool:
    return value is None or (isinstance(value, float) and value != value) or str(value).strip() == ""


def split_items(cell, field: str) -> list[str]:
    if is_empty(cell):
        return []
    return [clean(x) for x in str(cell).split(ITEM_FIELDS[field]) if clean(x)]


def join_items(items: list[str], field: str) -> str:
    return ("|" if field == "descriptors" else ", ").join(items)


def edit_items(items: list[str], before: list[str], after: list[str]) -> list[str]:
    """Remove every item in `before` and put `after` in its place: item by item when both lists
    have the same length, else all of `after` where the first `before` item was (at the end when
    `before` is empty). Items are cleaned and exact duplicates dropped."""
    gone = [clean(b) for b in before]
    missing = [g for g in gone if g not in {clean(i) for i in items}]
    if missing:
        raise StaleRow(f"{missing} not in the cell")
    pairwise = dict(zip(gone, (clean(a) for a in after))) if gone and len(gone) == len(after) else None
    after = [clean(a) for a in after if clean(a)]
    out: list[str] = []
    inserted = False
    for item in (clean(i) for i in items):
        if item in gone:
            new = [pairwise[item]] if pairwise is not None else ([] if inserted else after)
            inserted = True
            out.extend(a for a in new if a and a not in out)
        elif item and item not in out:
            out.append(item)
    if not inserted:
        out.extend(a for a in after if a not in out)
    return out


def parse_block(text: str) -> dict[str, str]:
    """'descriptors: a|b' / 'tags: k=v, k=w' / 'area/point: point' lines -> dict."""
    out = {}
    for line in str(text).splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            if key.strip() in ("descriptors", "tags", "area/point", "core/prop"):
                out[key.strip()] = value.strip()
    return out


def new_id(row_id: str, n: int = 0) -> str:
    return str(uuid.uuid5(NAMESPACE, f"{row_id}/{n}"))


def _locate(df: pd.DataFrame, bundle: str) -> int:
    hits = df.index[df["index"].astype(str) == str(bundle)].tolist()
    if not hits and str(bundle).startswith("row:"):
        position = int(str(bundle)[4:])
        if position in df.index:
            return position
    if len(hits) != 1:
        raise StaleRow(f"bundle {bundle} found {len(hits)} times")
    return hits[0]


def _new_bundle(df: pd.DataFrame, block: dict, bundle_id: str, like: dict | None = None) -> pd.DataFrame:
    row = {c: None for c in df.columns}
    row.update({"index": bundle_id,
                "descriptors": join_items(split_items(block.get("descriptors", ""), "descriptors"), "descriptors"),
                "tags": join_items(split_items(block.get("tags", ""), "tags"), "tags"),
                "area/point": block.get("area/point") or (like or {}).get("area/point") or "point",
                "core/prop": block.get("core/prop") or (like or {}).get("core/prop") or "core"})
    return pd.concat([df, pd.DataFrame([row])], ignore_index=True)


def apply_row(df: pd.DataFrame, row: dict) -> pd.DataFrame:
    kind, field = row["kind"], clean(row.get("field", ""))
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r} in row {row.get('id')}")
    if field == "source_file":
        return df
    before, after = row.get("before"), row.get("after")
    if kind in ("new_core", "new_property"):
        block = parse_block(after)
        block.setdefault("core/prop", "core" if kind == "new_core" else "prop")
        return _new_bundle(df, block, new_id(row["id"]))
    i = _locate(df, row["bundle_index"])
    if kind == "remove":
        return df.drop(index=i).reset_index(drop=True)
    if kind == "merge":
        j = _locate(df, row["target_index"])
        for f in ITEM_FIELDS:
            df.at[j, f] = join_items(edit_items(split_items(df.at[j, f], f), [], split_items(df.at[i, f], f)), f)
        return df.drop(index=i).reset_index(drop=True)
    if kind == "split":
        block = parse_block(after)
        moved = split_items(before, "descriptors")
        df.at[i, "descriptors"] = join_items(edit_items(split_items(df.at[i, "descriptors"], "descriptors"), moved, []),
                                             "descriptors")
        own_tags = split_items(df.at[i, "tags"], "tags")
        leaving = [t for t in split_items(block.get("tags", ""), "tags") if t in own_tags]
        if leaving:
            df.at[i, "tags"] = join_items([t for t in own_tags if t not in leaving], "tags")
        return _new_bundle(df, block, new_id(row["id"]), like=df.loc[i].to_dict())
    if kind == "descriptor_move":
        moved = split_items(before, "descriptors")
        df.at[i, "descriptors"] = join_items(edit_items(split_items(df.at[i, "descriptors"], "descriptors"), moved, []),
                                             "descriptors")
        j = _locate(df, row["target_index"])
        df.at[j, "descriptors"] = join_items(edit_items(split_items(df.at[j, "descriptors"], "descriptors"), [], moved),
                                             "descriptors")
        return df
    if field in ITEM_FIELDS:
        cell = df.at[i, field]
        if isinstance(before, str) and isinstance(cell, str) and before == cell and ITEM_FIELDS[field] in before:
            df.at[i, field] = after                       # a whole-cell row (clean-up of the cell as it stands)
            return df
        items = edit_items(split_items(cell, field), split_items(before, field), split_items(after, field))
        df.at[i, field] = join_items(items, field)
        return df
    if field in CELL_FIELDS:
        current = "" if is_empty(df.at[i, field]) else clean(df.at[i, field])
        if current != ("" if is_empty(before) else clean(before)):
            raise StaleRow(f"row {row.get('id')}: {field} is {current!r}, not {before!r}")
        df[field] = df[field].astype(object)
        df.at[i, field] = None if is_empty(after) else clean(after)
        return df
    raise ValueError(f"row {row.get('id')}: kind {kind} with field {field!r} is not supported")


def apply_rows(sheet: pd.DataFrame, rows: list[dict]) -> pd.DataFrame:
    """Rows in list order; removals and merges last, so the other rows still find their bundles."""
    df = sheet.copy()
    last = [r for r in rows if r["kind"] in ("remove", "merge")]
    for row in [r for r in rows if r["kind"] not in ("remove", "merge")] + last:
        df = apply_row(df, row)
    return df


def read_changes(path=CHANGES_XLSX) -> pd.DataFrame:
    if not Path(path).exists():
        return pd.DataFrame(columns=COLUMNS)
    df = pd.read_excel(path, sheet_name="changes", dtype=str, keep_default_na=False)
    for c in COLUMNS:
        if c not in df.columns:
            df[c] = ""
    return df[COLUMNS]


def write_changes(rows: list[dict], source_prefix: str, path=CHANGES_XLSX) -> pd.DataFrame:
    """Replace the rows whose `source` starts with `source_prefix` in place (new sources go last), keep
    every other row, the team_decision of a row id that stays and the trial_result and trial_verdict of a
    row that did not change."""
    old = read_changes(path)
    decisions = dict(zip(old["id"], old["team_decision"]))
    same = ["id", "bundle_index", "field", "before", "after", "target_index"]
    trials = {tuple(r[c] for c in same): r["trial_result"] for r in old.to_dict(orient="records")}
    mine = old["source"].str.startswith(source_prefix)
    keep = old[~mine]
    # the rows go back where this source's rows stood: later sessions' rows are written on top of
    # earlier ones and apply in list order
    at = int(mine.values.argmax()) if mine.any() else len(keep)    # rows of other sources before them
    new = pd.DataFrame(rows, columns=COLUMNS).fillna("")
    new["team_decision"] = [own or decisions.get(i, "") for i, own in zip(new["id"], new["team_decision"])]
    # a row that did not change keeps its trial result until it is measured again
    verdicts = {tuple(r[c] for c in same): r["trial_verdict"] for r in old.to_dict(orient="records")}
    new["trial_result"] = [own or trials.get(tuple(str(r[c]) for c in same), "")
                           for own, r in zip(new["trial_result"], new.to_dict(orient="records"))]
    new["trial_verdict"] = [own or verdicts.get(tuple(str(r[c]) for c in same), "")
                            for own, r in zip(new["trial_verdict"], new.to_dict(orient="records"))]
    out = pd.concat([keep.iloc[:at], new, keep.iloc[at:]], ignore_index=True)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        out.to_excel(writer, sheet_name="changes", index=False)
        pd.DataFrame(list(COLUMN_HELP.items()), columns=["column", "meaning"]).to_excel(
            writer, sheet_name="README", index=False)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("summary")
    a = sub.add_parser("apply")
    a.add_argument("--sheet", default=str(BASE_SHEET))
    a.add_argument("--out", required=True)
    a.add_argument("--group", nargs="*", help="only these groups")
    a.add_argument("--source", help="only rows whose source starts with this")
    args = parser.parse_args()
    changes = read_changes()
    if args.action == "summary":
        print(f"{len(changes)} rows")
        for col in ("kind", "group", "source"):
            print(col, dict(Counter(changes[col])))
        return
    if args.group:
        changes = changes[changes["group"].isin(args.group)]
    if args.source:
        changes = changes[changes["source"].str.startswith(args.source)]
    sheet = pd.read_excel(args.sheet)
    out = apply_rows(sheet, changes.to_dict(orient="records"))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    out.to_excel(args.out, index=False, sheet_name="SPOT_OSM-tag-bundles")
    print(f"{len(changes)} rows applied: {len(sheet)} -> {len(out)} bundles, written to {args.out}")


if __name__ == "__main__":
    main()
