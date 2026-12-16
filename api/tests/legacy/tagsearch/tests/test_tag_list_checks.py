"""`datasets/SPOT_OSM-tag-bundles.csv` is
the one tag list, edited through pull requests. Its checks name the row, an Excel round trip gives
the same file, and a change is summed up bundle by bundle.

Before: a row without descriptors was skipped without a word (an empty row passed), any text
passed as an id, a tag without an operator crashed the conversion with a bare ValueError, the
CSV's form was not checked (an editor that quotes every cell rewrote every line of the diff),
Excel could be read but not written back as the list, and there was no summary of a change.
"""

import sys

import pytest

from app.search_engine import bundle_sheet
from app.search_engine.bundle_sheet import COLUMNS, SHEET, convert, lint, main, read_list

sys.path.insert(0, str(bundle_sheet.ROOT / "scripts"))
from bundle_sheet_cli import changes  # noqa: E402  (the command line is in scripts/)

HEADER = ",".join(COLUMNS) + "\n"
A = "5af6d756-4294-4c76-879d-50fc559dcb8c"
B = "1cb186c8-c9a7-4fb1-88c4-156c7e0171a6"
C = "3be33ef8-056e-4725-8fbc-b1a3032d68e2"
GOOD = f'{A},cafe|coffee shop,point,core,"amenity=cafe, shop=coffee"\n{B},pub|bar,point,core,amenity=pub\n'


def write(tmp_path, body, name="list.csv", header=HEADER):
    path = tmp_path / name
    path.write_bytes((header + body).encode("utf-8"))
    return path


def strict_errors(path):
    report, text = convert(path, strict=True)
    return report.errors, text


def test_a_good_list_passes(tmp_path):
    errors, text = strict_errors(write(tmp_path, GOOD))
    assert errors == [] and text.count("\n") == 4


@pytest.mark.parametrize("body,row,problem", [
    (GOOD + ",,,,\n", 4, "empty row"),
    (GOOD + f"{C},,point,core,amenity=bank\n", 4, "has no descriptors"),
    (GOOD + "bank-1,bank,point,core,amenity=bank\n", 4, "is not a UUID"),
    (GOOD + f"{C},bank,POINT/AREA,core,amenity=bank\n", 4, "area/point is 'POINT/AREA'"),
    (GOOD + f"{C},bank,point,CORE/PROP,amenity=bank\n", 4, "core/prop is 'CORE/PROP'"),
    (GOOD + f"{C},bank,point,core,amenity bank\n", 4, "has no operator"),
    (GOOD + f"{C},bank,point,core,amenity=bank=atm\n", 4, "more than once"),
    (GOOD + f"{C},bank,point,core,=bank\n", 4, "has no key"),
    (GOOD + f"{A},bank,point,core,amenity=bank\n", 4, f"bundle id {A} is used in row 2 too"),
    (GOOD + f"{C},Bar|bank,point,core,amenity=bank\n", 4, "descriptor 'bar' is in the bundle of row 3"),
    (GOOD + f"{C},bank,point,core,\n", 4, "has no tags"),
])
def test_a_broken_row_fails_and_names_its_row(tmp_path, body, row, problem):
    errors, text = strict_errors(write(tmp_path, body))
    assert text == ""
    assert any(e.startswith(f"row {row}:") and problem in e for e in errors), errors


def test_other_columns_or_their_order_fail(tmp_path):
    errors, _ = strict_errors(write(tmp_path, GOOD, header="descriptors,index,area/point,core/prop,tags\n"))
    assert any(e.startswith("row 1: the columns must be") for e in errors)


@pytest.mark.parametrize("raw", [
    # every cell quoted (as some editors write), CRLF line ends, a byte order mark
    HEADER + "".join(",".join(f'"{c}"' for c in line.split(",", 4)) + "\n" for line in [f"{A},cafe,point,core,amenity=cafe"]),
    (HEADER + f"{A},cafe,point,core,amenity=cafe\n").replace("\n", "\r\n"),
    "﻿" + HEADER + f"{A},cafe,point,core,amenity=cafe\n",
])
def test_a_list_not_in_its_standard_form_fails(tmp_path, raw):
    path = tmp_path / "list.csv"
    path.write_bytes(raw.encode("utf-8"))
    errors, _ = strict_errors(path)
    assert errors, "a list in another form must fail, else its diff shows every line"


def test_tidy_writes_the_standard_form_with_the_same_rows(tmp_path):
    path = tmp_path / "list.csv"
    path.write_bytes((HEADER + f'"{A}","cafe","point","core","amenity=cafe"\r\n').encode("utf-8"))
    assert main(["--sheet", str(path), "--out", str(tmp_path / "i.jsonl"), "--tidy"]) == 0
    assert path.read_text(encoding="utf-8") == HEADER + f"{A},cafe,point,core,amenity=cafe\n"


def test_the_check_writes_github_annotations_on_the_rows(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    path = write(tmp_path, GOOD + "bank-1,bank,point,core,amenity=bank\n")
    assert main(["--sheet", str(path), "--strict", "--check", "--out", str(tmp_path / "i.jsonl")]) == 1
    out = capsys.readouterr()
    assert ",line=4::row 4: bundle id 'bank-1' is not a UUID" in out.out
    assert "row 4:" in out.err


def test_the_check_fails_on_a_stale_index_file(tmp_path, capsys):
    path = write(tmp_path, GOOD)
    out = tmp_path / "i.jsonl"
    assert main(["--sheet", str(path), "--out", str(out)]) == 0
    path.write_bytes((HEADER + GOOD + f"{C},bank,point,core,amenity=bank\n").encode("utf-8"))
    assert main(["--sheet", str(path), "--out", str(out), "--check"]) == 1
    assert "is stale" in capsys.readouterr().err


def test_another_sheet_stays_lenient_unless_strict(tmp_path):
    """The team's older sheets (rows without descriptors, other ids) still convert with --sheet."""
    path = write(tmp_path, GOOD + "b-9,,,,\n")
    report, text = convert(path)
    assert report.errors == [] and report.skipped_rows == [4]


def test_the_repository_list_passes_every_check():
    header, rows, raw = read_list(SHEET)
    assert lint(rows, header, raw) == []
    report, _ = convert(SHEET, strict=True)
    assert report.errors == [] and len(report.bundles) == len(rows)


def test_an_excel_round_trip_gives_the_same_file(tmp_path):
    pytest.importorskip("openpyxl")
    path = write(tmp_path, GOOD)
    before = path.read_bytes()
    xlsx = tmp_path / "list.xlsx"
    out = tmp_path / "i.jsonl"
    assert main(["--sheet", str(path), "--to-xlsx", str(xlsx)]) == 0
    path.write_text("", encoding="utf-8")
    assert main(["--sheet", str(path), "--out", str(out), "--from-xlsx", str(xlsx)]) == 0
    assert path.read_bytes() == before
    assert out.exists()


def test_an_edited_excel_file_writes_the_csv_and_its_blank_rows_go(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    xlsx = tmp_path / "edited.xlsx"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(list(COLUMNS) + ["comments"])
    sheet.append([A, "cafe", "point", "core", "amenity=cafe", "a note that stays out"])
    sheet.append([None, None, None, None, None, None])
    sheet.append([B, "pub, the old one", "point", "core", "amenity=pub", None])
    book.save(xlsx)
    path = tmp_path / "list.csv"
    assert main(["--sheet", str(path), "--out", str(tmp_path / "i.jsonl"), "--from-xlsx", str(xlsx)]) == 0
    assert path.read_text(encoding="utf-8") == (
        HEADER + f"{A},cafe,point,core,amenity=cafe\n" + f'{B},"pub, the old one",point,core,amenity=pub\n')


def test_an_excel_file_with_a_broken_row_writes_nothing(tmp_path, capsys):
    openpyxl = pytest.importorskip("openpyxl")
    xlsx = tmp_path / "edited.xlsx"
    book = openpyxl.Workbook()
    book.active.append(list(COLUMNS))
    book.active.append(["x-1", "cafe", "point", "core", "amenity=cafe"])
    book.save(xlsx)
    path = write(tmp_path, GOOD)
    assert main(["--sheet", str(path), "--out", str(tmp_path / "i.jsonl"), "--from-xlsx", str(xlsx)]) == 1
    assert "row 2: bundle id 'x-1' is not a UUID" in capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == HEADER + GOOD


def test_the_changes_are_summed_up_bundle_by_bundle(tmp_path):
    old = read_list(write(tmp_path, GOOD, name="old.csv"))[1]
    new = read_list(write(tmp_path, f'{A},cafe|coffee bar,point,core,"amenity=cafe, amenity=coffee_bar"\n'
                                    f"{C},bank,point,core,amenity=bank\n", name="new.csv"))[1]
    text = changes(old, new)
    assert "1 added, 1 removed, 1 altered (2 -> 2 bundles)" in text
    assert f"**bank** (`{C}`)" in text and f"**pub** (`{B}`)" in text
    assert "descriptors +`coffee bar` -`coffee shop`" in text
    assert "tags +`amenity=coffee_bar` -`shop=coffee`" in text


def test_the_changes_against_a_missing_old_list_add_everything(tmp_path, capsys):
    path = write(tmp_path, GOOD)
    empty = tmp_path / "base.csv"
    empty.write_text("")
    assert main(["--sheet", str(path), "--changes", str(empty)]) == 0
    assert "2 added, 0 removed, 0 altered (0 -> 2 bundles)" in capsys.readouterr().out


def test_the_version_is_the_files_hash(tmp_path):
    path = write(tmp_path, GOOD)
    first = bundle_sheet.version(path)
    path.write_bytes((HEADER + GOOD.replace("pub|bar", "pub|bar|tavern")).encode("utf-8"))
    assert len(first) == 16 and bundle_sheet.version(path) != first


def test_ci_checks_the_list_and_sums_up_a_pull_requests_changes():
    # the workflow lives at the root of the repository SPOT
    candidates = [bundle_sheet.ROOT / ".github" / "workflows" / "tests.yml",
                  bundle_sheet.ROOT.parents[2] / ".github" / "workflows" / "api-tests.yml"]
    found = [p for p in candidates if p.exists()]
    if not found:
        import pytest
        pytest.skip("the workflow comes with a later step")
    workflow = found[0].read_text()
    assert "python -m spot_api.tagsearch.bundle_sheet --check" in workflow
    assert "--changes" in workflow and "GITHUB_STEP_SUMMARY" in workflow
    # the Excel round trip runs in CI too: the workflow installs requirements-dev.txt
    assert "requirements-dev.txt" in workflow
    assert "openpyxl" in (bundle_sheet.ROOT.parents[1] / "requirements-dev.txt").read_text()


def test_the_readme_says_how_to_edit_the_tag_list():
    readme = (bundle_sheet.ROOT.parents[1] / "docs" / "tagsearch" / "README.md").read_text()
    assert "#### How to edit the tag list" in readme
    for command in ("--to-xlsx", "--from-xlsx", "--changes", "--tidy", "GET /bundles"):
        assert command in readme


def test_an_unquoted_comma_fails_and_tidy_does_not_drop_the_cell(tmp_path, capsys):
    """A sixth cell was dropped when the row was read, so --tidy wrote the row without
    `amenity=pub` and exited 0."""
    body = f"{A},cafe,point,core,amenity=cafe\n{B},pub|bar,point,core,amenity=bar, amenity=pub\n"
    path = write(tmp_path, body)
    errors, _ = strict_errors(path)
    assert any(e.startswith("row 3: 6 cells, the list has 5 columns") for e in errors)
    assert main(["--sheet", str(path), "--out", str(tmp_path / "i.jsonl"), "--tidy"]) == 1
    assert "amenity=pub" in path.read_text(encoding="utf-8")        # nothing written
    assert main(["--sheet", str(path), "--out", str(tmp_path / "i.jsonl"), "--check"]) == 1


def test_a_list_not_in_utf8_fails_and_names_its_row(tmp_path, capsys):
    """A cp1252 file was read as cp1252 and passed the 'UTF-8' standard form."""
    path = tmp_path / "list.csv"
    path.write_bytes((HEADER + f"{A},café,point,core,amenity=cafe\n").encode("cp1252"))
    assert main(["--sheet", str(path), "--strict", "--check", "--out", str(tmp_path / "i.jsonl")]) == 1
    assert "row 2 is not UTF-8" in capsys.readouterr().err
    with pytest.raises(ValueError, match="not UTF-8"):
        bundle_sheet.bundle_list(path)
