"""One converter from the bundle sheet to the index file, keeping the
sheet's bundle ids, and a check that fails when the committed index file drifts from the sheet.

The index file committed before had 534 bundles and ids found nowhere in the sheet (833 bundles),
so the editor's pull requests, which look the ids up in the sheet, failed.
"""

import json

import pytest

from app.search_engine import bundle_sheet
from app.search_engine.bundle_sheet import INDEX_FILE, SHEET, convert, main

HEADER = "index,descriptors,area/point,core/prop,tags\n"


def write(tmp_path, body, name="sheet.csv", encoding="utf-8"):
    path = tmp_path / name
    path.write_bytes((HEADER + body).encode(encoding))
    return path


def rows_of(text):
    return [json.loads(line) for line in text.splitlines()]


def test_one_row_per_descriptor_with_the_bundle_id(tmp_path):
    sheet = write(tmp_path, 'b-1,Pub| bar |pub|Tavern ,point,core,"amenity=bar, amenity=pub"\n')
    report, text = convert(sheet)
    assert report.errors == []
    assert rows_of(text) == [
        {"cluster_id": "b-1", "key": key, "descriptors": ["pub", "bar", "tavern"],
         "imr": [{"or": [{"key": "amenity", "operator": "=", "value": "bar"},
                         {"key": "amenity", "operator": "=", "value": "pub"}]}]}
        for key in ("pub", "bar", "tavern")]


@pytest.mark.parametrize("tags,imr", [
    ("amenity=cafe", [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"}]}]),
    ("height>***numeric***", [{"or": [{"key": "height", "operator": ">", "value": "***numeric***"}]}]),
    ("name~***example***", [{"or": [{"key": "name", "operator": "~", "value": "***example***"}]}]),
    ("shop|amenity=kiosk", [{"or": [{"key": "shop", "operator": "=", "value": "kiosk"},
                                    {"key": "amenity", "operator": "=", "value": "kiosk"}]}]),
    ("amenity=***any*** AND cuisine=thai", [{"and": [{"key": "amenity", "operator": "=", "value": "***any***"},
                                                     {"key": "cuisine", "operator": "=", "value": "thai"}]}]),
])
def test_tags_become_filters_as_the_live_index_has_them(tmp_path, tags, imr):
    report, text = convert(write(tmp_path, f'b-1,thing,point,core,"{tags}"\n'))
    assert rows_of(text)[0]["imr"] == imr


def test_rows_without_descriptors_are_skipped_and_counted(tmp_path):
    report, text = convert(write(tmp_path, "b-1,cafe,point,core,amenity=cafe\n,,,,\nb-2, | ,point,core,shop=x\n"))
    assert report.errors == [] and report.skipped_rows == [3, 4]
    assert len(rows_of(text)) == 1


@pytest.mark.parametrize("body,problem", [
    (",cafe,point,core,amenity=cafe\n", "no bundle id"),
    ("b-1,cafe,point,core,amenity=cafe\nb-1,pub,point,core,amenity=pub\n", "used in row 2 too"),
    ("b-1,cafe,point,core,amenity=cafe\nb-2,Cafe|bistro,point,core,amenity=restaurant\n", "'cafe' is in the bundle of row 2"),
    ("b-1,cafe,point,core,\n", "has no tags"),
])
def test_a_sheet_that_cannot_give_shared_ids_is_an_error(tmp_path, body, problem):
    report, text = convert(write(tmp_path, body))
    assert text == "" and any(problem in error for error in report.errors)


def test_a_semicolon_sheet_in_cp1252_reads(tmp_path):
    sheet = tmp_path / "old.csv"
    sheet.write_bytes("index;descriptors;area/point;core/prop;tags\nb-1;café;point;core;amenity=cafe\n".encode("cp1252"))
    report, text = convert(sheet)
    assert rows_of(text)[0]["key"] == "café"


def test_check_fails_on_drift_and_passes_after_writing(tmp_path, capsys):
    sheet = write(tmp_path, "b-1,cafe,point,core,amenity=cafe\n")
    out = tmp_path / "index.jsonl"
    out.write_text('{"cluster_id": "other", "key": "cafe", "imr": [], "descriptors": ["cafe"]}\n')
    assert main(["--sheet", str(sheet), "--out", str(out), "--check"]) == 1
    assert "1 with other ids, filters or descriptors" in capsys.readouterr().err
    assert main(["--sheet", str(sheet), "--out", str(out)]) == 0
    assert main(["--sheet", str(sheet), "--out", str(out), "--check"]) == 0


def test_the_committed_index_file_is_the_committed_sheet():
    """The drift check on the repository's own files (CI runs it)."""
    report, text = convert(SHEET)
    assert report.errors == []
    assert INDEX_FILE.read_text(encoding="utf-8") == text, (
        "datasets/imr-tag-search-indices.jsonl drifts from datasets/SPOT_OSM-tag-bundles.csv: "
        "python -m app.search_engine.bundle_sheet")


def test_every_hit_names_a_bundle_of_the_sheet():
    report, _ = convert(SHEET)
    ids = {bundle.id for bundle in report.bundles}
    file_ids = {json.loads(line)["cluster_id"] for line in INDEX_FILE.read_text(encoding="utf-8").splitlines()}
    assert file_ids == ids and len(ids) == len(report.bundles)


def test_one_index_file_in_the_repository():
    root = bundle_sheet.ROOT
    files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*.jsonl") if ".git" not in p.parts)
    assert files == ["datasets/imr-tag-search-indices.jsonl"]
