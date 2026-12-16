"""A road or line number is found by the name test.

Road numbers ("A 555", "L 124") and bus and tram line numbers ("106") are in OSM's `ref` (and `int_ref`, `nat_ref`,
`reg_ref`, `official_ref`), often as a ";" list, while the name test read only the names: "fuel stations near the
A 555" found nothing although the map shows the label. With the index of sql/speed.sql (`spot_ref_tokens`), "~" on
`name` with a value that holds a digit also matches a whole item of the list, spaces, hyphens and case ignored,
never a part of one ("106" is not "1067"). Without the index (or `NAME_MATCH=plain`) the numbers are not read.
"""

import pytest

from lib import speed
from lib.ctes.construct_where_clause import contains_text_sql
from tests.test_db_queries import found, leaf, node, run
from tests.test_names_cap_c5 import DATA, connect, drop_everything


@pytest.fixture(autouse=True)
def indexed(test_database, monkeypatch):
    connection = connect(test_database)
    cursor = connection.cursor()
    drop_everything(cursor)
    cursor.execute(DATA.read_text())
    monkeypatch.setenv("NAME_MATCH", "auto")
    speed.forget()
    yield cursor
    drop_everything(cursor)
    connection.close()
    speed.forget()


def roads(db_client, value):
    imr = [node(0, "road", leaf("highway", "motorway"), leaf("name", value, "~")),
           node(1, "main road", leaf("highway", "secondary"), leaf("name", value, "~"))]
    result = found(run(db_client, imr))
    return set().union(*result.values()) if result else set()


def routes(db_client, value):
    return found(run(db_client, [node(0, "bus route", leaf("route", "bus"), leaf("name", value, "~"))])).get(
        "bus route", set())


def test_db_a_road_number_finds_the_road_in_any_spelling(db_client):
    for value in ("A 555", "A555", "a-555", "a 555"):
        assert roads(db_client, value) == {"way/981"}, value


def test_db_each_item_of_a_list_counts(db_client):
    assert roads(db_client, "L 124") == {"way/982"}
    assert roads(db_client, "L 183") == {"way/982"}
    assert roads(db_client, "Talweg") == {"way/982"}                # the name still works


def test_db_a_line_number_is_a_whole_token_never_a_part(db_client):
    assert routes(db_client, "106") == {"way/983"}             # not 984, whose ref is 1067
    assert routes(db_client, "1067") == {"way/984"}
    assert routes(db_client, "10") == set()
    assert roads(db_client, "55") == set()


def test_db_without_the_index_the_numbers_are_not_read(db_client, indexed, monkeypatch):
    indexed.execute("DROP FUNCTION IF EXISTS spot_ref_tokens(jsonb) CASCADE")
    speed.forget()
    assert speed.ref_index_ready(indexed.connection) is False
    assert roads(db_client, "A 555") == set()
    monkeypatch.setenv("NAME_MATCH", "plain")
    speed.forget()
    assert speed.ref_index_ready(indexed.connection) is False


def test_the_ref_test_is_only_for_a_name_with_a_digit_and_no_wildcard(monkeypatch):
    monkeypatch.setenv("NAME_MATCH", "wide")
    speed.forget()
    as_text = lambda key, value: repr(contains_text_sql(key, value))
    assert "spot_ref_tokens" in as_text("name", "L 124")
    assert "spot_ref_tokens" not in as_text("name", "Talweg")       # no digit: a name only
    assert "spot_ref_tokens" not in as_text("brand", "A 555")       # other keys keep their own test
    assert "spot_ref_tokens" not in as_text("name", "A5*")          # "starts with" stays a name test
