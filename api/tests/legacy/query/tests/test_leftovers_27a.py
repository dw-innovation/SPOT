"""Leftovers of earlier reviews (the query API's part). Invented data; the DB-backed
tests are skipped without QUERY_API_TEST_DB (README, Tests).

 3. a stale token index is not used by TAG_TOKENS=auto (it would drop rows silently);
 4. a read replica or a role without TEMP gets the single query, never a 500;
 8. old-against-new tests for "~" as LIKE, the per-branch LIMIT and the hex outline, and the
    settings test on the indexes (enable_seqscan off) instead of a scan of the small fixture.
"""

import copy
import re
import uuid
from pathlib import Path

import psycopg2
import pytest
from psycopg2 import sql

from lib import database, speed
from tests.test_db_queries import BBOX, CAFE, PHARMACY, found, leaf, node, run
from tests.pg_fixture import WEST

DATA = Path(__file__).parent / "data" / "speed.sql"
DISTANCE = [{"source": 0, "target": 1, "type": "distance", "value": "200 m"}]
PIZZA = node(0, "pizza", leaf("amenity", "restaurant"), leaf("cuisine", "pizza"))


def connect(config, **extra):
    connection = psycopg2.connect(dbname=config["name"], user=extra.get("user", config["user"]),
                                  password=extra.get("password", config["password"]), host=config["host"],
                                  port=config["port"], connect_timeout=10)
    connection.autocommit = True
    return connection


# --- 3. a stale token index ---------------------------------------------------------------------

OLD_FUNCTION = """CREATE OR REPLACE FUNCTION spot_tag_tokens(tags jsonb) RETURNS text[] LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT COALESCE(array_agg(DISTINCT t.key || chr(1) || lower(t.value)), ARRAY[]::text[]) FROM jsonb_each_text(tags) t $$"""


def function_of_the_file():
    return re.search(r"CREATE OR REPLACE FUNCTION spot_tag_tokens.*?\$\$;", DATA.read_text(), re.S).group(0)


@pytest.fixture
def stale(test_database):
    """The index of an older release (a function that does not split ";" lists, no stamp), under the
    current function's source: what a deployment that replaced the function and did not rebuild had."""
    connection = connect(test_database)
    cursor = connection.cursor()
    cursor.execute("DROP INDEX IF EXISTS planet_tag_tokens_gin")     # a loaded database has made it already
    cursor.execute(OLD_FUNCTION)
    cursor.execute("CREATE INDEX planet_tag_tokens_gin ON planet USING gin (spot_tag_tokens(tags))")
    cursor.execute(function_of_the_file())          # the new body, the index not rebuilt
    speed.forget()
    yield connection
    cursor.execute("DROP FUNCTION spot_tag_tokens(jsonb) CASCADE")
    cursor.execute("DROP INDEX IF EXISTS planet_trgm_name, planet_trgm_brand, planet_trgm_short_name, planet_trgm_name_en, "
                   "planet_trgm_int_name, planet_trgm_official_name, planet_trgm_addr_street")
    connection.close()
    speed.forget()


def test_db_auto_does_not_use_a_stale_index_and_loses_no_row(db_client, stale, monkeypatch):
    monkeypatch.setenv("TAG_TOKENS", "off")
    plain = found(run(db_client, [PIZZA]))["pizza"]
    assert plain == {"node/901", "node/903"}                     # "italian;pizza" is a pizza restaurant
    monkeypatch.setenv("TAG_TOKENS", "on")
    speed.forget()
    assert found(run(db_client, [PIZZA]))["pizza"] == {"node/903"}   # what 'on' does with the stale index: a row lost
    monkeypatch.setenv("TAG_TOKENS", "auto")
    speed.forget()
    assert found(run(db_client, [PIZZA]))["pizza"] == plain       # auto refuses the stale index
    import app as app_module

    with app_module.app.app_context():
        assert speed.tag_tokens_ready() is False


def test_db_the_stamp_makes_the_index_current_again(db_client, stale, monkeypatch):
    monkeypatch.setenv("TAG_TOKENS", "auto")
    stale.cursor().execute(DATA.read_text())                    # the migration: rebuilds and stamps
    speed.forget()
    import app as app_module

    with app_module.app.app_context():
        assert speed.tag_tokens_ready() is True
    assert found(run(db_client, [PIZZA]))["pizza"] == {"node/901", "node/903"}
    with stale.cursor() as cursor:
        cursor.execute("SELECT obj_description('planet_tag_tokens_gin'::regclass, 'pg_class') = "
                       "'spot_tag_tokens ' || md5((SELECT prosrc FROM pg_proc WHERE proname = 'spot_tag_tokens'))")
        assert cursor.fetchone()[0] is True


# --- 4. temporary tables on a read replica or a role without TEMP --------------------------------

class FakeConnection:
    def __init__(self, answer):
        self.answer, self.rolled_back = answer, 0

    def cursor(self):
        outer = self

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, query):
                assert "pg_is_in_recovery" in query and "TEMP" in query

            def fetchone(self):
                return (outer.answer,)

        return Cursor()

    def rollback(self):
        self.rolled_back += 1


def test_a_read_replica_or_a_missing_temp_privilege_turns_the_temporary_tables_off(monkeypatch):
    speed.forget()
    monkeypatch.setenv("TEMP_TABLES", "on")
    assert speed.temp_tables_enabled(FakeConnection(False)) is False
    speed.forget()
    assert speed.temp_tables_enabled(FakeConnection(True)) is True
    speed.forget()
    monkeypatch.setenv("TEMP_TABLES", "off")
    assert speed.temp_tables_enabled(FakeConnection(True)) is False        # the setting still wins
    speed.forget()


def test_the_check_is_remembered_and_a_failed_check_changes_nothing(monkeypatch):
    speed.forget()
    monkeypatch.setenv("TEMP_TABLES", "on")
    assert speed.temp_tables_enabled(FakeConnection(False)) is False
    assert speed.temp_tables_enabled(FakeConnection(True)) is False         # remembered for SPEED_CHECK_SECONDS
    speed.forget()

    class Broken:
        def cursor(self):
            raise RuntimeError("no database")

        def rollback(self):
            pass

    assert speed.temp_tables_enabled(Broken()) is True                      # cannot tell: the route's fallback decides
    speed.forget()


@pytest.fixture
def no_temp_role(test_database, monkeypatch):
    """A role that may read `planet` but may not make temporary tables, on the throw-away database."""
    from tests import pg_fixture

    if pg_fixture.loaded_db():
        pytest.skip("this test changes the database's privileges: not on a loaded database")
    name = f"noTemp_{uuid.uuid4().hex[:6]}"
    admin = connect(test_database)
    cursor = admin.cursor()
    cursor.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'x'").format(sql.Identifier(name)))
    cursor.execute(sql.SQL("REVOKE TEMP ON DATABASE {} FROM PUBLIC").format(sql.Identifier(test_database["name"])))
    cursor.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(test_database["name"]), sql.Identifier(name)))
    cursor.execute(sql.SQL("GRANT SELECT ON planet TO {}").format(sql.Identifier(name)))
    if database.db_pool is not None:
        database.db_pool.closeall()
        database.db_pool = None
    database.initialize_connection_pool({**test_database, "user": name, "password": "x"})
    speed.forget()
    yield name
    database.db_pool.closeall()
    database.db_pool = None
    database.initialize_connection_pool(test_database)
    cursor.execute(sql.SQL("GRANT TEMP ON DATABASE {} TO PUBLIC").format(sql.Identifier(test_database["name"])))
    cursor.execute(sql.SQL("REVOKE ALL ON planet FROM {}").format(sql.Identifier(name)))
    cursor.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM {}").format(sql.Identifier(test_database["name"]), sql.Identifier(name)))
    cursor.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(name)))
    admin.close()
    speed.forget()


def test_db_a_role_without_temp_gets_the_answer_not_a_500(db_client, no_temp_role, monkeypatch):
    monkeypatch.setenv("TEMP_TABLES", "on")
    import app as app_module

    expected = {"cafe": {"node/101"}, "pharmacy": {"node/201"}}
    # (a) the check sees it: no temporary table is tried
    with app_module.app.app_context():
        assert speed.temp_tables_enabled() is False
    speed.forget()
    assert found(run(db_client, [CAFE, PHARMACY], DISTANCE)) == expected
    # (b) the check cannot see it (it says yes): the refused CREATE TEMP TABLE is run again as one query
    speed.forget()
    monkeypatch.setattr(app_module, "temp_tables_enabled", lambda connection=None: True)
    assert found(run(db_client, [CAFE, PHARMACY], DISTANCE)) == expected


def test_db_the_fallback_runs_the_same_search_once(db_client, no_temp_role, monkeypatch):
    import app as app_module

    monkeypatch.setenv("TEMP_TABLES", "on")
    monkeypatch.setattr(app_module, "temp_tables_enabled", lambda connection=None: True)
    plans = []
    original = app_module.constructor.construct_plan
    monkeypatch.setattr(app_module.constructor, "construct_plan",
                        lambda q, temp_tables=False: plans.append(temp_tables) or original(q, temp_tables=temp_tables))
    body = run(db_client, [CAFE, PHARMACY], DISTANCE)
    assert body.status_code == 200 and plans == [True, False]       # tried once, then the single query


@pytest.fixture
def no_select_role(test_database, monkeypatch):
    """A role that may make temporary tables but may not read `planet`."""
    from tests import pg_fixture

    if pg_fixture.loaded_db():
        pytest.skip("this test changes the database's privileges: not on a loaded database")
    name = f"noSelect_{uuid.uuid4().hex[:6]}"
    admin = connect(test_database)
    cursor = admin.cursor()
    cursor.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'x'").format(sql.Identifier(name)))
    cursor.execute(sql.SQL("GRANT CONNECT, TEMP ON DATABASE {} TO {}").format(sql.Identifier(test_database["name"]), sql.Identifier(name)))
    if database.db_pool is not None:
        database.db_pool.closeall()
        database.db_pool = None
    database.initialize_connection_pool({**test_database, "user": name, "password": "x"})
    speed.forget()
    yield name
    database.db_pool.closeall()
    database.db_pool = None
    database.initialize_connection_pool(test_database)
    cursor.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM {}").format(sql.Identifier(test_database["name"]), sql.Identifier(name)))
    cursor.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(name)))
    admin.close()
    speed.forget()


def test_db_a_search_refused_for_another_privilege_is_no_reason_to_drop_the_temporary_tables(db_client, no_select_role, monkeypatch):
    import app as app_module

    monkeypatch.setenv("TEMP_TABLES", "on")
    monkeypatch.setattr(app_module, "temp_tables_enabled", lambda connection=None: True)
    plans, remembered = [], []
    original = app_module.constructor.construct_plan
    monkeypatch.setattr(app_module.constructor, "construct_plan",
                        lambda q, temp_tables=False: plans.append(temp_tables) or original(q, temp_tables=temp_tables))
    monkeypatch.setattr(app_module, "remember_temp", lambda value: remembered.append(value))
    body = run(db_client, [CAFE, PHARMACY], DISTANCE)
    assert body.status_code >= 500 and plans == [True] and remembered == []   # the database's error, once


# --- 8. old against new --------------------------------------------------------------------------

IGNORED = None


def old_contains(evaluate, tag, needle):
    """The test as it was before ("~" with strpos and COALESCE), on one tag."""
    from lib.ctes.construct_where_clause import IGNORED_IN_NAMES_SQL, sanitize_for_regex

    text = str(needle)
    as_written = sql.SQL("COALESCE(strpos(lower(tags->>'name'), lower({value})) > 0, FALSE)").format(value=sql.Literal(text))
    if not sanitize_for_regex(text):
        return evaluate(as_written, tag)
    cleaned = sql.SQL("lower(regexp_replace({value}, {ignored}, '', 'g'))").format(
        value=sql.Literal(text), ignored=sql.Literal(IGNORED_IN_NAMES_SQL))
    old = sql.SQL("(CASE WHEN {cleaned} = '' THEN {as_written} ELSE COALESCE(strpos(lower(regexp_replace("
                  "tags->>'name', {ignored}, '', 'g')), {cleaned}) > 0, FALSE) END)").format(
        cleaned=cleaned, as_written=as_written, ignored=sql.Literal(IGNORED_IN_NAMES_SQL))
    return evaluate(old, tag)


TAGS = ["Café Rhein", "Cafe Rhein", "CAFÉ", "Кафе Москва", "100% Pizza", "a_b", "AxB", "a\\b", "½ Pfund",
        "O'Neil's Pub", "St. Mary's", "x%y", "ab", "Ünal Döner-Haus", "", None, "---", "2 Brothers"]
NEEDLES = ["Café", "cafe", "RHEIN", "кафе", "100%", "%", "_", "a_b", "a%b", "a\\b", "\\", "&", "½", "o'neil", "st mary",
           "ünal döner", "brothers 2", "2", "x_y", "ab", "é", "pizza!"]


def test_db_like_answers_as_strpos_did_on_every_pair(evaluate_tag_condition):
    from lib.ctes.construct_where_clause import contains_text_sql

    differences = []
    for tag in TAGS:
        for needle in NEEDLES:
            new = evaluate_tag_condition(contains_text_sql("name", needle), tag)
            old = old_contains(evaluate_tag_condition, tag, needle)
            if bool(new) != bool(old):      # NULL (a missing tag) is "no" in a WHERE, as FALSE was
                differences.append((tag, needle, old, new))
    assert differences == []


LIMITED = {
    "cafes": ([CAFE], None),                                              # 3 rows
    "cafes and pharmacies": ([CAFE, PHARMACY], [{"source": 0, "target": 1, "type": "distance", "value": "1 km"}]),
    "benches": ([node(0, "bench", leaf("amenity", "bench"))], None),      # 4 rows
}


@pytest.mark.parametrize("limit", [1, 2, 3, 100])
@pytest.mark.parametrize("name", list(LIMITED))
def test_db_each_set_is_cut_at_limit_plus_one_as_row_number_cut_it(db_client, monkeypatch, name, limit):
    """The old form kept `min(rows, limit + 1)` of every set (ROW_NUMBER() <= limit + 1); so does the
    LIMIT in each branch, and the rows kept are rows of the full set."""
    nodes, edges = LIMITED[name]
    monkeypatch.setenv("MAX_NODES_PER_SET", "1000")
    full = {}
    for answer in run(db_client, nodes, edges).get_json()["results"]["features"]:
        full.setdefault(answer["properties"]["set_name"], set()).update(answer["properties"]["osm_ids"])
    monkeypatch.setenv("MAX_NODES_PER_SET", str(limit))
    for temp in ("off", "on"):
        monkeypatch.setenv("TEMP_TABLES", temp)
        body = run(db_client, nodes, edges).get_json()
        for set_name, ids in full.items():
            kept = body["sets"]["stats"].get(set_name, 0)
            assert kept == min(len(ids), limit), (set_name, kept, len(ids), limit, temp)
            flagged = any(set_name in w["sets"] for w in body.get("warnings", []))
            assert flagged == (len(ids) > limit), (set_name, temp)


def test_db_the_hex_outline_is_the_geojson_outline(db_client, test_database, monkeypatch):
    """The simplified outline the size check makes once (sent as a hex constant) is, byte for byte,
    what each node used to build from the GeoJSON (ST_SimplifyPreserveTopology of the outline)."""
    import json

    import app as app_module

    monkeypatch.setattr(app_module, "environment", "development")
    outlines = {
        "west": WEST,
        "tiny": {"type": "Polygon", "coordinates": [[[7.0, 50.0], [7.00001, 50.0], [7.00001, 50.00001], [7.0, 50.00001], [7.0, 50.0]]]},
        "with a hole": {"type": "Polygon", "coordinates": [
            [[7.0, 50.0], [7.02, 50.0], [7.02, 50.01], [7.0, 50.01], [7.0, 50.0]],
            [[7.005, 50.003], [7.015, 50.003], [7.015, 50.007], [7.005, 50.007], [7.005, 50.003]]]},
        "two parts": {"type": "MultiPolygon", "coordinates": [
            [[[7.0, 50.0], [7.004, 50.0], [7.004, 50.004], [7.0, 50.004], [7.0, 50.0]]],
            [[[7.01, 50.005], [7.02, 50.005], [7.02, 50.01], [7.01, 50.01], [7.01, 50.005]]]]},
    }
    connection = connect(test_database)
    cursor = connection.cursor()
    for label, geometry in outlines.items():
        area = {"type": "area", "value": "Invented", "geometry": geometry}
        body = run(db_client, [CAFE, PHARMACY], DISTANCE, area=area).get_json()
        assert body["status"] == "success", (label, body)
        hexes = set(re.findall(r"'([0-9a-f]{20,})'::geometry", body["query"]))
        assert len(hexes) == 1 and body["query"].count("ST_SimplifyPreserveTopology") == 0, label   # once, as a constant
        old = "ST_SetSRID(ST_SimplifyPreserveTopology(ST_GeomFromGeoJSON(%s), 0.001), 4326)"
        cursor.execute(f"SELECT encode(ST_AsEWKB({old}), 'hex') = %s", (json.dumps(geometry), next(iter(hexes))))
        assert cursor.fetchone()[0] is True, label
    connection.close()


# --- 8. the settings test on the indexes ---------------------------------------------------------

@pytest.fixture
def indexed_database(test_database):
    connection = connect(test_database)
    connection.cursor().execute(DATA.read_text())
    speed.forget()
    yield connection
    cursor = connection.cursor()
    cursor.execute("DROP FUNCTION spot_tag_tokens(jsonb) CASCADE")
    cursor.execute("DROP INDEX IF EXISTS planet_trgm_name, planet_trgm_brand, planet_trgm_short_name, planet_trgm_name_en, "
                   "planet_trgm_int_name, planet_trgm_official_name, planet_trgm_addr_street")
    connection.close()
    speed.forget()


SEARCHES = {
    "list value": ([PIZZA], None),
    "capitals": ([node(0, "italian", leaf("amenity", "restaurant"), leaf("cuisine", "ITALIAN"))], None),
    "name": ([node(0, "named", leaf("name", "cafe", "~"))], None),
    "cyrillic name": ([node(0, "kafe", leaf("name", "кафе москва", "~"))], None),
}


@pytest.mark.parametrize("name", list(SEARCHES))
def test_db_the_settings_read_the_indexes_and_the_rows_are_the_same(db_client, indexed_database, monkeypatch, name):
    """The fixture is tiny, so the planner scans it and the indexes are never read; with
    enable_seqscan off (and no bitmap scan, a plain index scan) a search must still give the rows of
    the settings that read no index."""
    nodes, edges = SEARCHES[name]
    monkeypatch.setenv("TAG_TOKENS", "off")
    monkeypatch.setenv("TEMP_TABLES", "off")
    plain = found(run(db_client, nodes, edges))
    assert any(plain.values())
    # every connection of the pool reads the indexes: the database's setting applies to new connections
    config = db_client.application.config
    admin = indexed_database.cursor()
    admin.execute("SELECT current_database()")
    database_name = admin.fetchone()[0]
    admin.execute(sql.SQL("ALTER DATABASE {} SET enable_seqscan = off").format(sql.Identifier(database_name)))
    try:
        database.db_pool.closeall()
        # the pool is rebuilt from the settings it was built from
        from tests.pg_fixture import admin_dsn, config as make_config
        database.initialize_connection_pool(make_config(admin_dsn(), database_name))
        for tokens in ("on", "auto"):
            monkeypatch.setenv("TAG_TOKENS", tokens)
            speed.forget()
            monkeypatch.setenv("TEMP_TABLES", "on")
            assert found(run(db_client, nodes, edges)) == plain, tokens
        # the token test really is answered from the index in this setting
        with indexed_database.cursor() as cursor:
            cursor.execute("SET enable_seqscan = off")
            cursor.execute("EXPLAIN SELECT 1 FROM planet WHERE spot_tag_tokens(tags) @> ARRAY['cuisine' || chr(1) || 'pizza']")
            assert "planet_tag_tokens_gin" in "\n".join(r[0] for r in cursor.fetchall())
    finally:
        admin.execute(sql.SQL("ALTER DATABASE {} RESET enable_seqscan").format(sql.Identifier(database_name)))
        database.db_pool.closeall()
        database.db_pool = None
