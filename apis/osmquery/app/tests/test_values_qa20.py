"""`***ANY***` in any case, and "=" on a ";" list of values.

The bundles write the tag-present value `***any***`, eight road bundles `***ANY***`; the query
API compared `***ANY***` as the text "***ANY***", which no tag holds, so "a road" found no
`area:highway`. And "=" compared the whole tag, case-sensitively: a restaurant tagged
"cuisine=italian;pizza" was neither Italian nor a pizzeria, "Italian" not "italian".
"""

import pytest

from lib.utils import filter_value, is_any
from tests.test_db_queries import found, leaf, node, run


@pytest.mark.parametrize("value", ["***any***", "***ANY***", "***Any***", " ***any*** "])
def test_any_in_any_case(value):
    assert is_any(value)
    # not a length, whatever the key
    assert filter_value({"key": "height", "operator": "=", "value": value}) == value


@pytest.mark.parametrize("value", ["any", "***anything***", "", None, 3])
def test_other_values_are_not_any(value):
    assert not is_any(value)


def restaurants(*leaves):
    return [node(0, "restaurant", leaf("amenity", "restaurant"), *leaves)]


@pytest.mark.parametrize("value", ["***ANY***", "***any***", "***Any***"])
def test_db_any_in_capitals_is_tag_present(db_client, value):
    answer = run(db_client, restaurants(leaf("cuisine", value)))
    assert found(answer) == {"restaurant": {"node/901", "node/902", "node/903"}}


@pytest.mark.parametrize("value, ids", [
    ("pizza", {"node/901", "node/903"}),      # 901 is "italian;pizza"
    ("italian", {"node/901", "node/902"}),    # 902 is "Italian"
    ("Italian", {"node/901", "node/902"}),
    ("PIZZA", {"node/901", "node/903"}),
    ("italian;pizza", {"node/901"}),          # the whole list still matches itself
    ("ital", set()),                          # "=" is not "~"
])
def test_db_equal_matches_one_value_of_a_list_in_any_case(db_client, value, ids):
    assert found(run(db_client, restaurants(leaf("cuisine", value)))).get("restaurant", set()) == ids


def test_db_equal_on_the_main_tag_is_unchanged(db_client):
    assert found(run(db_client, [node(0, "cafe", leaf("amenity", "cafe"))])) == {
        "cafe": {"node/101", "node/102", "node/103"}}


@pytest.mark.parametrize("value, tag", [("İstanbul", "İstanbul"), ("ΟΔΟΣ", "ΟΔΟΣ"), ("Café", "café")])
def test_db_equal_folds_the_case_of_both_sides_in_the_database(evaluate_tag_condition, value, tag):
    # Python and PostgreSQL fold "İ" and a final "Σ" differently: lowering the value in Python
    # and the tag in SQL missed a tag equal to the value
    from lib.ctes.construct_where_clause import equal_value_sql

    assert evaluate_tag_condition(equal_value_sql("name", value), tag) is True
