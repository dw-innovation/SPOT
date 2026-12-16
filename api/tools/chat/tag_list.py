#!/usr/bin/env python3
"""The chat's tag list (`data/SPOT_OSM-tag-bundles.csv`), a copy made from the one list.

The tag list of SPOT is kept in the tag search's data (`api/data/tagsearch/datasets/SPOT_OSM-tag-bundles.csv`;
the user's decision B) and edited there, through pull requests with checks. The chat reads its object
and property names from a copy, byte for byte, shipped in its image (`SPOT_BUNDLES_PATH`, default
`api/data/chat/data/SPOT_OSM-tag-bundles.csv`); never edit it here.

    python3 tools/chat/tag_list.py            # copy the list here (from api/)
    python3 tools/chat/tag_list.py --check    # exit 1 when the copy drifts from the list

The list is read from (the first that exists): `--from <file>`, `$TAG_LIST_MASTER`, or the tag search's
file in this repository. Standard library only.
"""

from __future__ import annotations

import argparse
import csv
import io
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]   # api/
COPY = ROOT / "data" / "chat" / "data" / "SPOT_OSM-tag-bundles.csv"
CANDIDATES = (ROOT / "data" / "tagsearch" / "datasets" / "SPOT_OSM-tag-bundles.csv",)


def master(given: str | None = None) -> Path | None:
    for path in ([Path(given)] if given else []) + ([Path(os.environ["TAG_LIST_MASTER"])]
                                                     if os.getenv("TAG_LIST_MASTER") else []) + list(CANDIDATES):
        if path.is_file():
            return path
    return None


def bundles(data: bytes) -> dict[str, list[str]]:
    rows = csv.reader(io.StringIO(data.decode("utf-8", errors="replace"), newline=""))
    next(rows, None)
    return {row[0]: row for row in rows if row}


def drift(want: bytes, have: bytes) -> str:
    """What differs, by bundle id: a short summary."""
    a, b = bundles(want), bundles(have)
    added = [i for i in a if i not in b]
    removed = [i for i in b if i not in a]
    altered = [i for i in a if i in b and a[i] != b[i]]
    lines = (want.splitlines(), have.splitlines())
    first = next((n for n, (x, y) in enumerate(zip(*lines), start=1) if x != y), min(map(len, lines)) + 1)
    return (f"{len(added)} bundles missing here, {len(removed)} only here, {len(altered)} altered; "
            f"first difference on line {first}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from", dest="source", help="the tag list to copy (default: see above)")
    parser.add_argument("--out", default=str(COPY))
    parser.add_argument("--check", action="store_true", help="write nothing; exit 1 when the copy drifts")
    args = parser.parse_args(argv)
    source = master(args.source)
    if source is None:
        print("error: the tag list is not here: --from <the list> (or TAG_LIST_MASTER)", file=sys.stderr)
        return 2
    want = source.read_bytes()
    out = Path(args.out)
    have = out.read_bytes() if out.exists() else b""
    if args.check:
        if have != want:
            print(f"{out.name} drifts from the tag list ({source}): {drift(want, have)}. It is a generated "
                  "copy: edit the list in kid2-spot-osm-tag-search-api, then python3 scripts/tag_list.py",
                  file=sys.stderr)
            return 1
        print(f"{out.name} is the tag list ({len(bundles(want))} bundles, from {source})")
        return 0
    out.write_bytes(want)
    print(f"{out.name} written from {source} ({len(bundles(want))} bundles)"
          + ("" if have != want else ", unchanged"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
