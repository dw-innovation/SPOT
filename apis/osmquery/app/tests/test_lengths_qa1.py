"""On height, width and length "=" (and "~") compare lengths, not text.

The value went through the unit conversion for every operator, so "height = 10" became
"tags->>'height' = '10.0'" and never matched a tag "10"; "~" compared digits ("2" became "20"
and matched 20 and 120). Now a length key compares the tag's value in metres, read with its
unit (m, km, ft, 6'5"), with the value in metres. And `***any***` is checked before the unit
conversion: "buildings with a height" was refused (a 400 now, a 500 before).
"""

import copy

import pytest

from lib.utils import filter_value
from tests.conftest import BOX
from tests.test_db_queries import found, leaf, node, run


def building(*leaves):
    return node(0, "building", leaf("building", "yes"), *leaves)


@pytest.mark.parametrize("key", ["height", "width", "length"])
def test_any_value_is_not_a_length(key):
    assert filter_value({"key": key, "operator": "=", "value": "***any***"}) == "***any***"


def test_validate_accepts_a_building_with_any_height(client):
    body = {"area": copy.deepcopy(BOX), "edges": [],
            "nodes": [building(leaf("height", "***any***"))]}
    assert client.post("/validate-spot-query", json=body).status_code == 200


@pytest.mark.parametrize("value, ids", [
    ("12", {"way/401"}),            # the tag "12"
    ("12 m", {"way/401"}),
    ("10", {"way/403"}),            # the tag "10 m"
    ("1000 cm", {"way/403"}),
    ("40 ft", {"way/404"}),         # the tag "40 ft"
    ("12.192", {"way/404"}),
    ("8'6\"", {"way/405"}),         # feet and inches, in the tag and in the query
    ("2.5908", {"way/405"}),        # the tag 8'6"
    ("11", set()),
])
def test_equal_height(db_client, value, ids):
    assert found(run(db_client, [building(leaf("height", value))])).get("building", set()) == ids


def test_approximately_a_height_is_that_height(db_client):
    # "~ 12" became the regex "120"
    assert found(run(db_client, [building(leaf("height", "12", "~"))])) == {"building": {"way/401"}}
    assert found(run(db_client, [building(leaf("height", "2", "~"))])) == {}


def test_buildings_with_any_height(db_client):
    expected = {"way/401", "way/402", "way/403", "way/404", "way/405"}
    assert found(run(db_client, [building(leaf("height", "***any***"))])) == {"building": expected}


def test_feet_and_inches_in_a_value():
    from lib.utils import parse_length
    assert parse_length("6'5\"") == pytest.approx(1.9558)
