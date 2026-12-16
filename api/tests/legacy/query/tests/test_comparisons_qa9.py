"""The comparisons "<" and ">" with units and negatives, and only length keys read as lengths.

Before, the SQL compared only tags that were a bare positive number, so a height of "30 m" or
a layer of "-1" never matched; a negative value ("ele < -5") was refused; and every key was read
as a length, so a population of "1m" meant 1. Now a length key (height, width, length,
min_height, roof:height, est_height, ele) compares in metres with the tag's own unit, any other
key compares plain numbers, and a unit on another key is a 400 "invalidNumber".
"""

import copy

import pytest

from lib.errors import SpotQueryError
from lib.utils import filter_value, parse_number
from tests.conftest import BOX
from tests.test_db_queries import found, leaf, node, run


@pytest.mark.parametrize("text, number", [
    ("10", 10.0), ("-1", -1.0), ("2,5", 2.5), ("1,000", 1000.0), ("1,000,000", 1000000.0), (4, 4.0),
])
def test_reads_a_plain_number(text, number):
    assert parse_number(text) == number


@pytest.mark.parametrize("text", ["1m", "50 km/h", "ten", "***numeric***", "", None, True])
def test_refuses_what_is_not_a_number(text):
    with pytest.raises(SpotQueryError) as caught:
        parse_number(text)
    assert caught.value.code == "invalidNumber"


def test_only_length_keys_take_a_unit():
    assert filter_value({"key": "population", "operator": ">", "value": "1,000"}) == "1000.0"
    assert filter_value({"key": "building:levels", "operator": ">", "value": "10"}) == "10.0"
    with pytest.raises(SpotQueryError) as caught:
        filter_value({"key": "population", "operator": ">", "value": "1m"})
    assert caught.value.code == "invalidNumber"


@pytest.mark.parametrize("key", ["height", "ele", "roof:height", "min_height", "est_height"])
def test_a_length_may_be_negative_and_carry_a_unit(key):
    assert filter_value({"key": key, "operator": "<", "value": "-5 m"}) == "-5.0"
    assert filter_value({"key": key, "operator": ">", "value": "100 ft"}) == "30.48"


def test_validate_names_the_number_it_cannot_read(client):
    body = {"area": copy.deepcopy(BOX), "edges": [],
            "nodes": [node(0, "town", leaf("place", "town"), leaf("population", "1m", ">"))]}
    answer = client.post("/validate-spot-query", json=body)
    assert answer.status_code == 400
    assert answer.get_json()["message"] == (
        "invalidNumber: '1m' is not a number: only lengths (height, width, ...) take a unit "
        "(the filter population > of 'town')")


def building(*leaves):
    return node(0, "building", leaf("building", "yes"), *leaves)


@pytest.mark.parametrize("operator, value, ids", [
    (">", "11", {"way/401", "way/402", "way/404"}),     # 12, 25 and "40 ft" (12.19 m)
    (">", "11 m", {"way/401", "way/402", "way/404"}),
    ("<", "11", {"way/403", "way/405"}),                # "10 m" and 8'6" (2.59 m)
    ("<", "35 ft", {"way/403", "way/405"}),             # 10.67 m
    (">", "0.02 km", {"way/402"}),
    ("<", "-1", set()),
])
def test_a_height_with_units_in_the_tag(db_client, operator, value, ids):
    assert found(run(db_client, [building(leaf("height", value, operator))])).get("building", set()) == ids


def test_a_negative_number(db_client):
    road = node(0, "road", leaf("highway", "service"), leaf("layer", "0", "<"))
    assert found(run(db_client, [road])) == {"road": {"way/701"}}
    road = node(0, "road", leaf("highway", "service"), leaf("layer", "-1", ">"))
    assert found(run(db_client, [road])) == {"road": {"way/702"}}


def test_a_number_that_is_not_a_length(db_client):
    town = node(0, "town", leaf("place", "town"), leaf("population", "10,000", ">"))
    assert found(run(db_client, [town])) == {"town": {"node/801"}}
    town = node(0, "town", leaf("place", "town"), leaf("population", "1m", ">"))
    answer = run(db_client, [town])
    assert answer.status_code == 400 and answer.get_json()["message"].startswith("invalidNumber: ")
