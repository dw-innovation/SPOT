"""The pair/triple combination search and distance-band helpers, on invented cache
rows (no network, no hub call)."""

from __future__ import annotations

import json

from image_lab import combos, entity_cache


def write_cache(tmp_path, monkeypatch, image_id: str, rows: dict[str, dict]) -> None:
    monkeypatch.setattr(entity_cache, "CACHE", tmp_path)
    for name, row in rows.items():
        path = entity_cache.cache_path(image_id, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"name": name, "tags": None, **row}))


def test_is_landmark_matches_a_whole_word_not_a_bare_substring():
    assert combos.is_landmark("tower")
    assert combos.is_landmark("water tower")
    assert combos.is_landmark("windmill")
    assert combos.is_landmark("bench") is False
    # "tower" must not match inside an unrelated word
    assert combos.is_landmark("towery nonsense") is False


def test_radii_for_pair_adds_the_band_radius_when_known():
    radii = combos.radii_for_pair("far", None)
    assert combos.BAND_RADIUS_M["far"] in radii
    for r in combos.NEAR_RADII_M:
        assert r in radii


def test_radii_for_pair_is_just_the_base_ladder_with_no_bands():
    assert combos.radii_for_pair(None, None) == tuple(sorted(combos.NEAR_RADII_M))


def test_bands_by_name_reads_the_extended_schemas_object_distances():
    object_distances = [{"object": "Lighthouse", "distance_band": "far", "direction": "left"}]
    bands = combos.bands_by_name(object_distances)
    assert bands == {"lighthouse": "far"}


def test_bands_by_name_with_none_is_empty():
    assert combos.bands_by_name(None) == {}


def test_pick_anchor_is_the_rarest_entity_with_no_bands(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 500, "points": []},
        "bakery": {"n_results": 5, "points": []},
    })
    anchor, ranked = combos.pick_anchor("img1", ["cafe", "bakery"])
    assert anchor == "bakery"
    assert ranked == ["bakery", "cafe"]


def test_pick_anchor_prefers_a_far_landmark_over_the_rarest_plain_object(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "bakery": {"n_results": 5, "points": []},       # rarer than the tower by count alone
        "tower": {"n_results": 50, "points": []},
    })
    object_distances = [{"object": "tower", "distance_band": "far"}, {"object": "bakery", "distance_band": "close"}]
    anchor, ranked = combos.pick_anchor("img1", ["bakery", "tower"], object_distances)
    assert anchor == "tower"
    assert ranked[0] == "tower"          # moved to the front of the rarity order


def test_pick_anchor_falls_back_to_rarity_when_the_landmark_has_no_results(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "bakery": {"n_results": 5, "points": []},
        "tower": {"n_results": 0, "points": []},        # a tag-search mismap: no results at all
    })
    object_distances = [{"object": "tower", "distance_band": "far"}]
    anchor, ranked = combos.pick_anchor("img1", ["bakery", "tower"], object_distances)
    assert anchor == "bakery"


def test_search_combos_prefers_a_triple_that_leaves_fewer_points(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "anchor": {"n_results": 100, "points": [[50.0, 7.0, None], [50.1, 7.1, None], [50.2, 7.2, None]]},
        "p1": {"n_results": 10, "points": [[50.0, 7.0, None], [50.1, 7.1, None]]},
        "p2": {"n_results": 10, "points": [[50.0, 7.0, None]]},
    })
    best = combos.search_combos("img1", ["anchor", "p1", "p2"])
    assert best is not None
    assert best["kind"] == "triple"
    assert set(best["partners"]) == {"p1", "p2"}
    assert best["n_results"] == 1           # only the point all three share


def test_search_combos_falls_back_to_a_pair_when_no_triple_clears_any_radius(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "anchor": {"n_results": 2, "points": [[50.0, 7.0, None], [60.0, 8.0, None]]},
        "p1": {"n_results": 1, "points": [[50.0001, 7.0001, None]]},   # ~13 m from the first anchor point
        "p2": {"n_results": 1, "points": [[70.0, 9.0, None]]},         # far from everything
    })
    # Only one partner (p1) is within 50 m of any anchor point, so no triple (which needs both
    # partners near the anchor at the same radius) can clear 50 m either: the pair wins.
    best = combos.search_combos("img1", ["anchor", "p1", "p2"], base_radii=(50,))
    assert best is not None
    assert best["kind"] == "pair"
    assert best["partners"] == ["p1"]


def test_search_combos_is_none_when_the_anchor_has_no_cached_results(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {"anchor": {"n_results": 0, "points": []}})
    assert combos.search_combos("img1", ["anchor"]) is None


def test_search_combos_is_none_with_fewer_than_two_partners():
    assert combos.search_combos("img1", ["anchor"]) is None


def test_with_name_filter_narrows_the_anchor_when_visible_text_matches():
    anchor_row = {"n_results": 2, "points": [[50.0, 7.0, "La Crète"], [51.0, 8.0, "Other"]]}
    override = combos.with_name_filter("img1", "restaurant", anchor_row, ["LA CRETE"])
    assert override == {"name": "restaurant", "points": [[50.0, 7.0, "La Crète"]], "n_results": 1}


def test_with_name_filter_is_none_without_visible_text():
    anchor_row = {"n_results": 1, "points": [[50.0, 7.0, "Somewhere"]]}
    assert combos.with_name_filter("img1", "restaurant", anchor_row, []) is None


def test_best_rule_keeps_the_plain_top_3_when_it_already_hits(tmp_path, monkeypatch):
    # The plain rule (rarest 3, capped) already lands within the hit radius: the combination
    # search must not run at all (it would only risk losing the hit, see the module docstring).
    # "church" and "bakery" are not in `variants.GENERIC_NOUNS`, unlike "tree" or "bench".
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 2, "points": [[50.001, 7.0, None], [50.002, 7.0, None]]},
        "church": {"n_results": 5, "points": []},
        "bakery": {"n_results": 5, "points": []},
    })
    scene = {"key_objects": ["cafe"], "objects": ["cafe", "church", "bakery"], "visible_text": []}
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = combos.best_rule("img1", scene, ["cafe", "church", "bakery"], truth)
    assert result["combo"] is None
    assert result["score"]["hit"] is True
    assert result["names"] == ["cafe", "church", "bakery"]


def test_best_rule_searches_combinations_when_the_plain_top_3_misses(tmp_path, monkeypatch):
    # "church" (n=5) is the rarest of the three, so it is the anchor; all three entities'
    # combined, unfiltered points (40+5+8 = 53) are over the 50-result cap, so the plain top-3
    # misses despite all three sharing one point near the truth. The triple search narrows the
    # anchor ("church") to just that shared point, and the result is scored on that narrowed set
    # alone (each method on its own narrowed result, not the partners' whole box).
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 40, "points": [[50.0001, 7.0001, None]] + [[65.0, 13.0, None]] * 39},
        "church": {"n_results": 5, "points": [[50.0001, 7.0001, None], [61.0, 9.0, None],
                                              [62.0, 10.0, None], [63.0, 11.0, None], [64.0, 12.0, None]]},
        "bakery": {"n_results": 8, "points": [[50.0001, 7.0001, None]] + [[65.0, 13.0, None]] * 7},
    })
    scene = {"key_objects": ["cafe"], "objects": ["cafe", "church", "bakery"], "visible_text": []}
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = combos.best_rule("img1", scene, ["cafe", "church", "bakery"], truth)
    assert result["combo"] is not None
    assert result["combo"]["kind"] == "triple"
    assert result["combo"]["anchor"] == "church"
    assert result["combo"]["n_results"] == 1
    assert result["score"]["hit"] is True
    assert result["score"]["n_results"] == 1


def test_best_rule_scores_a_rescue_on_its_narrowed_anchor_not_the_partners_whole_box(tmp_path, monkeypatch):
    # The partners alone have far more than 50 points in the box; the narrowed anchor has 1.
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 400, "points": [[50.0001, 7.0001, None]] + [[65.0, 13.0, None]] * 399},
        "church": {"n_results": 60, "points": [[50.0001, 7.0001, None]] + [[61.0, 9.0, None]] * 59},
        "bakery": {"n_results": 300, "points": [[50.0001, 7.0001, None]] + [[65.0, 13.0, None]] * 299},
    })
    scene = {"key_objects": ["cafe"], "objects": ["cafe", "church", "bakery"], "visible_text": []}
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = combos.best_rule("img1", scene, ["cafe", "church", "bakery"], truth)
    assert result["combo"] is not None
    assert result["score"]["n_results"] == result["combo"]["n_results"] == 1
    assert result["score"]["hit"] is True


def test_best_rule_falls_back_to_the_plain_list_when_nothing_combines(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 500, "points": [[60.0, 8.0, None]] * 30},    # all far from the truth
        "bench": {"n_results": 10, "points": [[61.0, 9.0, None]]},        # far from "cafe" too
    })
    scene = {"key_objects": ["cafe"], "objects": ["cafe", "bench"], "visible_text": []}
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = combos.best_rule("img1", scene, ["cafe", "bench"], truth)
    assert result["combo"] is None
    # `variant_b` ranks the plain list by rarity (bench: 10 < cafe: 500), key objects or not.
    assert result["names"] == ["bench", "cafe"]


def test_best_rule_never_looks_at_the_true_spot_to_decide_on_the_rescue(tmp_path, monkeypatch):
    # The plain list stays within the 50-result cap but misses the true spot: a live query cannot
    # know that, so the rule keeps the plain list and does not search (rescuing on the plain list's own miss
    # would use the true location).
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 3, "points": [[60.0, 8.0, None]] * 3},
        "church": {"n_results": 4, "points": [[60.0, 8.0, None]] * 4},
        "bakery": {"n_results": 5, "points": [[60.0, 8.0, None]] * 5},
    })
    scene = {"key_objects": ["cafe"], "objects": ["cafe", "church", "bakery"], "visible_text": []}
    far = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    near = {"lat": 60.0, "lon": 8.0, "hit_radius_m": 300}
    missed = combos.best_rule("img1", scene, ["cafe", "church", "bakery"], far)
    found = combos.best_rule("img1", scene, ["cafe", "church", "bakery"], near)
    assert missed["combo"] is None and missed["score"]["hit"] is False
    assert found["combo"] is None and found["score"]["hit"] is True
    assert missed["names"] == found["names"]
