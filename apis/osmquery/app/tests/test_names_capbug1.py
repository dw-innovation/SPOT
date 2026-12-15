"""The "~" on names keeps letters and digits of every script.

The value and the tag were reduced to A-Z and 0-9 before the test, so "Café" became "Caf"
(and found "Cafe Rhein" and "Testcafe"), and a Cyrillic name became an empty pattern that
matched every named object. Now only what is not a letter or digit is ignored, in any script,
and the test is a plain "contains", in any case.
"""

import pytest

from lib.ctes.construct_where_clause import sanitize_for_regex
from tests.test_db_queries import found, leaf, node, run


@pytest.mark.parametrize("value, cleaned", [
    ("Café", "Café"),
    ("Кафе Москва", "КафеМосква"),
    ("St. Peter-Kirche", "StPeterKirche"),
    ("Ἀθῆναι", "Ἀθῆναι"),
    ("東京 タワー", "東京タワー"),
    ("&", ""),
    (7, 7),
])
def test_letters_and_digits_of_every_script_stay(value, cleaned):
    assert sanitize_for_regex(value) == cleaned


def named(value):
    return [node(0, "restaurant", leaf("amenity", "restaurant"), leaf("name", value, "~"))]


@pytest.mark.parametrize("value, ids", [
    ("Café", {"node/901"}),                  # not "Cafe Rhein"
    ("café kölsch", {"node/901"}),           # any case
    ("Cafe", {"node/903"}),                  # not "Café"
    ("Кафе", {"node/902"}),                  # not every named restaurant
    ("москва", {"node/902"}),
    ("Kölsch", {"node/901"}),
    ("Cafe-Rhein", {"node/903"}),            # punctuation and spaces do not count
    ("Café Kölsch!", {"node/901"}),
    ("Αθήνα", set()),                        # a name no restaurant has
])
def test_db_names_in_any_script(db_client, value, ids):
    assert found(run(db_client, named(value))).get("restaurant", set()) == ids


def test_db_a_value_without_letters_is_looked_for_as_written(db_client):
    # it used to become "", which every name contains
    assert found(run(db_client, named("&"))) == {}


def test_db_a_value_is_not_a_regular_expression(db_client):
    assert found(run(db_client, named(".*"))) == {}
    assert run(db_client, named("Café (")).status_code == 200


@pytest.mark.parametrize("value, tag, expected", [
    ("½", "Hof ½", True),
    ("½", "Hof", False),      # PostgreSQL's [:alnum:] drops "½", which Python keeps: the value
    ("²", "Hof", False),      # became an empty pattern that every tag of the key contains
    ("Café", "Le Café", True),
])
def test_db_contains_never_becomes_an_empty_pattern(evaluate_tag_condition, value, tag, expected):
    from lib.ctes.construct_where_clause import contains_text_sql

    assert evaluate_tag_condition(contains_text_sql("name", value), tag) is expected
