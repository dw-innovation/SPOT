"""Bundle lab: applying selected rows of the change list and the trial's verdicts (invented data)."""

import pandas as pd
import pytest

from bundle_lab import apply, changes, trial

BASE = pd.DataFrame([
    {"index": "a", "descriptors": "pub|bar", "area/point": "point", "core/prop": "core", "tags": "amenity=pub"},
    {"index": "b", "descriptors": "café|coffee shop", "area/point": "point", "core/prop": "core",
     "tags": "amenity=cafe"},
])


def row(rid, kind="descriptor_add", bundle="a", field="descriptors", before="", after="", decision="",
        verdict="", needs_import="", target=""):
    return {"id": rid, "kind": kind, "group": kind, "bundle_index": bundle, "field": field, "before": before,
            "after": after, "target_index": target, "needs_import": needs_import, "trial_verdict": verdict,
            "team_decision": decision}


ROWS = pd.DataFrame([
    row("L1", "fix", before="bar", after="cocktail bar", decision="accept", verdict="keep: x"),
    row("G1", "fix", before="cocktail bar", after="cocktail lounge", decision="Accept (team)", verdict="drop: y"),
    row("G2", "new_core", bundle="", field="bundle", after="descriptors: tea room\ntags: shop=tea",
        decision="reject", verdict="keep: z", needs_import="shop (dropped)"),
    row("P1", "descriptor_add", bundle="b", after="espresso bar", verdict="keep"),
])


def test_select_by_team_decision_trial_verdict_kind_and_import():
    assert list(apply.select(ROWS)["id"]) == ["L1", "G1"]                      # accept, any case
    assert list(apply.select(ROWS, "keep")["id"]) == ["L1", "G2", "P1"]
    assert list(apply.select(ROWS, "all", kinds=["fix"])["id"]) == ["L1", "G1"]
    assert list(apply.select(ROWS, "all", without_import=True, exclude=["P1"])["id"]) == ["L1", "G1"]
    with pytest.raises(ValueError):
        apply.select(ROWS, "maybe")


def test_rows_that_build_on_a_left_out_row_stop_the_run_or_are_skipped():
    rows = ROWS.to_dict(orient="records")
    out = apply.apply_selected(BASE, rows)
    assert out.sheet.at[0, "descriptors"] == "pub|cocktail lounge" and len(out.sheet) == 3
    assert out.applied == ["L1", "G1", "G2", "P1"] and BASE.at[0, "descriptors"] == "pub|bar"
    with pytest.raises(changes.StaleRow, match="G1"):
        apply.apply_selected(BASE, rows[1:])
    out = apply.apply_selected(BASE, rows[1:], skip_stale=True)
    assert [r for r, _ in out.skipped] == ["G1"] and out.applied == ["G2", "P1"]


def test_a_row_that_doubles_a_descriptor_is_refused():
    double = [row("X1", bundle="b", after="Pub")]                    # the index lowercases: 'pub' twice
    with pytest.raises(changes.StaleRow, match="two bundles"):
        apply.apply_selected(BASE, double)
    assert apply.apply_selected(BASE, double, skip_stale=True).skipped[0][0] == "X1"


def test_build_writes_the_sheet_the_chat_reads(tmp_path):
    path = tmp_path / "changes.xlsx"
    changes.write_changes(ROWS.to_dict(orient="records"), "", path)
    base = tmp_path / "base.xlsx"
    BASE.to_excel(base, index=False)
    out = tmp_path / "new.xlsx"
    result = apply.build(out, base, path)                                     # the team's accepted rows
    assert result.applied == ["L1", "G1"]
    sheet = pd.read_excel(out, sheet_name=apply.SHEET_NAME)
    assert list(sheet["descriptors"]) == ["pub|cocktail lounge", "café|coffee shop"]
    # the verdict column survives a rewrite of the list
    assert changes.read_changes(path).set_index("id").at["G1", "trial_verdict"] == "drop: y"


def test_suspects_and_verdicts():
    base = {("user", "dev", "", "inn"): {"rank": 1, "rel": 1, "top": "a"},
            ("user", "dev", "", "tea"): {"rank": 0, "rel": 0, "top": ""},
            ("user", "holdout", "", "bar"): {"rank": 1, "rel": 1, "top": "a"}}
    full = {("user", "dev", "", "inn"): {"rank": 2, "rel": 2, "top": changes.new_id("G2")},
            ("user", "dev", "", "tea"): {"rank": 1, "rel": 1, "top": changes.new_id("G2")},
            ("user", "holdout", "", "bar"): {"rank": 3, "rel": 3, "top": "b"}}
    expected = {("user", "dev", "", "inn"): {"a"}, ("user", "dev", "", "tea"): {changes.new_id("G2")}}
    rows = ROWS.to_dict(orient="records") + [row("T1", "fix", field="tags", before="amenity=pub", after="amenity=bar")]
    sus = trial.suspects(rows, base, full, expected)
    assert sus == {"L1": ["user:inn"], "G1": ["user:inn"], "G2": ["user:inn"]}   # held-out never decides
    assert trial.dev_score(full) == (1.5, 1.5) and trial.compare(base, full) == (1, 1)
    loo = {"delta_strict": -0.5, "delta_rel": -0.2, "better_without": 1, "worse_without": 0}
    assert trial.verdict(rows[2], sus["G2"], loo).startswith("drop")
    assert trial.verdict(rows[2], sus["G2"], {**loo, "delta_rel": 0.3}).startswith("keep (mixed)")
    assert trial.verdict(rows[3], None, None).startswith("keep: no dev phrase")
    assert trial.verdict(rows[4], None, None).startswith("keep: no effect")
    assert trial.verdict(row("S1", "split"), ["user:inn"], loo).startswith("keep for now")
    # a row a split builds on is judged with the split
    assert trial.verdict(rows[0], sus["L1"], {**loo, "also_left_out": ["S1"]}, {"S1"}).startswith("keep: leaving")


def test_heldout_phrases_that_became_descriptors():
    testset = [{"phrase": "tea room", "split": "holdout", "source": "user"},
               {"phrase": "pub", "split": "holdout", "source": "user"},
               {"phrase": "tea-room", "split": "dev", "source": "wiki"}]
    after = apply.apply_selected(BASE, [ROWS.to_dict(orient="records")[2]]).sheet
    assert trial.heldout_new_descriptors(testset, after, BASE) == {"tea room"}


def test_split_verdict_reads_dev_sentences_only():
    table = pd.DataFrame([
        {"row": "S1", "part": "dev", "candidate perfect": 1.0, "baseline perfect": 1.0,
         "candidate entities": 1.0, "baseline entities": 1.0},
        {"row": "S1", "part": "held-out", "candidate perfect": 0.0, "baseline perfect": 1.0,
         "candidate entities": 0.0, "baseline entities": 1.0}])
    assert trial.split_verdict(table, (3, 3)).startswith("keep: a split")
    table.loc[0, "candidate entities"] = 0.5
    assert trial.split_verdict(table, (3, 3)).startswith("drop: a split")
    assert trial.split_verdict(table.iloc[0:0], (3, 3)).startswith("keep: a split; no benchmark")


def test_the_tag_list_csv_and_a_verdict_column_of_its_own(tmp_path):
    # The rows a later judgment keeps, applied to the tag list (a CSV read as text).
    sheet = tmp_path / "list.csv"
    sheet.write_text("index,descriptors,area/point,core/prop,tags\n"
                     "a,pub|bar,point,core,amenity=pub\n"
                     "b,café|coffee shop,,core,amenity=cafe\n", encoding="utf-8")
    path = tmp_path / "changes.xlsx"
    rows = ROWS.to_dict(orient="records")
    changes.write_changes(rows, "", path)
    listed = pd.read_excel(path, sheet_name="changes", dtype=str, keep_default_na=False)
    listed["rejudged"] = ["keep", "drop", "keep: a new bundle", ""]
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        listed.to_excel(writer, sheet_name="changes", index=False)
    out = tmp_path / "out.xlsx"
    result = apply.build(out, sheet, path, rows="keep", verdict_column="rejudged")
    assert result.applied == ["L1", "G2"]
    written = pd.read_excel(out, dtype=str, keep_default_na=False)
    assert list(written.columns) == ["index", "descriptors", "area/point", "core/prop", "tags"]
    assert written.loc[0, "descriptors"] == "pub|cocktail bar" and written.loc[1, "area/point"] == ""
    assert written.loc[2, "tags"] == "shop=tea" and len(written) == 3
    with pytest.raises(ValueError, match="no column"):
        apply.build(out, sheet, path, rows="keep", verdict_column="nowhere")
