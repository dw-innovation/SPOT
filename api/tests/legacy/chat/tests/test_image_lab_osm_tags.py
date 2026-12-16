"""`image_lab.osm_tags`'s element -> bundle matching, on invented tag cells (no network)."""

from __future__ import annotations

from image_lab import osm_tags


def test_simple_key_value_matches():
    idx = osm_tags.BundleTagIndex([(0, "amenity=cafe, shop=coffee")])
    assert idx.bundles_for({"amenity": "cafe"}) == {0}
    assert idx.bundles_for({"shop": "coffee"}) == {0}
    assert idx.bundles_for({"amenity": "bar"}) == set()


def test_any_value_matches_any_value_of_the_key():
    idx = osm_tags.BundleTagIndex([(0, "amenity=***any***")])
    assert idx.bundles_for({"amenity": "anything_at_all"}) == {0}
    assert idx.bundles_for({"shop": "cafe"}) == set()


def test_and_condition_needs_every_part():
    idx = osm_tags.BundleTagIndex([(0, "amenity=place_of_worship AND religion=christian")])
    assert idx.bundles_for({"amenity": "place_of_worship", "religion": "christian"}) == {0}
    assert idx.bundles_for({"amenity": "place_of_worship", "religion": "muslim"}) == set()
    assert idx.bundles_for({"amenity": "place_of_worship"}) == set()


def test_bracket_value_list_matches_any_of_its_items():
    idx = osm_tags.BundleTagIndex([(0, 'crossing=["uncontrolled"|"marked"]')])
    assert idx.bundles_for({"crossing": "marked"}) == {0}
    assert idx.bundles_for({"crossing": "traffic_signals"}) == set()


def test_bracket_key_list_matches_any_of_its_keys():
    idx = osm_tags.BundleTagIndex([(0, '["cycleway:left"|"cycleway:right"]=lane')])
    assert idx.bundles_for({"cycleway:right": "lane"}) == {0}
    assert idx.bundles_for({"cycleway:left": "lane"}) == {0}
    assert idx.bundles_for({"cycleway:left": "track"}) == set()


def test_numeric_greater_than():
    idx = osm_tags.BundleTagIndex([(0, "building:levels>10")])
    assert idx.bundles_for({"building:levels": "15"}) == {0}
    assert idx.bundles_for({"building:levels": "3"}) == set()
    assert idx.bundles_for({"building:levels": "not a number"}) == set()


def test_example_placeholder_never_matches():
    idx = osm_tags.BundleTagIndex([(0, "name~***example***")])
    assert idx.bundles_for({"name": "Anything"}) == set()


def test_substring_tilde_match_is_case_insensitive():
    idx = osm_tags.BundleTagIndex([(0, "bus~designated")])
    assert idx.bundles_for({"bus": "DESIGNATED"}) == {0}
    assert idx.bundles_for({"bus": "no"}) == set()


def test_several_alternatives_any_one_can_match():
    idx = osm_tags.BundleTagIndex([(0, "amenity=cafe, shop=coffee")])
    assert idx.bundles_for({"shop": "coffee", "name": "x"}) == {0}


def test_an_element_can_match_more_than_one_bundle():
    idx = osm_tags.BundleTagIndex([(0, "amenity=cafe"), (1, "building=yes")])
    assert idx.bundles_for({"amenity": "cafe", "building": "yes"}) == {0, 1}


def test_unmatched_tags_give_no_bundle():
    idx = osm_tags.BundleTagIndex([(0, "amenity=cafe")])
    assert idx.bundles_for({"highway": "residential"}) == set()


def test_value_parts_splits_a_bracket_list():
    assert osm_tags.value_parts('["a"|"b"|"c"]') == ["a", "b", "c"]
    assert osm_tags.value_parts("plain") == ["plain"]


def test_parse_alternative_splits_and_conditions():
    conds = osm_tags.parse_alternative("a=1 AND b=2")
    assert conds == ((("a",), "=", "1"), (("b",), "=", "2"))
