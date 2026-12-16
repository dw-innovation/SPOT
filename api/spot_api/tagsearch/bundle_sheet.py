"""The tag bundle list and the index file the search is filled from.

`datasets/SPOT_OSM-tag-bundles.csv` is the one tag list of SPOT (a product decision): every
other copy is made from it. It is edited through pull requests; the checks below run in CI.

    python -m spot_api.tagsearch.bundle_sheet              # check the list, write datasets/imr-tag-search-indices.jsonl
    python -m spot_api.tagsearch.bundle_sheet --check      # write nothing; exit 1 on a problem or a stale index file
    python -m spot_api.tagsearch.bundle_sheet --to-xlsx <file.xlsx>     # the list as an Excel file to edit
    python -m spot_api.tagsearch.bundle_sheet --from-xlsx <file.xlsx>   # the edited Excel file back into the CSV
    python -m spot_api.tagsearch.bundle_sheet --changes <old list.csv>  # what a change adds, removes or alters
    python -m spot_api.tagsearch.bundle_sheet --sheet <other.csv|.xlsx> --out <file.jsonl>

The sheet (`datasets/SPOT_OSM-tag-bundles.csv`) has one row per bundle: `index` (the bundle id,
a UUID), `descriptors` ("pub|bar|tavern"), `area/point`, `core/prop` and `tags`
("amenity=bar, amenity=pub"; `AND` joins tags that must all hold, `|` gives alternatives,
`=`, `>` or `~` is the operator). The index file has one row per descriptor:

    {"cluster_id": <bundle id>, "key": <descriptor>, "imr": <the tags as filters>, "descriptors": [...]}

so a search hit names its bundle by the sheet's own id (the file committed before had other
ids, and fewer bundles than the sheet). The conversion is the one of the data generation's
`tags_to_imr.py`, which wrote the index the live search holds. Only the standard library is
needed for a .csv (UTF-8, else cp1252; `,` or `;`); an .xlsx needs `openpyxl`.

The sheet is checked first: a row without an id, an id used twice, a descriptor in two bundles,
or a bundle without tags is an error. The list itself (the default `--sheet`, `--from-xlsx`, or
`--strict`) is held to more (`lint`): its five columns in their order, ids that are UUIDs, no empty
row and no row without descriptors, `area/point` and `core/prop` empty or one of their values,
every tag with an operator, a key and a value, and the file in its standard form (UTF-8, `\n`,
quotes only where needed), so a change shows in the pull request as the rows it changes and
nothing else. Every message names the row (the line of the file; 1 = the header). For another
sheet a row without descriptors is skipped and counted. In GitHub Actions the problems are also
written as annotations on the file's lines.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import sys
from dataclasses import dataclass, field
from itertools import product
from pathlib import Path

# The tag list and its index file stay in the old tag search folder until that folder goes (when the API replaces the services);
# SPOT_TAGSEARCH_DATA names another folder holding `datasets/`.
ROOT = Path(os.environ.get("SPOT_TAGSEARCH_DATA") or Path(__file__).resolve().parents[3] / "apis" / "osmtagsearch")
SHEET = ROOT / "datasets" / "SPOT_OSM-tag-bundles.csv"
INDEX_FILE = ROOT / "datasets" / "imr-tag-search-indices.jsonl"
COLUMNS = ("index", "descriptors", "area/point", "core/prop", "tags")
SEPARATORS = ("=", ">", "~")  # the first one found in a tag is its operator
AREA_POINT = ("", "point", "area", "area/point")
CORE_PROP = ("", "core", "prop", "core/prop")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@dataclass(frozen=True)
class Bundle:
    id: str
    descriptors: tuple[str, ...]  # lower case, stripped, each once, in the sheet's order
    tags: str
    row: int                      # line in the sheet (1 = the header)


@dataclass
class Report:
    bundles: list[Bundle] = field(default_factory=list)
    skipped_rows: list[int] = field(default_factory=list)  # rows without descriptors
    errors: list[str] = field(default_factory=list)


def _cell(value) -> str:
    return "" if value is None else str(value)


def read_rows(path: str | Path) -> list[dict]:
    """The sheet's rows as dicts of text (a missing cell is "")."""
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        sheet = load_workbook(path, read_only=True, data_only=True).worksheets[0]
        rows = sheet.iter_rows(values_only=True)
        header = [_cell(name).strip() for name in next(rows)]
        return [{name: _cell(value) for name, value in zip(header, values)} for values in rows]
    raw = path.read_bytes()
    try:
        # utf-8-sig also drops a byte-order mark at the start (Excel's "CSV UTF-8" writes one).
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")
    first = text.splitlines()[0] if text else ""
    delimiter = ";" if first.count(";") > first.count(",") else ","
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter)
    return [{(name or "").strip(): _cell(value) for name, value in row.items()} for row in reader]


def split_descriptors(value: str) -> tuple[str, ...]:
    out: list[str] = []
    for part in value.split("|"):
        part = part.strip().lower()
        if part and part not in out:
            out.append(part)
    return tuple(out)


def read_bundles(rows: list[dict]) -> Report:
    report = Report()
    ids: dict[str, int] = {}
    owner: dict[str, int] = {}
    # start=2: row 1 of the file is the header, so the first bundle is on line 2.
    for number, row in enumerate(rows, start=2):
        descriptors = split_descriptors(row.get("descriptors", ""))
        if not descriptors:
            report.skipped_rows.append(number)
            continue
        bundle_id = row.get("index", "").strip()
        tags = row.get("tags", "").strip()
        if not bundle_id:
            report.errors.append(f"row {number}: no bundle id ('index')")
        elif bundle_id in ids:
            report.errors.append(f"row {number}: bundle id {bundle_id} is used in row {ids[bundle_id]} too")
        else:
            ids[bundle_id] = number
        if not tags:
            report.errors.append(f"row {number}: bundle {bundle_id or '?'} has no tags")
        for descriptor in descriptors:
            if descriptor in owner:
                report.errors.append(
                    f"row {number}: descriptor '{descriptor}' is in the bundle of row {owner[descriptor]} too")
            else:
                owner[descriptor] = number
        report.bundles.append(Bundle(id=bundle_id, descriptors=descriptors, tags=tags, row=number))
    return report


def tag_problem(tag: str) -> str | None:
    """Why one tag of a bundle ("amenity=bar", "a|b=c", "x=1 AND y=2") cannot be read, or None."""
    for part in (p.strip() for p in tag.split("AND")):
        operator = next((o for o in SEPARATORS if o in part), None)
        if operator is None:
            return f"tag '{part}' has no operator (=, > or ~)"
        pieces = part.split(operator)
        if len(pieces) != 2:
            return f"tag '{part}' has '{operator}' more than once"
        key, value = (piece.strip(' "[]') for piece in pieces)
        if not key or not value:
            return f"tag '{part}' has no {'key' if not key else 'value'}"
    return None


def split_tags(tags: str) -> list[str]:
    return [t.strip() for t in tags.split(",") if t.strip()]


def standard_text(rows: list[list[str]]) -> str:
    """The list as the CSV it is kept in: UTF-8, `\n` line ends, quotes only where needed."""
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue()


def lint(rows: list[dict], header: list[str] | None = None, raw: str | None = None) -> list[str]:
    """The checks the list itself is held to, beyond `read_bundles`' (see the module's notes).
    `header` is the file's first row, `raw` its text (for the standard form)."""
    errors: list[str] = []
    if header is not None and tuple(header) != COLUMNS:
        errors.append(f"row 1: the columns must be {','.join(COLUMNS)} (found {','.join(header)})")
    for number, row in enumerate(rows, start=2):
        cells = {name: (row.get(name) or "") for name in COLUMNS}
        if row.get(None):
            # An unquoted comma (in the tags, say) made a cell the list has no column for,
            # and --tidy then wrote the row without it
            errors.append(f"row {number}: {len(COLUMNS) + len(row[None])} cells, the list has {len(COLUMNS)} "
                          "columns (quote a field that holds a comma)")
            continue
        if not any(value.strip() for value in row.values() if isinstance(value, str)):
            errors.append(f"row {number}: empty row (delete it)")
            continue
        bundle_id = cells["index"].strip()
        if not split_descriptors(cells["descriptors"]):
            errors.append(f"row {number}: bundle {bundle_id or '?'} has no descriptors")
        if bundle_id and not UUID.fullmatch(bundle_id):
            errors.append(f"row {number}: bundle id '{bundle_id}' is not a UUID (lower case, 8-4-4-4-12)")
        for name, allowed in (("area/point", AREA_POINT), ("core/prop", CORE_PROP)):
            if cells[name].strip() not in allowed:
                errors.append(f"row {number}: {name} is '{cells[name]}', not one of "
                              f"{', '.join(repr(a) for a in allowed)}")
        for tag in split_tags(cells["tags"]):
            problem = tag_problem(tag)
            if problem:
                errors.append(f"row {number}: {problem}")
    if raw is not None and not errors and header is not None:
        standard = standard_text([list(COLUMNS)] + [[row.get(name) or "" for name in COLUMNS] for row in rows])
        if raw != standard:
            line = next((n for n, (a, b) in enumerate(zip(raw.splitlines(), standard.splitlines()), start=1)
                         if a != b), min(len(raw.splitlines()), len(standard.splitlines())) + 1)
            errors.append(f"row {line}: the file is not in the list's standard form (UTF-8, \\n line ends, "
                          "quotes only where needed): python -m spot_api.tagsearch.bundle_sheet --tidy")
    return errors


def _row_number(error: str) -> int | None:
    found = re.match(r"row (\d+):", error)
    return int(found.group(1)) if found else None


def _tag_filters(tags: list[str]):
    for tag in tags:
        if not tag:
            continue
        if "AND" in tag:
            yield {"and": [f for part in tag.split("AND") for f in _tag_filters([part.strip()])]}
            continue
        operator = next((o for o in SEPARATORS if o in tag), "=")
        key, value = tag.split(operator)
        keys = [k.strip(' "[]') for k in key.split("|")]
        values = [v.strip(' "[]') for v in value.split("|")]
        for k, v in product(keys, values):
            yield {"key": k, "operator": operator, "value": v}


def tags_to_imr(tags: str) -> list:
    """The bundle's tags as filters, as `tags_to_imr.transform_tags_to_imr` writes them."""
    parts = [t.strip() for t in tags.split(",")] if "," in tags else [tags]
    conditions = list(_tag_filters(parts))
    if not conditions:
        return [conditions]
    first = conditions[0]
    if "key" in first or len(conditions) > 1:
        return [{"or": conditions}]
    return [first]


def index_rows(bundles: list[Bundle]) -> list[dict]:
    rows = []
    for bundle in bundles:
        imr = tags_to_imr(bundle.tags)
        for descriptor in bundle.descriptors:
            rows.append({"cluster_id": bundle.id, "key": descriptor, "imr": imr,
                         "descriptors": list(bundle.descriptors)})
    return rows


def index_text(rows: list[dict]) -> str:
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


def read_list(path: str | Path) -> tuple[list[str], list[dict], str]:
    """The list's header, rows and text, read strictly: a .csv in UTF-8 with `,` (the list's own
    form), or the first sheet of an .xlsx (its text is then the standard form of its rows)."""
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        workbook = load_workbook(path, read_only=True, data_only=True)
        values = [[_cell(v) for v in row] for row in workbook.worksheets[0].iter_rows(values_only=True)]
        workbook.close()
        header = [name.strip() for name in values[0]] if values else []
        keep = [header.index(name) if name in header else None for name in COLUMNS]
        missing = [name for name, at in zip(COLUMNS, keep) if at is None]
        if missing:
            raise ValueError(f"{path}: no column {', '.join(missing)} in the first row")
        body = [[row[at] if at < len(row) else "" for at in keep] for row in values[1:]]
        body = [row for row in body if any(cell.strip() for cell in row)]  # Excel's blank rows
        rows = [dict(zip(COLUMNS, row)) for row in body]
        return list(COLUMNS), rows, standard_text([list(COLUMNS)] + body)
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        # A cp1252 file used to be read anyway and then passed as "UTF-8"
        line = raw[:exc.start].count(b"\n") + 1
        raise ValueError(f"{path}: row {line} is not UTF-8 (save the list as UTF-8)") from None
    reader = csv.reader(io.StringIO(text, newline=""))
    header = next(reader, [])
    rows = []
    for cells in reader:
        row = dict(zip(header, cells))
        if len(cells) > len(header):
            row[None] = cells[len(header):]   # kept for lint: zip would drop them silently
        rows.append(row)
    return header, rows, text


def convert(sheet: str | Path, strict: bool = False) -> tuple[Report, str]:
    """The sheet's check and, when it has no errors, the index file's text. `strict` holds it to
    the list's own checks (`lint`) as well."""
    if strict:
        header, rows, raw = read_list(sheet)
        report = read_bundles(rows)
        report.errors = sorted(lint(rows, header, raw) + report.errors, key=lambda e: _row_number(e) or 0)
    else:
        report = read_bundles(read_rows(sheet))
    text = "" if report.errors else index_text(index_rows(report.bundles))
    return report, text


def version(path: str | Path = SHEET) -> str:
    """The list's version: the first 16 hex digits of the sha256 of the file."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def bundle_list(path: str | Path = SHEET) -> dict:
    """The list as the tag search serves it (`GET /bundles`): its version and every bundle with
    its id, name (the first descriptor), descriptors, tags (as written) and their filters.
    Raises ValueError, naming the rows, when the list does not pass its checks."""
    header, rows, raw = read_list(path)
    report = read_bundles(rows)
    errors = lint(rows, header, raw) + report.errors
    if errors:
        raise ValueError(f"{len(errors)} problems in the tag list, first: {errors[0]}")
    by_row = {number: row for number, row in enumerate(rows, start=2)}
    bundles = [{"id": b.id, "name": b.descriptors[0], "descriptors": list(b.descriptors), "tags": b.tags,
                "imr": tags_to_imr(b.tags), "area_point": by_row[b.row]["area/point"].strip(),
                "core_prop": by_row[b.row]["core/prop"].strip(), "row": b.row} for b in report.bundles]
    return {"version": version(path), "count": len(bundles), "bundles": bundles}


def main(argv: list[str] | None = None) -> int:
    """The command line, in `bundle_sheet_cli.py` (this entry is `python -m spot_api.tagsearch.bundle_sheet`)."""
    from . import bundle_sheet_cli
    return bundle_sheet_cli.main(argv)


if __name__ == "__main__":
    sys.exit(main())
