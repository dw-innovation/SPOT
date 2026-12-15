"""Read a SPOT tag bundle sheet and turn it into tag search index rows.

    python -m bundle_lab.sheet data/work/bundles/base.xlsx --out data/work/bundles/base_index.jsonl

A bundle sheet has the columns index (a UUID), descriptors ("pub|bar|tavern"), area/point,
core/prop and tags ("amenity=bar, amenity=pub"). It comes as .xlsx or as a ";"-separated .csv
(older copies are cp1252, not UTF-8).

`index_rows` does what `kid2-spot-datageneration/datageneration/tags_to_imr.py` does (the
script that wrote the live tag search's index file): one row per descriptor, with the bundle's
id, its tags as IMR and all its descriptors. The logic is copied, not imported, so this lab does
not depend on that repository's environment; `tests/test_bundle_lab.py` pins the behaviour.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from itertools import product
from pathlib import Path

import pandas as pd

SEPARATORS = ["=", ">", "~"]   # tags_to_imr's SEPERATORS: the first one found in a tag is its operator


@dataclass(frozen=True)
class Bundle:
    id: str
    descriptors: tuple[str, ...]   # lowercased, stripped, duplicates removed, sheet order kept
    tags: str
    kind: str                      # core, prop or core/prop
    geometry: str                  # area/point column


def read_sheet(path: str | Path, encoding: str | None = None) -> pd.DataFrame:
    """A .csv is read as UTF-8, else cp1252, unless `encoding` is given."""
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        return pd.read_excel(path, engine="openpyxl")
    raw = path.read_bytes()
    try:
        text = raw.decode(encoding or "utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")
    first = text.splitlines()[0] if text else ""
    sep = ";" if first.count(";") > first.count(",") else ","
    from io import StringIO
    return pd.read_csv(StringIO(text), sep=sep)


def split_descriptors(value) -> tuple[str, ...]:
    out: list[str] = []
    for part in str(value).split("|"):
        part = part.strip().lower()
        if part and part not in out:
            out.append(part)
    return tuple(out)


def bundles(df: pd.DataFrame) -> list[Bundle]:
    """Rows with descriptors, as bundles (rows without descriptors are skipped, as in tags_to_imr)."""
    result = []
    for row in df.to_dict(orient="records"):
        if not isinstance(row.get("descriptors"), str):
            continue
        result.append(Bundle(
            id=str(row.get("index")),
            descriptors=split_descriptors(row["descriptors"]),
            tags=str(row.get("tags", "")),
            kind=str(row.get("core/prop", "")).strip(),
            geometry=str(row.get("area/point", "")).strip(),
        ))
    return result


def _tag_filters(tags: list[str]):
    for tag in tags:
        if not tag:
            continue
        if "AND" in tag:
            yield {"and": [f for part in tag.split("AND") for f in _tag_filters([part.strip()])]}
            continue
        op = next((o for o in SEPARATORS if o in tag), "=")
        key, value = tag.split(op)
        keys = [k.strip(' "[]') for k in key.split("|")]
        values = [v.strip(' "[]') for v in value.split("|")]
        for k, v in product(keys, values):
            yield {"key": k, "operator": op, "value": v}


def tags_to_imr(tags: str) -> list:
    """Same output as tags_to_imr.transform_tags_to_imr, serialised to plain dicts."""
    parts = [t.strip() for t in tags.split(",")] if "," in tags else [tags]
    conditions = list(_tag_filters(parts))
    if not conditions:
        return [conditions]
    first = conditions[0]
    if "key" in first or len(conditions) > 1:
        return [{"or": conditions}]
    return [first]


def index_rows(bundle_list: list[Bundle]) -> list[dict]:
    rows = []
    for b in bundle_list:
        imr = tags_to_imr(b.tags)
        for d in b.descriptors:
            rows.append({"cluster_id": b.id, "key": d, "imr": imr, "descriptors": list(b.descriptors)})
    return rows


def write_index_file(sheet: str | Path, out: str | Path) -> int:
    rows = index_rows(bundles(read_sheet(sheet)))
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sheet")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    print(f"{write_index_file(args.sheet, args.out)} index rows written to {args.out}")


if __name__ == "__main__":
    main()
