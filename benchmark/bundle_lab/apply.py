"""Apply the change list to a bundle sheet: the team's accepted rows become the new file in one step.

    python -m bundle_lab.apply --out data/work/bundles/team/accepted.xlsx           # rows with team_decision accept
    python -m bundle_lab.apply --rows keep --out data/work/bundles/candidates/keep.xlsx   # rows the trial kept
    python -m bundle_lab.apply --rows all --out x.xlsx [--kind new_core ...] [--without-import]
                               [--exclude G012 L003] [--skip-stale] [--sheet base.xlsx] [--changes changes.xlsx]
    python -m bundle_lab.apply --rows keep --verdict-column rejudged --sheet <tag list.csv> --out x.xlsx

`--sheet` may be the tag list itself (the tag search's `datasets/SPOT_OSM-tag-bundles.csv`, read as
text, nothing guessed); the output is then an .xlsx with the list's columns, which the tag search's
`python -m app.search_engine.bundle_sheet --from-xlsx x.xlsx` turns back into the list in its
standard form, through its checks.

Rows come from `data/work/bundles/changes.xlsx` (see `bundle_lab.changes` for what each kind does)
and are applied in list order to a copy of the sheet (default: the base sheet), removals and
merges last. Selection:
- `--rows accept` (default): rows whose `team_decision` starts with "accept" (any case);
- `--rows keep`: rows whose `trial_verdict` starts with "keep" (session 7's trial), or whose
  `--verdict-column` does (a later judgment kept beside the trial's);
- `--rows all`: every row;
- then `--kind` keeps only these kinds, `--without-import` leaves out rows with a `needs_import`
  entry (keys the documented import does not keep), `--exclude` leaves out row ids.

Rows build on earlier ones (a gap row may edit a descriptor a lint row wrote). A row whose
`before` is no longer in the sheet (because a row it builds on was left out) stops the run with
its id, unless `--skip-stale`, which leaves it out and lists it. A row that would put a
descriptor into a second bundle, or twice into one, is treated the same way: the index needs
every descriptor once. The output keeps the sheet's columns, with the sheet name the chat and the
benchmark read (`SPOT_OSM-tag-bundles`).
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from .changes import BASE_SHEET, CHANGES_XLSX, StaleRow, apply_row, read_changes, split_items

SHEET_NAME = "SPOT_OSM-tag-bundles"


class Duplicate(StaleRow):
    """A row would leave a descriptor in two bundles, or twice in one."""


@dataclass
class Applied:
    sheet: pd.DataFrame
    applied: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)     # (row id, reason)


def is_yes(value, word: str) -> bool:
    return str(value or "").strip().lower().startswith(word)


def select(changes: pd.DataFrame, rows: str = "accept", kinds=None, without_import: bool = False,
           exclude=(), verdict_column: str = "trial_verdict") -> pd.DataFrame:
    """The rows to apply, in list order."""
    if rows == "accept":
        changes = changes[changes["team_decision"].map(lambda v: is_yes(v, "accept"))]
    elif rows == "keep":
        if verdict_column not in changes.columns:
            raise ValueError(f"the change list has no column {verdict_column!r}")
        changes = changes[changes[verdict_column].map(lambda v: is_yes(v, "keep"))]
    elif rows != "all":
        raise ValueError(f"--rows must be accept, keep or all, not {rows!r}")
    if kinds:
        changes = changes[changes["kind"].isin(set(kinds))]
    if without_import:
        changes = changes[changes["needs_import"].map(lambda v: not str(v or "").strip())]
    if exclude:
        changes = changes[~changes["id"].isin(set(exclude))]
    return changes


def duplicates(df: pd.DataFrame) -> list[str]:
    """Descriptors (lowercased, as the index reads them) that are in two bundles or twice in one."""
    seen: set[str] = set()
    out = []
    for cell in df["descriptors"]:
        for d in split_items(cell, "descriptors"):
            key = d.lower()
            if key in seen:
                out.append(key)
            seen.add(key)
    return out


def apply_selected(sheet: pd.DataFrame, rows: list[dict], skip_stale: bool = False) -> Applied:
    """Apply rows one by one on a copy of the sheet (removals and merges last). A stale row, or one
    that makes a descriptor double, raises with its id, or is left out with `skip_stale`."""
    last = [r for r in rows if r["kind"] in ("remove", "merge")]
    result = Applied(sheet.copy())
    known = set(duplicates(result.sheet))
    for row in [r for r in rows if r["kind"] not in ("remove", "merge")] + last:
        try:
            out = apply_row(result.sheet.copy(), row)
            new = set(duplicates(out)) - known
            if new:
                raise Duplicate(f"descriptor {sorted(new)[0]!r} would be in two bundles or twice in one")
        except StaleRow as error:
            if not skip_stale:
                raise StaleRow(f"row {row.get('id')}: {error}") from error
            result.skipped.append((row.get("id", ""), str(error)))
            continue
        result.sheet = out
        result.applied.append(row.get("id", ""))
    return result


def write_sheet(df: pd.DataFrame, out) -> None:
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    df.to_excel(out, index=False, sheet_name=SHEET_NAME)


def read_sheet(sheet) -> pd.DataFrame:
    """A bundle sheet: .xlsx, or a .csv such as the tag list, read as text (no number or NaN guessing)."""
    if str(sheet).lower().endswith(".csv"):
        return pd.read_csv(sheet, dtype=str, keep_default_na=False, encoding="utf-8")
    return pd.read_excel(sheet)


def build(out, sheet=BASE_SHEET, changes_path=CHANGES_XLSX, rows: str = "accept", kinds=None,
          without_import: bool = False, exclude=(), skip_stale: bool = False,
          verdict_column: str = "trial_verdict") -> Applied:
    base = read_sheet(sheet)
    listed = read_changes(changes_path)
    if verdict_column not in listed.columns:                     # a column beside the change list's own
        extra = pd.read_excel(changes_path, sheet_name="changes", dtype=str, keep_default_na=False)
        if verdict_column in extra.columns:
            listed[verdict_column] = extra[verdict_column].values
    chosen = select(listed, rows, kinds, without_import, exclude, verdict_column)
    result = apply_selected(base, chosen.to_dict(orient="records"), skip_stale)
    write_sheet(result.sheet, out)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, help="the new sheet (.xlsx)")
    parser.add_argument("--sheet", default=str(BASE_SHEET), help="the sheet the rows apply to")
    parser.add_argument("--changes", default=str(CHANGES_XLSX))
    parser.add_argument("--rows", default="accept", choices=["accept", "keep", "all"])
    parser.add_argument("--kind", nargs="*", help="only these kinds")
    parser.add_argument("--without-import", action="store_true", help="leave out rows with a needs_import entry")
    parser.add_argument("--exclude", nargs="*", default=[], help="row ids to leave out")
    parser.add_argument("--skip-stale", action="store_true", help="leave out rows that no longer apply")
    parser.add_argument("--verdict-column", default="trial_verdict",
                        help="with --rows keep: the column whose 'keep' selects a row")
    args = parser.parse_args()
    result = build(args.out, args.sheet, args.changes, args.rows, args.kind, args.without_import, args.exclude,
                   args.skip_stale, args.verdict_column)
    print(f"{len(result.applied)} rows applied, {len(result.skipped)} left out as stale; "
          f"{len(result.sheet)} bundles, written to {args.out}")
    for rid, reason in result.skipped:
        print(f"  left out {rid}: {reason}")


if __name__ == "__main__":
    main()
