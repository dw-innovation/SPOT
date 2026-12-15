"""The chat reads its object and property names from
`data/SPOT_OSM-tag-bundles.csv`, a byte-for-byte copy of the one tag list (the tag search
repository's `datasets/SPOT_OSM-tag-bundles.csv`) made by `scripts/tag_list.py`, which also checks
for drift. Before, it read its own spreadsheet (`data/SPOT_OSM-tag-bundles.xlsx`), kept in sync by
hand."""

import importlib.util
import sys
from pathlib import Path

import pytest

from spot_chat.descriptors import DATA_DIR, Descriptors

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("tag_list", ROOT / "scripts" / "tag_list.py")
tag_list = importlib.util.module_from_spec(spec)
sys.modules["tag_list"] = tag_list
spec.loader.exec_module(tag_list)

LIST = ("index,descriptors,area/point,core/prop,tags\n"
        '5af6d756-4294-4c76-879d-50fc559dcb8c,cafe|coffee shop,point,core,"amenity=cafe, shop=coffee"\n'
        "1cb186c8-c9a7-4fb1-88c4-156c7e0171a6,height,,prop,height>***numeric***\n")


def test_the_chat_reads_the_csv_copy_by_default(monkeypatch):
    monkeypatch.delenv("SPOT_BUNDLES_PATH", raising=False)
    source = (ROOT / "spot_chat" / "descriptors.py").read_text()
    assert 'DATA_DIR / "SPOT_OSM-tag-bundles.csv"' in source
    assert (DATA_DIR / "SPOT_OSM-tag-bundles.csv").is_file()


def test_a_csv_table_gives_names_and_properties(tmp_path):
    path = tmp_path / "list.csv"
    path.write_text(LIST, encoding="utf-8")
    table = Descriptors.load(path)
    assert {"cafe", "coffee shop"} <= set(table.entities)
    assert "height" in table.properties


def test_the_csv_copy_gives_the_same_tables_as_a_spreadsheet_of_it(tmp_path):
    # The CSV is read as the spreadsheet was. Until the bundles the list had the old spreadsheet's
    # content, so the two files were compared; the list has changed since (the bundles),
    # so the copy is compared with a spreadsheet written from itself.
    openpyxl = pytest.importorskip("openpyxl")
    import csv
    copy = DATA_DIR / "SPOT_OSM-tag-bundles.csv"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "SPOT_OSM-tag-bundles"
    for row in csv.reader(copy.open(encoding="utf-8")):
        sheet.append([cell if cell != "" else None for cell in row])
    book.save(tmp_path / "list.xlsx")
    a, b = Descriptors.load(tmp_path / "list.xlsx"), Descriptors.load(copy)
    assert a.entity_display == b.entity_display and len(a.entity_display) > 8000
    assert {k: repr(v) for k, v in a.properties.items()} == {k: repr(v) for k, v in b.properties.items()}


def test_a_drifted_copy_fails_the_check(tmp_path, capsys):
    master, copy = tmp_path / "master.csv", tmp_path / "copy.csv"
    master.write_text(LIST, encoding="utf-8")
    copy.write_text(LIST.replace("coffee shop", "coffeehouse"), encoding="utf-8")
    assert tag_list.main(["--from", str(master), "--out", str(copy), "--check"]) == 1
    assert "1 altered" in capsys.readouterr().err
    assert tag_list.main(["--from", str(master), "--out", str(copy)]) == 0
    assert tag_list.main(["--from", str(master), "--out", str(copy), "--check"]) == 0


def test_the_committed_copy_is_the_list():
    if tag_list.master() is None:
        pytest.skip("the tag list (kid2-spot-osm-tag-search-api) is not checked out next to this repository")
    assert tag_list.main(["--check"]) == 0, "python3 scripts/tag_list.py"
