"""Bundle lab: the change-list engine and the lint's checks (invented data)."""

import pandas as pd
import pytest

from bundle_lab import changes, lint


def sheet(*rows):
    return pd.DataFrame([{"index": i, "index_old": n, "descriptors": d, "area/point": g, "core/prop": "core", "tags": t}
                         for n, (i, d, t, g) in enumerate(rows)])


BASE = sheet(
    ("a", "pub|bar| tavern |bar", "amenity=bar, amenity=pub, amenity=pub", "point"),
    ("b", "café|coffee shop", "amenity=cafe", "point"),
    ("c", "grove|wood|tree farm", "landuse=forest, natural=wood", "area"),
)


def row(kind, bundle="a", field="descriptors", before="", after="", target="", rid="X1"):
    return {"id": rid, "kind": kind, "bundle_index": bundle, "field": field, "before": before, "after": after,
            "target_index": target}


def test_item_edits_replace_in_place_add_and_remove():
    assert changes.edit_items(["pub", "bar", "inn"], ["bar"], ["cocktail bar"]) == ["pub", "cocktail bar", "inn"]
    # unequal lengths: all new items where the first old one was
    assert changes.edit_items(["x, y", "z"], ["x, y"], ["x", "y"]) == ["x", "y", "z"]
    assert changes.edit_items(["pub", "bar"], [], ["inn"]) == ["pub", "bar", "inn"]
    assert changes.edit_items(["pub", "bar"], ["bar"], []) == ["pub"]
    # cleaned and without exact duplicates
    assert changes.edit_items([" pub ", "bar", "bar"], ["bar"], ["bar"]) == ["pub", "bar"]
    with pytest.raises(changes.StaleRow):
        changes.edit_items(["pub"], ["bar"], [])


def test_apply_rows_cover_every_kind_and_keep_the_base_unchanged():
    rows = [
        row("fix", field="tags", before="amenity=pub", after="amenity=pub"),                  # duplicate tag
        row("descriptor_move", bundle="a", before="tavern", target="b", rid="X2"),
        row("fix", bundle="b", field="area/point", before="point", after="area", rid="X3"),
        row("split", bundle="c", before="tree farm", rid="X4",
            after="descriptors: tree farm|plantation\ntags: landuse=forest\narea/point: area"),
        row("new_core", bundle="", after="descriptors: tea room\ntags: amenity=cafe AND cuisine=tea", rid="X5"),
        row("merge", bundle="b", target="a", rid="X6"),
    ]
    out = changes.apply_rows(BASE, rows)
    assert list(BASE["descriptors"])[0] == "pub|bar| tavern |bar"                              # a copy was edited
    a = out[out["index"] == "a"].iloc[0]
    assert a["descriptors"] == "pub|bar|café|coffee shop|tavern"                              # merged b, got tavern
    assert a["tags"] == "amenity=bar, amenity=pub, amenity=cafe"
    assert "b" not in set(out["index"])
    c = out[out["index"] == "c"].iloc[0]
    assert c["descriptors"] == "grove|wood" and c["tags"] == "natural=wood"                   # split took both
    new = out[~out["index"].isin(["a", "c"])]
    assert len(new) == 2 and set(new["core/prop"]) == {"core"}
    split_row = new[new["descriptors"] == "tree farm|plantation"].iloc[0]
    assert split_row["area/point"] == "area" and split_row["index"] == changes.new_id("X4")
    # the same list gives the same sheet
    assert changes.apply_rows(BASE, rows).equals(out)


def test_whole_cell_rows_and_stale_rows():
    cell = BASE.at[0, "descriptors"]
    out = changes.apply_rows(BASE, [row("fix", before=cell, after="pub|bar|tavern")])
    assert out.at[0, "descriptors"] == "pub|bar|tavern"
    with pytest.raises(changes.StaleRow):
        changes.apply_rows(BASE, [row("fix", bundle="b", field="area/point", before="area", after="point")])
    with pytest.raises(changes.StaleRow):
        changes.apply_rows(BASE, [row("descriptor_remove", bundle="zz", before="pub")])
    # a note about another file changes no sheet
    assert changes.apply_rows(BASE, [row("fix", field="source_file", before="x", after="y")]).equals(BASE)


def test_write_changes_keeps_other_sources_and_team_decisions(tmp_path):
    path = tmp_path / "changes.xlsx"
    first = [{"id": "L001", "kind": "fix", "source": "lint:format", "team_decision": ""},
             {"id": "N001", "kind": "new_core", "source": "gaps", "team_decision": ""}]
    changes.write_changes(first, "lint", path)
    df = changes.read_changes(path)
    df.loc[df["id"] == "L001", "team_decision"] = "accept"
    changes.write_changes(df.to_dict(orient="records"), "", path)
    changes.write_changes([{"id": "L001", "kind": "fix", "source": "lint:format", "before": "new"}], "lint", path)
    df = changes.read_changes(path).set_index("id")
    assert list(df.index) == ["L001", "N001"]          # rewritten rows keep their place: later rows build on them
    assert df.at["L001", "team_decision"] == "accept" and df.at["L001", "before"] == "new"
    # a measured row keeps its trial result when it is written again unchanged, not when it changes
    df = df.reset_index()
    df.loc[df["id"] == "L001", "trial_result"] = "measured"
    changes.write_changes(df.to_dict(orient="records"), "", path)
    changes.write_changes([{"id": "L001", "kind": "fix", "source": "lint:format", "before": "new"}], "lint", path)
    assert changes.read_changes(path).set_index("id").at["L001", "trial_result"] == "measured"
    changes.write_changes([{"id": "L001", "kind": "fix", "source": "lint:format", "before": "newer"}], "lint", path)
    assert changes.read_changes(path).set_index("id").at["L001", "trial_result"] == ""


def test_check_rows_refuses_a_descriptor_twice_in_one_bundle():
    curly = sheet(("a", "politician's office|Politician\u2019s Office", "office=politician", "point"))
    with pytest.raises(ValueError, match="twice in one bundle"):
        lint.check_rows(curly, [row("fix", before="Politician\u2019s Office", after="Politician's Office")])
    lint.check_rows(curly, [row("fix", before="Politician\u2019s Office", after="")])


def test_cleaned_cell_and_typography():
    new, problems = lint.cleaned_cell("Pub | bar||bar |pub", "descriptors")
    assert new == "Pub|bar"
    assert any("stray spaces" in p for p in problems) and any("empty" in p for p in problems)
    assert any("duplicate: 'pub'" in p for p in problems)                    # case-only duplicates too
    new, problems = lint.cleaned_cell("amenity=pub, amenity=bar, ", "tags")
    assert new == "amenity=pub, amenity=bar" and problems == ["empty item"]
    assert lint.typography_fixes("self‑service kiosk, Bob’s") == "self-service kiosk, Bob's"


def test_typo_and_plural_helpers():
    assert lint.one_edit("anaimal", "animal") and lint.one_edit("tobacoc", "tobacco")
    assert not lint.one_edit("animal", "animals shop")
    assert lint.singular("bus stops") == "bus stop" and lint.singular("glass") == "glass"
    found = lint.likely_typos({0: ["animal shelter", "animal clinic"], 1: ["animal park", "anaimal rescue"]})
    assert [(i, w, near) for i, _, w, near in found] == [(1, "anaimal", "animal")]


def test_parse_tag_reads_and_groups_and_operators():
    assert lint.parse_tag("amenity=***any*** AND cuisine~pizza") == [("amenity", "=", "***any***"),
                                                                    ("cuisine", "~", "pizza")]
    assert lint.parse_tag('crossing=["zebra"|"marked"]') == [("crossing", "=", '["zebra"|"marked"]')]
