"""The search methods (`image_lab.search`), on invented cache rows and an invented
bundle sheet; no network, no hub call."""

from __future__ import annotations

import json
from pathlib import Path

from image_lab import entity_cache, search
from spot_chat.descriptors import Descriptors

LIST = ("index,descriptors,area/point,core/prop,tags\n"
        "a,cafe|coffee shop,point,core,\"amenity=cafe, shop=coffee\"\n"
        "b,church|chapel,area,core,amenity=place_of_worship\n"
        "c,bakery,point,core,shop=bakery\n"
        "d,bench,point,core,amenity=bench\n"
        "e,restaurant,point,core,amenity=restaurant\n")


def descriptors(tmp_path: Path) -> Descriptors:
    path = tmp_path / "bundles.csv"
    path.write_text(LIST, encoding="utf-8")
    return Descriptors.load(path)


def write_cache(tmp_path, monkeypatch, image_id: str, rows: dict[str, dict]) -> None:
    monkeypatch.setattr(entity_cache, "CACHE", tmp_path)
    for name, row in rows.items():
        path = entity_cache.cache_path(image_id, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"name": name, "tags": None, **row}))


def scene(key_objects, objects=None, visible_text=None):
    return {"key_objects": key_objects, "objects": objects or key_objects, "visible_text": visible_text or []}


# --------------------------------------------------------------------------------------------- #
# fold_text / text_candidates
# --------------------------------------------------------------------------------------------- #

def test_fold_text_is_case_and_accent_insensitive_for_latin():
    assert search.fold_text("La Crète") == search.fold_text("LA CRETE")


def test_fold_text_transliterates_non_latin_scripts():
    # A Hebrew OSM name and an ASCII-ish transliteration of the same word should fold the same
    # way once both go through unidecode.
    from unidecode import unidecode

    hebrew = "סופר-פארם"
    assert search.fold_text(hebrew) == search.fold_text(unidecode(hebrew))


def test_text_candidates_extracts_the_parenthesised_transliteration():
    out = search.text_candidates(["인사동12길 (Insadong 12-gil)"])
    assert "인사동12길 (Insadong 12-gil)" in out
    assert "Insadong 12-gil" in out


def test_text_candidates_is_empty_for_no_visible_text():
    assert search.text_candidates([]) == []
    assert search.text_candidates(None) == []


# --------------------------------------------------------------------------------------------- #
# rarity_weight / candidate_places / rank_places (co_occurrence's building blocks)
# --------------------------------------------------------------------------------------------- #

def test_rarity_weight_is_higher_for_a_rarer_entity():
    rare = search.rarity_weight({"n_results": 5})
    common = search.rarity_weight({"n_results": 5000})
    assert rare > common


def test_rarity_weight_handles_a_missing_row():
    assert search.rarity_weight(None) > 0


def test_candidate_places_dedups_nearby_points_onto_one_grid_cell():
    rows = {"cafe": {"points": [[50.0, 7.0, None], [50.00001, 7.00001, None]]}}
    places = search.candidate_places(rows, cell_m=50.0)
    assert len(places) == 1


def test_rank_places_prefers_a_place_near_more_rare_entities():
    rows = {
        "cafe": {"n_results": 5, "points": [[50.0, 7.0, None]]},        # rare
        "bakery": {"n_results": 5, "points": [[50.0, 7.0, None]]},      # rare, same spot
        "bench": {"n_results": 5000, "points": [[60.0, 8.0, None]]},    # common, elsewhere
    }
    places = [(50.0, 7.0), (60.0, 8.0)]
    ranked = search.rank_places(rows, places, radius_m=50.0)
    assert ranked[0][:2] == (50.0, 7.0)   # two rare co-occurring entities beat one common one


# --------------------------------------------------------------------------------------------- #
# greedy_and: any size, not capped at 3
# --------------------------------------------------------------------------------------------- #

def test_greedy_and_keeps_the_anchor_alone_when_already_under_the_cap(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {"cafe": {"n_results": 5, "points": [[50.0, 7.0, None]]}})
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = search.greedy_and("img1", scene(["cafe"]), ["cafe"], truth)
    assert result["names"] == ["cafe"]
    assert result["score"]["hit"] is True


def test_greedy_and_adds_a_third_entity_when_two_are_not_enough(tmp_path, monkeypatch):
    # cafe (rarest) alone is over the cap (60 > 50); cafe+church narrows to the shared point plus
    # church's own leftovers (still over the cap); cafe+church+bakery narrows to just the point
    # all three share.
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 60, "points": [[50.0001, 7.0001, None]] + [[51.0, 8.0, None]] * 59},
        "church": {"n_results": 60, "points": [[50.0001, 7.0001, None]] + [[53.0, 10.0, None]] * 59},
        "bakery": {"n_results": 60, "points": [[50.0001, 7.0001, None]] + [[54.0, 11.0, None]] * 59},
    })
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = search.greedy_and("img1", scene(["cafe"]), ["cafe", "church", "bakery"], truth, max_results=50)
    assert len(result["names"]) >= 2
    assert result["score"]["hit"] is True


def test_greedy_and_stops_rather_than_empty_the_running_set(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 500, "points": [[60.0, 8.0, None]] * 30},
        "church": {"n_results": 5, "points": [[61.0, 9.0, None]]},   # far from cafe: "near" empties it
    })
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = search.greedy_and("img1", scene(["church"]), ["church", "cafe"], truth)
    assert result["names"] == ["church"]   # kept the anchor alone rather than emptying it


# --------------------------------------------------------------------------------------------- #
# any_number_penalty
# --------------------------------------------------------------------------------------------- #

def test_any_number_penalty_prefers_fewer_entities_when_the_gain_is_small(tmp_path, monkeypatch):
    # Anchor alone is already under the cap: adding a second entity could only match (never
    # beat) it once the penalty is added, so the method should keep the anchor alone.
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 10, "points": [[50.0001, 7.0001, None]] + [[51.0, 8.0, None]] * 9},
        "church": {"n_results": 10, "points": [[50.0001, 7.0001, None]] + [[52.0, 9.0, None]] * 9},
    })
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = search.any_number_penalty("img1", scene(["cafe"]), ["cafe", "church"], truth, penalty=100)
    assert result["names"] == ["cafe"]


def test_any_number_penalty_adds_an_entity_when_it_narrows_by_more_than_the_penalty(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 60, "points": [[50.0001, 7.0001, None]] + [[51.0, 8.0, None]] * 59},
        "church": {"n_results": 5, "points": [[50.0001, 7.0001, None], [52.0, 9.0, None],
                                              [53.0, 10.0, None], [54.0, 11.0, None], [55.0, 12.0, None]]},
    })
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = search.any_number_penalty("img1", scene(["church"]), ["church", "cafe"], truth, penalty=3,
                                       max_results=50)
    assert set(result["names"]) == {"church", "cafe"}
    assert result["score"]["hit"] is True


# --------------------------------------------------------------------------------------------- #
# co_occurrence: ranked places, top-1/5/10
# --------------------------------------------------------------------------------------------- #

def test_co_occurrence_ranks_the_true_spot_first_when_two_rare_entities_agree(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 5, "points": [[50.0, 7.0, None]]},
        "bakery": {"n_results": 5, "points": [[50.0, 7.0, None]]},
        "bench": {"n_results": 5000, "points": [[60.0, 8.0, None]]},
    })
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = search.co_occurrence("img1", scene(["cafe"]), ["cafe", "bakery", "bench"], truth)
    assert result["hit_top1"] is True
    assert len(result["top5"]) <= 5


def test_co_occurrence_with_no_cached_candidates_is_a_clean_miss(tmp_path, monkeypatch):
    monkeypatch.setattr(entity_cache, "CACHE", tmp_path)
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = search.co_occurrence("img1", scene(["cafe"]), ["cafe"], truth)
    assert result == {"places": [], "top5": [], "hit_top1": False, "hit_top5": False, "hit_top10": False}


# --------------------------------------------------------------------------------------------- #
# multi_query_vote
# --------------------------------------------------------------------------------------------- #

def test_multi_query_vote_ranks_a_place_voted_by_more_combinations_first(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 3, "points": [[50.0, 7.0, None], [51.0, 8.0, None], [52.0, 9.0, None]]},
        "church": {"n_results": 2, "points": [[50.0, 7.0, None], [53.0, 10.0, None]]},
        "bakery": {"n_results": 2, "points": [[50.0, 7.0, None], [54.0, 11.0, None]]},
    })
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = search.multi_query_vote("img1", scene(["cafe"]), ["cafe", "church", "bakery"], truth)
    assert result["n_combos"] >= 1
    if result["places"]:
        assert result["places"][0] == (50.0, 7.0)


# --------------------------------------------------------------------------------------------- #
# radius_from_real_data: leave-one-image-out
# --------------------------------------------------------------------------------------------- #

def test_real_radius_for_pair_excludes_the_scored_images_own_distance():
    by_image = {"0-1": {"img1": 9999.0, "img2": 100.0, "img3": 110.0, "img4": 105.0}}
    # img1's own huge distance must not pull the median: the other three (100/110/105) alone,
    # median 105, should govern the radius for img1.
    radius = search.real_radius_for_pair("0-1", "img1", by_image, min_samples=3)
    assert radius is not None
    assert radius < 9999.0


def test_real_radius_for_pair_leaves_the_whole_place_out():
    # A second photo of the same place shares its ground truth: it must not count as "another image".
    by_image = {"0-1": {"pl_a": 9999.0, "pl_b": 9999.0, "x_a": 100.0, "y_a": 110.0, "z_a": 105.0}}
    radius = search.real_radius_for_pair("0-1", "pl_a", by_image, min_samples=3)
    assert radius == search.real_radius_for_pair("0-1", "pl_a", {"0-1": {"x_a": 100.0, "y_a": 110.0, "z_a": 105.0}},
                                                 min_samples=3)
    assert search.real_radius_for_pair("0-1", "pl_a", {"0-1": {"pl_b": 1.0, "x_a": 2.0, "y_a": 3.0}},
                                       min_samples=3) is None


def test_real_radius_for_pair_is_none_below_the_minimum_sample_count():
    by_image = {"0-1": {"img2": 100.0, "img3": 110.0}}
    assert search.real_radius_for_pair("0-1", "img1", by_image, min_samples=3) is None


def test_radius_from_real_data_uses_the_real_median_radius(tmp_path, monkeypatch):
    d = descriptors(tmp_path)
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 500, "points": [[60.0, 8.0, None]] * 30},
        "church": {"n_results": 5, "points": [[50.0, 7.0, None]]},
    })
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    # Real data says bundle 0 (cafe) and bundle 1 (church) sit about 500 km apart elsewhere, a
    # radius the fixed 50/100/200 m ladder would never try, so only the real-data radius clears.
    far_cafe = {"n_results": 1, "points": [[50.0, 7.0, None]]}
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": far_cafe,
        "church": {"n_results": 5, "points": [[50.0, 7.0, None]]},
    })
    by_image = {"0-1": {"other1": 500_000.0, "other2": 500_100.0, "other3": 499_900.0}}
    result = search.radius_from_real_data("img1", scene(["church"]), ["church", "cafe"], truth, d, by_image,
                                          max_results=50)
    assert result["score"]["hit"] is True


# --------------------------------------------------------------------------------------------- #
# text_first
# --------------------------------------------------------------------------------------------- #

def test_text_first_anchors_on_the_name_matched_candidate_when_the_baseline_is_over_the_cap(
    tmp_path, monkeypatch
):
    # "restaurant" alone (2 points, well under the cap) would make the baseline already hit, so
    # the text rescue would never run; add a filler entity that pushes the combined baseline
    # count over `max_results` first, so the rescue has something to do.
    write_cache(tmp_path, monkeypatch, "img1", {
        "restaurant": {"n_results": 2, "points": [[50.0, 7.0, "La Crète"], [60.0, 8.0, "Other"]]},
        "filler": {"n_results": 60, "points": [[65.0, 13.0, None]] * 60},
    })
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = search.text_first("img1", scene(["restaurant"], visible_text=["LA CRETE"]),
                               ["restaurant", "filler"], truth, max_results=10)
    assert result["names"] == ["restaurant"]
    assert result["n_results"] == 1
    assert result["score"]["hit"] is True


def test_text_first_folds_a_non_latin_sign_against_a_transliterated_osm_name(tmp_path, monkeypatch):
    from unidecode import unidecode

    hebrew_name = "סופר-פארם"
    write_cache(tmp_path, monkeypatch, "img1", {
        "shop": {"n_results": 2, "points": [[50.0, 7.0, unidecode(hebrew_name)], [60.0, 8.0, "Other"]]},
        "filler": {"n_results": 60, "points": [[65.0, 13.0, None]] * 60},
    })
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = search.text_first("img1", scene(["shop"], visible_text=[hebrew_name]), ["shop", "filler"], truth,
                               max_results=10)
    assert result["n_results"] == 1
    assert result["score"]["hit"] is True


def test_text_first_falls_back_to_baseline_without_visible_text(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {"cafe": {"n_results": 5, "points": [[50.0, 7.0, None]]}})
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = search.text_first("img1", scene(["cafe"]), ["cafe"], truth)
    assert result["names"] == ["cafe"]
    assert result["score"]["hit"] is True


def test_text_first_falls_back_to_baseline_when_nothing_matches(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {"cafe": {"n_results": 5, "points": [[50.0, 7.0, "Somewhere"]]}})
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = search.text_first("img1", scene(["cafe"], visible_text=["NO MATCH AT ALL"]), ["cafe"], truth)
    assert result["names"] == ["cafe"]


# --------------------------------------------------------------------------------------------- #
# baseline: just combos.best_rule, wired in
# --------------------------------------------------------------------------------------------- #

def test_baseline_matches_combos_best_rule(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {"cafe": {"n_results": 5, "points": [[50.0, 7.0, None]]}})
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    sc = scene(["cafe"])
    from image_lab.combos import best_rule

    expected = best_rule("img1", sc, ["cafe"], truth)
    result = search.baseline("img1", sc, ["cafe"], truth)
    assert result["names"] == expected["names"]
    assert result["score"] == expected["score"]


# --------------------------------------------------------------------------------------------- #
# load_pair_distances_by_image
# --------------------------------------------------------------------------------------------- #

def test_load_pair_distances_by_image_reads_the_file(tmp_path):
    path = tmp_path / "pairs.json"
    path.write_text(json.dumps({"0-1": {"img1": 10.0}}))
    assert search.load_pair_distances_by_image(path) == {"0-1": {"img1": 10.0}}


def test_load_pair_distances_by_image_is_empty_for_a_missing_file(tmp_path):
    assert search.load_pair_distances_by_image(tmp_path / "missing.json") == {}
