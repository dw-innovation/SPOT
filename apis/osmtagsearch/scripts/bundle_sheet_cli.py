"""The command line of the tag list: check it, write the index file, round-trip it through Excel, show what a change does.

    python -m app.search_engine.bundle_sheet              # check the list, write datasets/imr-tag-search-indices.jsonl
    python -m app.search_engine.bundle_sheet --check      # write nothing; exit 1 on a problem or a stale index file
    python -m app.search_engine.bundle_sheet --to-xlsx <file.xlsx>     # the list as an Excel file to edit
    python -m app.search_engine.bundle_sheet --from-xlsx <file.xlsx>   # the edited Excel file back into the CSV
    python -m app.search_engine.bundle_sheet --changes <old list.csv>  # what a change adds, removes or alters
    python -m app.search_engine.bundle_sheet --sheet <other.csv|.xlsx> --out <file.jsonl>

(`python scripts/bundle_sheet_cli.py ...` does the same.) The list, its checks and the conversion are in
`app/search_engine/bundle_sheet.py`, which the service imports; this file is only what a person runs.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.search_engine.bundle_sheet import (COLUMNS, INDEX_FILE, SHEET, _row_number, convert, lint,  # noqa: E402
                                            read_bundles, read_list, split_descriptors, standard_text)


def write_xlsx(rows: list[dict], out: str | Path) -> None:
    """The list as an Excel file (one sheet, the five columns as text), to edit and read back."""
    from openpyxl import Workbook
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "SPOT_OSM-tag-bundles"
    sheet.append(list(COLUMNS))
    for row in rows:
        sheet.append([row.get(name) or "" for name in COLUMNS])
    for column, width in zip("ABCDE", (38, 60, 11, 10, 80)):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = "A2"
    workbook.save(out)


def _tokens(value: str, separator: str) -> list[str]:
    out = []
    for part in (p.strip() for p in value.split(separator)):
        if part and part not in out:
            out.append(part)
    return out


def _plus_minus(old: str, new: str, separator: str) -> str:
    before, after = _tokens(old, separator), _tokens(new, separator)
    added = [t for t in after if t not in before]
    removed = [t for t in before if t not in after]
    parts = [f"+`{t}`" for t in added] + [f"-`{t}`" for t in removed]
    return " ".join(parts) if parts else "order or spacing only"


def changes(old_rows: list[dict], new_rows: list[dict]) -> str:
    """What a change of the list adds, removes and alters, bundle by bundle, as Markdown (the CI
    writes it into the pull request's summary)."""
    def by_id(rows):
        return {(r.get("index") or "").strip(): r for r in rows if (r.get("index") or "").strip()}
    old, new = by_id(old_rows), by_id(new_rows)
    added = [i for i in new if i not in old]
    removed = [i for i in old if i not in new]
    altered = [i for i in new if i in old and any((new[i].get(c) or "") != (old[i].get(c) or "") for c in COLUMNS)]
    common_old = [i for i in old if i in new]
    common_new = [i for i in new if i in old]
    moved = sum(1 for a, b in zip(common_old, common_new) if a != b)

    def name(row):
        words = split_descriptors(row.get("descriptors") or "")
        return words[0] if words else "?"

    lines = ["## Tag list changes", "",
             f"{len(added)} added, {len(removed)} removed, {len(altered)} altered "
             f"({len(old)} -> {len(new)} bundles){'; the order of bundles changed' if moved else ''}."]
    if added:
        lines += ["", "### Added"]
        lines += [f"- **{name(new[i])}** (`{i}`): descriptors `{new[i].get('descriptors')}`; "
                  f"tags `{new[i].get('tags')}`" for i in added]
    if removed:
        lines += ["", "### Removed"]
        lines += [f"- **{name(old[i])}** (`{i}`): tags `{old[i].get('tags')}`" for i in removed]
    if altered:
        lines += ["", "### Altered"]
        for i in altered:
            parts = []
            for column, separator in (("descriptors", "|"), ("tags", ",")):
                if (old[i].get(column) or "") != (new[i].get(column) or ""):
                    parts.append(f"{column} {_plus_minus(old[i].get(column) or '', new[i].get(column) or '', separator)}")
            for column in ("area/point", "core/prop"):
                if (old[i].get(column) or "") != (new[i].get(column) or ""):
                    parts.append(f"{column} '{old[i].get(column)}' -> '{new[i].get(column)}'")
            lines.append(f"- **{name(new[i])}** (`{i}`): " + "; ".join(parts))
    if not (added or removed or altered):
        lines += ["", "No bundle changed."]
    return "\n".join(lines) + "\n"


def drift(expected: str, actual: str) -> str:
    """What differs between two index files, by descriptor: a short summary."""
    def by_key(text):
        return {row["key"]: row for row in map(json.loads, filter(None, text.splitlines()))}
    want, have = by_key(expected), by_key(actual)
    missing = sorted(set(want) - set(have))
    extra = sorted(set(have) - set(want))
    changed = sorted(k for k in set(want) & set(have) if want[k] != have[k])
    parts = [f"{len(want)} rows from the sheet, {len(have)} in the file",
             f"{len(missing)} descriptors missing from the file", f"{len(extra)} not in the sheet",
             f"{len(changed)} with other ids, filters or descriptors"]
    sample = (missing[:3] and f"missing e.g. {missing[:3]}") or (extra[:3] and f"extra e.g. {extra[:3]}") \
        or (changed[:3] and f"changed e.g. {changed[:3]}") or "same rows, other order"
    return "; ".join(parts) + f" ({sample})"


def _report_errors(errors: list[str], sheet: str) -> None:
    annotate = os.getenv("GITHUB_ACTIONS") == "true"
    try:
        shown = Path(sheet).resolve().relative_to(ROOT).as_posix()
    except ValueError:
        shown = sheet
    for error in errors:
        print(f"error: {error}", file=sys.stderr)
        line = _row_number(error)
        if annotate and line:
            print(f"::error file={shown},line={line}::{error}")
    print(f"{sheet}: {len(errors)} problems, nothing written", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the tag list and write the index file made from it")
    parser.add_argument("--sheet", default=str(SHEET))
    parser.add_argument("--out", default=str(INDEX_FILE))
    parser.add_argument("--check", action="store_true",
                        help="write nothing; exit 1 on a problem in the list or when the index file differs from it")
    parser.add_argument("--strict", action="store_true",
                        help="hold another --sheet to the list's own checks (the list itself always is)")
    parser.add_argument("--to-xlsx", metavar="FILE", help="write the list as an Excel file to edit, and stop")
    parser.add_argument("--from-xlsx", metavar="FILE",
                        help="read an edited Excel file, check it, write it as the list (--sheet), then the index file")
    parser.add_argument("--tidy", action="store_true",
                        help="rewrite the list in its standard form (same rows), then the index file")
    parser.add_argument("--changes", metavar="OLD",
                        help="print what the list changes against an older copy (Markdown), and stop")
    args = parser.parse_args(argv)
    try:
        return _main(args)
    except ValueError as exc:   # a list that cannot be read (not UTF-8, a missing column in Excel)
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _main(args) -> int:
    strict = args.strict or Path(args.sheet).resolve() == SHEET.resolve() or bool(args.from_xlsx) or args.tidy

    if args.changes:
        old = read_list(args.changes)[1] if Path(args.changes).exists() and Path(args.changes).stat().st_size else []
        print(changes(old, read_list(args.sheet)[1]), end="")
        return 0
    if args.to_xlsx:
        header, rows, _ = read_list(args.sheet)
        write_xlsx(rows, args.to_xlsx)
        print(f"{len(rows)} rows of {args.sheet} written to {args.to_xlsx}; "
              f"edit it, then: python -m app.search_engine.bundle_sheet --from-xlsx {args.to_xlsx}")
        return 0
    if args.from_xlsx or args.tidy:
        source = args.from_xlsx or args.sheet
        try:
            header, rows, _ = read_list(source)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if not args.from_xlsx:
            rows = [row for row in rows if any((row.get(c) or "").strip() for c in COLUMNS)]
        text = standard_text([list(COLUMNS)] + [[row.get(name) or "" for name in COLUMNS] for row in rows])
        errors = lint(rows, list(COLUMNS)) + read_bundles(rows).errors
        if errors:
            _report_errors(sorted(errors, key=lambda e: _row_number(e) or 0), source)
            return 1
        Path(args.sheet).write_text(text, encoding="utf-8", newline="")
        print(f"{len(rows)} bundles written to {args.sheet}")

    report, text = convert(args.sheet, strict=strict)
    if report.errors:
        _report_errors(report.errors, args.sheet)
        return 1
    rows = text.count("\n")
    skipped = f", {len(report.skipped_rows)} rows without descriptors skipped" if report.skipped_rows else ""
    out = Path(args.out)
    if args.check:
        current = out.read_text(encoding="utf-8") if out.exists() else ""
        if current != text:
            message = (f"{out} is stale: it drifts from {args.sheet}: {drift(text, current)}. "
                       f"Regenerate it: python -m app.search_engine.bundle_sheet")
            print(message, file=sys.stderr)
            if os.getenv("GITHUB_ACTIONS") == "true":
                print(f"::error file=datasets/{out.name}::{message}")
            return 1
        print(f"{out} matches {args.sheet}: {len(report.bundles)} bundles, {rows} rows{skipped}")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"{rows} rows ({len(report.bundles)} bundles{skipped}) written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
