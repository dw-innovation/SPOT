"""Bundle lab: gap rows from hand-checked entries, the held-out guard, the `gap` source (invented data)."""

import pandas as pd
import pytest

from bundle_lab import changes, gaps, retrieval

SHEET = pd.DataFrame([
    {"index": "aaaa-1", "descriptors": "kiosk|news stand|cigarette shop", "area/point": "point", "core/prop": "core",
     "tags": "shop=kiosk, shop=tobacco"},
    {"index": "bbbb-2", "descriptors": "bus stop|bus terminal", "area/point": "point", "core/prop": "core",
     "tags": "highway=bus_stop"},
    {"index": "cccc-3", "descriptors": "bus station", "area/point": "point", "core/prop": "core",
     "tags": "amenity=bus_station"},
    {"index": "dddd-4", "descriptors": "DIY store|hardware shop", "area/point": "point", "core/prop": "core",
     "tags": "shop=doityourself"},
])

ENTRIES = [
    {"id": "G1", "kind": "split", "bundle": "aaaa", "move": "cigarette shop",
     "descriptors": "tobacco shop|tobacconist|cigarette shop", "tags": "shop=tobacco", "answers": ["tobacco store"]},
    {"id": "G2", "kind": "new_core", "descriptors": "toy store|toy shop", "tags": "shop=toys", "answers": ["toys shop"]},
    {"id": "G3", "kind": "fix", "bundle": "dddd", "tags": "shop=hardware"},
    {"id": "G4", "kind": "descriptor_add", "bundle": "cccc", "add": "coach station|bus depot"},
    {"id": "G5", "kind": "descriptor_move", "bundle": "bbbb", "move": "bus terminal", "target": "cccc"},
]


def rows():
    return [gaps.to_row(e, SHEET) for e in ENTRIES]


def test_entries_become_rows_that_apply_alone_and_together():
    out = changes.apply_rows(SHEET, rows())
    by_name = {d.split("|")[0]: (d, t) for d, t in zip(out["descriptors"], out["tags"])}
    assert by_name["kiosk"] == ("kiosk|news stand", "shop=kiosk")                  # the tag and descriptor left
    assert by_name["tobacco shop"][1] == "shop=tobacco"
    assert by_name["toy store"][1] == "shop=toys"
    assert by_name["DIY store"][1] == "shop=doityourself, shop=hardware"
    assert by_name["bus station"][0] == "bus station|coach station|bus depot|bus terminal"
    assert by_name["bus stop"][0] == "bus stop"
    # the new bundles' ids come from the row ids, so the same entries give the same sheet
    assert gaps.receiver(ENTRIES[0], SHEET) == changes.new_id("G1") in set(out["index"])
    assert gaps.receiver(ENTRIES[4], SHEET) == "cccc-3"
    for r in rows():
        changes.apply_rows(SHEET, [r])
    with pytest.raises(ValueError):
        gaps.resolve(SHEET, "zzzz")


def test_entry_parts_separate_new_and_moved_descriptors():
    parts = gaps.entry_parts(ENTRIES[0])
    assert parts["new_descriptors"] == ["tobacco shop", "tobacconist"]
    assert parts["moved"] == ["cigarette shop"]
    assert gaps.entry_parts({"kind": "fix", "before": "shop=rental", "tags": "shop=rental, shop=chocolate"})["tags"] \
        == ["shop=chocolate"]


def test_guard_refuses_held_out_phrases_but_not_the_canonical_name():
    held = {"tobacconist", "toy store"}
    assert sorted(gaps.guard(ENTRIES, held)) == ["G1: 'tobacconist'", "G2: 'toy store'"]
    assert gaps.guard(ENTRIES, held, {"G2": {"toy store"}}) == ["G1: 'tobacconist'"]


def test_gap_split_is_fixed_per_phrase():
    words = [f"phrase {n}" for n in range(400)]
    first = [gaps.gap_split(w) for w in words]
    assert first == [gaps.gap_split(w) for w in reversed(words)][::-1]
    assert 0.6 < first.count("dev") / len(first) < 0.8
    assert gaps.gap_split("Toy-Store") == gaps.gap_split("toy store")


def test_gap_phrases_take_preset_terms_and_untested_answers_and_relabel_the_rest():
    presets = [{"tags": {"shop": "toys"}, "name": "Toy Store", "terms": ["games", "teddy", "toy shop"]},
               {"tags": {"shop": "hardware"}, "name": "Hardware Store", "terms": ["tools"]},
               {"tags": {"shop": "toys", "second_hand": "yes"}, "name": "Used Toys", "terms": ["old toys"]}]
    tested = {"tobacco store"}
    descriptors = {"toy shop"}
    phrases, relabel = gaps.gap_phrases(ENTRIES, SHEET, presets, tested, descriptors)
    assert phrases["games"] == [changes.new_id("G2")]
    assert phrases["tools"] == ["dddd-4"]
    assert phrases["toys shop"] == [changes.new_id("G2")]      # an answer no other source holds
    assert "toy shop" not in phrases                             # a descriptor: the descriptor source tests it
    assert "old toys" not in phrases                             # the preset's tags are no alternative of the row
    assert relabel == {"tobacco store": [changes.new_id("G1")]}


def test_world_count_and_demand():
    counts = {("highway", "primary"): 10, ("highway", "residential"): 50, ("oneway", "yes"): 30, ("shop", "toys"): 7}

    def lookup(k, v):
        return {"all": counts[(k, v)]} if (k, v) in counts else {}

    assert gaps.world_count(["shop=toys", "highway=primary"], lookup) == 17
    assert gaps.world_count(["amenity=***any*** AND shop=toys"], lookup) == 7          # wildcards are skipped
    # a tag shared by every AND group caps the sum
    assert gaps.world_count(["highway=primary AND oneway=yes", "highway=residential AND oneway=yes"], lookup) == 30
    total, found = gaps.demand_of(["Toy Store", "toy store", "games"], {"toy store": 5, "games": 2})
    assert (total, found) == (7, [("toy store", 5), ("games", 2)])


def test_relabel_counts_the_extra_bundle_as_right():
    row = {"source": "user", "phrase": "tobacco store", "expected_ids": ["aaaa-1"], "expected_imrs": []}
    ranked = [("new", "x"), ("aaaa-1", "y")]
    assert retrieval.rank_of(row, ranked) == 2
    assert retrieval.rank_of({**row, "expected_ids": row["expected_ids"] + ["new"]}, ranked) == 1
