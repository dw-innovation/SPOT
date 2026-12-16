"""The image lab's score (fixed before any model run), the test set's filters and split, and the
OSM check's tag filters, on invented data."""

from pathlib import Path

from image_lab import commons, osm_check, score
from spot_chat.descriptors import Descriptors

LIST = ("index,descriptors,area/point,core/prop,tags\n"
        "a,cafe|coffee shop,point,core,\"amenity=cafe, shop=coffee\"\n"
        "b,church|chapel,area,core,\"amenity=place_of_worship AND religion=christian, building=church\"\n"
        "c,bench,point,core,amenity=bench\n"
        "d,street lamp|street light,point,core,highway=street_lamp\n"
        "e,tree,point,core,natural=tree\n"
        "f,shop,point,core,shop=***any***\n")


def descriptors(tmp_path: Path) -> Descriptors:
    path = tmp_path / "bundles.csv"
    path.write_text(LIST, encoding="utf-8")
    return Descriptors.load(path)


def test_two_names_of_one_bundle_are_the_same_object(tmp_path):
    d = descriptors(tmp_path)
    recall, precision, f1 = score.object_match(["coffee shop", "chapel"], ["cafe", "church", "bench"], d)
    assert (round(recall, 3), precision, round(f1, 3)) == (0.667, 1.0, 0.8)


def test_a_name_twice_counts_once_and_a_wrong_name_lowers_precision(tmp_path):
    d = descriptors(tmp_path)
    recall, precision, _ = score.object_match(["cafe", "coffee shop", "tree"], ["cafe", "bench"], d)
    assert recall == 0.5 and precision == 0.5


def test_no_named_object_has_precision_zero(tmp_path):
    assert score.object_match([], ["cafe"], descriptors(tmp_path)) == (0.0, 0.0, 0.0)


def test_a_query_is_valid_only_with_known_names(tmp_path, monkeypatch):
    d = descriptors(tmp_path)
    monkeypatch.setenv("SPOT_BUNDLES_PATH", str(tmp_path / "bundles.csv"))
    good = {"area": {"type": "bbox"}, "entities": [{"name": "cafe"}, {"name": "church"}],
            "relations": [{"source": 0, "target": 1, "type": "distance", "value": "50 m"}]}
    assert score.query_valid(good, d)
    assert not score.query_valid({**good, "entities": [{"name": "spaceship"}, {"name": "church"}]}, d)
    assert not score.query_valid({"area": {"type": "bbox"}, "entities": []}, d)
    assert not score.query_valid(None, d)


def test_the_headline_is_the_hit_rate_and_an_invalid_query_is_a_miss(tmp_path):
    d = descriptors(tmp_path)
    truth = [{"id": "x1", "split": "dev", "objects": ["cafe"]}, {"id": "x2", "split": "dev", "objects": ["bench"]},
             {"id": "x3", "split": "held_out", "objects": ["tree"]}]
    query = {"area": {"type": "bbox"}, "entities": [{"name": "cafe"}]}
    results = [{"id": "x1", "objects": ["cafe"], "query": query, "hit": True, "cost_usd": 0.0002, "seconds": 2},
               {"id": "x2", "objects": ["bench"], "query": None, "hit": True, "cost_usd": 0.0004, "seconds": 4}]
    summary = score.score_run(truth, results, "dev", d)
    assert summary["n"] == 2 and summary["hit_rate"] == 0.5 and summary["object_f1"] == 1.0
    assert summary["valid_rate"] == 0.5 and summary["cost_per_1000_usd"] == 0.3
    assert score.score_run(truth, results, "held_out", d)["hit_rate"] == 0.0     # no result row: a miss


def test_open_licences_and_people_filters():
    assert commons.is_open_licence("CC BY-SA 4.0") and commons.is_open_licence("CC0")
    assert commons.is_open_licence("Public domain")
    assert not commons.is_open_licence("CC BY-NC-SA 2.0") and not commons.is_open_licence("CC BY-ND 3.0")
    assert not commons.is_open_licence("")
    assert commons.mentions_person("Portrait of a singer") and not commons.mentions_person("Old town hall at dusk")


def test_held_out_places_take_whole_places_and_exactly_the_count():
    counts = {f"p{i}": 2 for i in range(20)} | {"q": 1}
    held = commons.split_places(list(counts), counts, seed=7, held_out=15)
    assert sum(counts[p] for p in held) == 15
    assert held == commons.split_places(list(reversed(list(counts))), counts, seed=7, held_out=15)


def test_overpass_filters_from_bundle_tags():
    tags = "amenity=place_of_worship AND religion=christian, building=church, shop=***any***, lanes>2"
    assert osm_check.overpass_filters(tags) == [
        '["amenity"="place_of_worship"]["religion"="christian"]', '["building"="church"]', '["shop"]']


def test_overpass_filters_drops_a_bracketed_value_list_alternative(tmp_path):
    # A value list ('crossing=["uncontrolled"|"marked"]', seen in the real tag table) is not one
    # plain value: quoting it as-is ('["crossing"="["uncontrolled"|..."]') is invalid Overpass
    # syntax and breaks the whole query it is batched into It must be dropped, same
    # as a key-list or a numeric test, while a plain-value alternative in the same cell survives.
    tags = 'crossing=["uncontrolled"|"marked"], footway=crossing'
    assert osm_check.overpass_filters(tags) == ['["footway"="crossing"]']


def test_the_osm_full_extracts():
    assert osm_check.in_osm_full(50.94, 6.96) == "koeln-regbez-261125"
    assert osm_check.in_osm_full(41.99, 21.43) == "macedonia-261125"
    assert osm_check.in_osm_full(52.37, 4.88) is None


def test_a_hit_needs_a_result_near_the_spot_and_a_short_list():
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    near, far = (50.001, 7.0), (50.01, 7.0)          # about 111 m and 1,113 m north
    assert score.is_hit([far, near], truth) == {"hit": True, "loose_hit": True, "n_results": 2, "nearest_m": 111}
    assert score.is_hit([far], truth)["hit"] is False
    many = score.is_hit([near] + [far] * 60, truth)
    assert many["loose_hit"] and not many["hit"]
    assert score.is_hit([], truth) == {"hit": False, "loose_hit": False, "n_results": 0, "nearest_m": None}


def test_the_box_is_four_km_wide():
    south, west, north, east = score.box_around(50.0, 7.0)
    assert round(score.distance_m(south, 7.0, north, 7.0)) == 4000
    assert round(score.distance_m(50.0, west, 50.0, east)) == 4000
