"""A name is found by its other names, by its start or end, and in either German spelling.

"~" on `name` also reads `alt_name`, `official_name`, `short_name`, `old_name`, `int_name`, `loc_name` and
every `name:*`; a "*" at the end of the value is "starts with", at the start "ends with"; ae/ä, oe/ö, ue/ü
and ss/ß are one name. `NAME_MATCH=plain` is the test as before.
"""

from pathlib import Path

import psycopg2
import pytest

from lib import speed
from lib.ctes.construct_where_clause import split_wildcards, spelling_variants
from tests.test_db_queries import found, leaf, node, run


@pytest.mark.parametrize("value, expected", [
    ("Ma*", ("starts", "Ma")),
    ("*bahnhof", ("ends", "bahnhof")),
    ("*Ma*", ("contains", "Ma")),
    ("Ma", ("contains", "Ma")),
    (" Ma * ", ("starts", "Ma")),
    ("*", ("contains", "*")),                # nothing but a mark: looked for as written
    ("**", ("contains", "**")),
    ("Ma*rt", ("contains", "Ma*rt")),         # inside a value a "*" is a mark like any other
])
def test_a_star_at_the_start_or_end_of_a_value_is_a_wildcard(value, expected):
    assert split_wildcards(value) == expected


def test_the_two_german_spellings_are_one_name():
    assert spelling_variants("Muenchen") == ["muenchen", "münchen"]
    assert spelling_variants("München") == ["münchen", "muenchen"]
    assert spelling_variants("Strasse") == ["strasse", "straße"]
    assert spelling_variants("Straße")[:2] == ["straße", "strasse"]
    assert spelling_variants("Rhein") == ["rhein"]
    assert spelling_variants("Кафе") == ["кафе"]          # other scripts stay as they are


DATA = Path(__file__).parent / "data" / "speed.sql"


def connect(config):
    connection = psycopg2.connect(dbname=config["name"], user=config["user"], password=config["password"],
                                  host=config["host"], port=config["port"], connect_timeout=10)
    connection.autocommit = True
    return connection


def drop_everything(cursor):
    cursor.execute("DROP FUNCTION IF EXISTS spot_name_text(jsonb) CASCADE")
    cursor.execute("DROP FUNCTION IF EXISTS spot_tag_tokens(jsonb) CASCADE")
    cursor.execute("DROP FUNCTION IF EXISTS spot_ref_tokens(jsonb) CASCADE")
    cursor.execute("DROP INDEX IF EXISTS planet_trgm_name, planet_trgm_brand, planet_trgm_short_name, "
                   "planet_trgm_name_en, planet_trgm_int_name, planet_trgm_official_name, planet_trgm_addr_street")


@pytest.fixture(autouse=True)
def indexed(test_database, monkeypatch):
    """The invented database with sql/speed.sql applied (the index of the other names), `NAME_MATCH=auto`."""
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


def museums(value, key="name"):
    return [node(0, "museum", leaf("tourism", "museum"), leaf(key, value, "~"))]


def ids(db_client, value, key="name"):
    return found(run(db_client, museums(value, key))).get("museum", set())


def test_db_the_german_and_english_name_find_a_name_in_cyrillic(db_client):
    assert ids(db_client, "Ohrid Museum") == {"node/951"}          # name:de and name:en
    assert ids(db_client, "Музеј") == {"node/951"}                 # the script itself still works


def test_db_alt_name_is_a_name(db_client):
    assert ids(db_client, "Kennedy Bridge") == {"node/953"}


def test_db_a_german_spelling_finds_the_other(db_client):
    assert ids(db_client, "Kennedybruecke") == {"node/952"}
    assert ids(db_client, "Kennedybrücke") == {"node/952"}
    assert ids(db_client, "Muenchener Strasse") == {"node/954"}
    assert ids(db_client, "Münchener Straße") == {"node/954"}


def test_db_starts_with_and_ends_with(db_client):
    assert ids(db_client, "Museum*") == {"node/953"}                # not "Altes Museum" (ends with)
    assert ids(db_client, "*Museum") == {"node/951", "node/952", "node/953", "node/954", "node/955"}  # 953: alt_name
    assert ids(db_client, "Alt*") == {"node/955"}                   # name only: 956's brand is not a name
    assert ids(db_client, "*museum*") == {"node/951", "node/952", "node/953", "node/954", "node/955"}


def test_db_a_wildcard_on_a_name_key_with_a_hyphen_or_space_ignores_them(db_client):
    assert ids(db_client, "Altes  Mus*") == {"node/955"}


def test_db_the_other_name_keys_are_for_name_only(db_client):
    # a test on "brand" reads the brand and nothing else
    assert ids(db_client, "Altes Haus", "brand") == {"node/956"}
    assert ids(db_client, "Kennedy Bridge", "brand") == set()


def test_db_plain_is_the_test_as_before(db_client, monkeypatch):
    monkeypatch.setenv("NAME_MATCH", "plain")
    assert ids(db_client, "Kennedy Bridge") == set()                # alt_name is not read
    assert ids(db_client, "Kennedybruecke") == set()                # no spelling variants
    # a "*" is a mark like any other: "Museum*" is "contains museum" (not 951, whose name is Cyrillic)
    assert ids(db_client, "Museum*") == {"node/952", "node/953", "node/954", "node/955"}


def test_db_auto_reads_the_other_names_only_with_the_current_index(db_client, indexed):
    assert speed.name_index_ready(indexed.connection) is True
    assert ids(db_client, "Ohrid Museum") == {"node/951"}
    # a function whose body changed after the index was built: the stamp no longer fits, so the index
    # is not used (the name test reads the key alone again) until speed.sql has rebuilt it
    indexed.execute("CREATE OR REPLACE FUNCTION spot_name_text(tags jsonb) RETURNS text LANGUAGE sql "
                    "IMMUTABLE AS $$ SELECT '|' || lower(coalesce(tags->>'name', '')) || '|' $$")
    speed.forget()
    assert speed.name_index_ready(indexed.connection) is False
    assert ids(db_client, "Ohrid Museum") == set()
    assert ids(db_client, "Kennedybruecke") == {"node/952"}        # the spellings and "*" need no index
    indexed.execute(DATA.read_text())                              # speed.sql rebuilds it
    speed.forget()
    assert speed.name_index_ready(indexed.connection) is True


def test_db_without_the_index_auto_reads_the_key_alone(db_client, indexed):
    drop_everything(indexed)
    speed.forget()
    assert speed.name_index_ready(indexed.connection) is False
    assert ids(db_client, "Kennedy Bridge") == set()
    assert ids(db_client, "Museum*") == {"node/953"}
    assert ids(db_client, "*Museum") == {"node/952", "node/954", "node/955"}
