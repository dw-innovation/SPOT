"""The rest of adopt_generation's bugs, with an invented tag search.

Operators and numbers, objects of the same name, AND bundles, brands and
the display list, and a property the tag search finds nothing for. No service is called.
"""

import asyncio
import copy

import pytest

from app import adopt_generation as adopt

CAFE = [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"}]}]
INDEX = {
    "cafe": CAFE,
    "bakery": [{"or": [{"key": "shop", "operator": "=", "value": "bakery"}]}],
    "building": [{"or": [{"key": "building", "operator": "=", "value": "***any***"}]}],
    "height": [{"or": [{"key": "height", "operator": "=", "value": "***numeric***"}]}],
    "floors": [{"or": [{"key": "building:levels", "operator": "=", "value": "***numeric***"}]}],
    "house number": [{"or": [{"key": "addr:housenumber", "operator": "~", "value": "***example***"}]}],
    "cuisine": [{"or": [{"key": "cuisine", "operator": "=", "value": "***example***"}]}],
}


@pytest.fixture(autouse=True)
def invented_services(monkeypatch):
    async def search(word):
        return [{"imr": copy.deepcopy(INDEX[word])}] if word in INDEX else []

    async def colour(word):
        return None

    monkeypatch.setattr(adopt, "search_osm_tag", search)
    monkeypatch.setattr(adopt, "fetch_color_bundles", colour)


def run(parsed):
    return asyncio.run(adopt.adopt_generation(copy.deepcopy(parsed)))


def prop_leaf(name, operator, value, entity="building"):
    node = {"id": 0, "name": entity, "type": "nwr",
            "properties": [{"name": name, "operator": operator, "value": value}]}
    built = asyncio.run(adopt.build_filters(node))
    return built[0]["and"][1]


# operators the IMR does not know, numbers compared with "~", units on counts.

@pytest.mark.parametrize("operator, value, expected", [
    ("~", "3", ("=", "3")),            # height ~ 3 matched 30 and 130
    ("~", "3 m", ("=", "3 m")),        # the query API converts length units
    ("==", "12", ("=", "12")),
    (">=", "10", (">", "10")),         # a height is a measure: no whole steps
    ("≥", "10 m", (">", "10 m")),
    ("<=", "5", ("<", "5")),           # "at most 5 m" stays < 5 (it became < 6)
    (">=", "2.5 m", (">", "2.5 m")),
    (">", "20 m", (">", "20 m")),
])
def test_height_comparisons(operator, value, expected):
    leaf = prop_leaf("height", operator, value)
    assert (leaf["operator"], leaf["value"]) == expected


@pytest.mark.parametrize("operator, value, expected", [
    ("=", "10 floors", ("=", "10")), (">", "3 storeys", (">", "3")), (">=", "10 floors", (">", "9")),
    (">=", "10", (">", "9")), ("<=", "4", ("<", "5")),  # counts move by one: the IMR has no >= or <=
    (None, "4 levels", ("=", "4")),
])
def test_counts_lose_their_unit_word(operator, value, expected):
    leaf = prop_leaf("floors", operator, value)
    assert (leaf["operator"], leaf["value"]) == expected


def test_a_house_number_keeps_its_partial_match():
    leaf = prop_leaf("house number", "~", "21")
    assert (leaf["operator"], leaf["value"]) == ("~", "21")


def test_an_unknown_operator_is_left_for_the_final_check():
    leaf = prop_leaf("cuisine", "!=", "italian", entity="cafe")
    assert leaf["operator"] == "!="


# two objects of the same name; the query API rejects the query (duplicateNodeNames).

def test_objects_of_the_same_name_get_a_number():
    answer = {"area": {"type": "bbox"}, "entities": [
        {"id": 0, "name": "bakery", "type": "nwr"}, {"id": 1, "name": "cafe", "type": "nwr"},
        {"id": 2, "name": "bakery", "type": "nwr"}, {"id": 3, "name": "bakery", "type": "nwr"}],
        "relations": [{"source": 0, "target": 2, "type": "distance", "value": "100 m"}]}
    imr = run(answer)["imr"]
    assert [n["name"] for n in imr["nodes"]] == ["bakery", "cafe", "bakery 2", "bakery 3"]
    assert imr["nodes"][0]["display_name"] == imr["nodes"][2]["display_name"]
    assert imr["edges"] == [{"source": 0, "target": 2, "type": "distance", "value": "100 m"}]


def test_a_number_already_taken_is_skipped_and_case_does_not_count():
    nodes = [{"name": "bakery 2"}, {"name": "bakery"}, {"name": "Bakery"}]
    assert [n["name"] for n in adopt.unique_names(nodes)] == ["bakery 2", "bakery", "Bakery 3"]


def test_same_names_pass_the_query_apis_check():
    import importlib
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
    check = importlib.import_module("imr_check")
    answer = {"area": {"type": "area", "value": "invented town"}, "entities": [
        {"id": 0, "name": "cafe", "type": "nwr"}, {"id": 1, "name": "cafe", "type": "nwr"}]}
    imr = run(answer)["imr"]
    assert check.imr_problem(imr) is None
    assert len({n["name"].lower() for n in imr["nodes"]}) == 2


# an AND bundle was rewrapped as OR, so one of its tags was enough.

ACCESSIBLE_TOILET = [{"and": [{"key": "toilets:wheelchair", "operator": "=", "value": "yes"},
                              {"key": "toilets", "operator": "=", "value": "yes"}]}]
HEIGHT_AND = [{"and": [{"key": "building", "operator": "=", "value": "***any***"},
                       {"key": "height", "operator": "=", "value": "***numeric***"}]}]


@pytest.fixture
def and_bundles(monkeypatch):
    INDEX["accessible toilet"] = ACCESSIBLE_TOILET
    INDEX["building height"] = HEIGHT_AND
    yield
    del INDEX["accessible toilet"], INDEX["building height"]


def test_an_and_bundle_without_a_value_stays_and(and_bundles):
    node = {"id": 0, "name": "cafe", "type": "nwr", "properties": [{"name": "accessible toilet"}]}
    built = asyncio.run(adopt.build_filters(node))
    assert built[0]["and"][1] == {"and": ACCESSIBLE_TOILET[0]["and"]}


def test_an_and_bundle_with_a_value_stays_and(and_bundles):
    node = {"id": 0, "name": "building", "type": "nwr",
            "properties": [{"name": "building height", "operator": ">", "value": "20 m"}]}
    built = asyncio.run(adopt.build_filters(node))
    assert built[0]["and"][1] == {"and": [HEIGHT_AND[0]["and"][0],
                                          {"key": "height", "operator": ">", "value": "20 m"}]}


# a brand in an AND block, the display name of a brand, dropped objects in the display list.

BRAND = [{"or": [{"key": "name", "operator": "~", "value": "***example***"},
                 {"key": "brand", "operator": "~", "value": "***example***"}]}]
BRAND_AND = [{"and": [{"key": "amenity", "operator": "=", "value": "fast_food"},
                      {"or": [{"key": "brand", "operator": "~", "value": "***example***"},
                              {"key": "name", "operator": "~", "value": "***example***"}]}]}]


@pytest.fixture
def brands():
    INDEX["brand:H&M"] = BRAND
    INDEX["brand:Burger Palace"] = BRAND_AND
    yield
    del INDEX["brand:H&M"], INDEX["brand:Burger Palace"]


def test_a_brand_in_an_and_block_fills_its_placeholders(brands):
    imr = run({"area": {"type": "bbox"}, "entities": [{"id": 0, "name": "brand:Burger Palace", "type": "nwr"}]})["imr"]
    block = imr["nodes"][0]["filters"][0]["and"]
    assert block[0] == {"key": "amenity", "operator": "=", "value": "fast_food"}
    assert {leaf["value"] for leaf in block[1]["or"]} == {"Burger Palace"}


def test_a_brand_is_shown_as_written(brands):
    result = run({"area": {"type": "bbox"}, "entities": [{"id": 0, "name": "brand:H&M", "type": "nwr"}]})
    assert result["imr"]["nodes"][0]["display_name"] == "H&M"
    assert result["display"][0]["display_name"] == "H&M"
    assert {leaf["value"] for leaf in result["imr"]["nodes"][0]["filters"][0]["or"]} == {"H&M"}


def test_the_display_list_has_only_searched_objects():
    result = run({"area": {"type": "bbox"}, "entities": [
        {"id": 0, "name": "cafe", "type": "nwr"}, {"id": 1, "name": "zorblax", "type": "nwr"}]})
    assert [d["name"] for d in result["display"]] == ["cafe"]
    assert [w["name"] for w in result["warnings"]] == ["zorblax"]


# a property the tag search finds nothing for raised an IndexError and the
# request was retried 10 times. It is left out, and the answer says so.

def test_a_property_without_tags_is_left_out_with_a_warning():
    result = run({"area": {"type": "bbox"}, "entities": [{"id": 0, "name": "cafe", "type": "nwr", "properties": [
        {"name": "zorblax rating", "operator": ">", "value": "3"}, {"name": "cuisine", "operator": "=", "value": "thai"}]}]})
    node = result["imr"]["nodes"][0]
    assert node["filters"] == [{"and": [CAFE[0], {"key": "cuisine", "operator": "=", "value": "thai"}]}]
    assert result["warnings"] == [{"type": "propertyDropped", "object": "cafe", "name": "zorblax rating",
                                   "message": 'No OpenStreetMap tags were found for "zorblax rating", '
                                              'so the search for "cafes" does not use it.'}]


# an answer with no entities (a request map data cannot answer) says so.

def test_nothing_to_search_is_said():
    result = run({"area": {"type": "area", "value": "invented town"}, "entities": []})
    assert result["imr"]["nodes"] == []
    assert [w["type"] for w in result["warnings"]] == ["nothingToSearch"]


@pytest.mark.parametrize("answer", [{"area": {"type": "bbox"}, "entities": None}, {"area": {"type": "bbox"}}])
def test_entities_left_empty_or_out_are_nothing_to_search(answer):
    result = run(answer)  # was a TypeError / KeyError, a 502 after 10 tries
    assert result["imr"]["nodes"] == []
    assert [w["type"] for w in result["warnings"]] == ["nothingToSearch"]


def test_properties_left_empty_are_no_properties():
    result = run({"area": {"type": "bbox"}, "entities": [{"id": 0, "name": "cafe", "type": "nwr", "properties": None}]})
    assert result["imr"]["nodes"][0]["filters"] == CAFE  # was a TypeError
    assert result["display"][0]["display_props"] == []


def test_objects_left_out_are_not_called_nothing_to_search():
    result = run({"area": {"type": "bbox"}, "entities": [{"id": 0, "name": "zorblax", "type": "nwr"}]})
    assert [w["type"] for w in result["warnings"]] == ["objectDropped"]
