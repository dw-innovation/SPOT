"""The speed work changes the time of a search, never its rows.

The same searches run with the token index and the temporary tables off and on, and the ids must be
the same; the SQL's shape is checked without a database. `tests/data/speed.sql` is a copy of
`sql/speed.sql` of the import repository (the test below fails when the two differ).
"""

import copy
from pathlib import Path

import psycopg2
import pytest
from flask import g

from lib import constructor, speed
from tests.pg_fixture import BOX, WEST
from tests.test_db_queries import BBOX, CAFE, PHARMACY, found, leaf, node, run

DATA = Path(__file__).parent / "data" / "speed.sql"
IMPORT_COPY = Path(__file__).resolve().parents[5] / "infra" / "osm2pgsql" / "sql" / "speed.sql"   # the import's, in this repository

DISTANCE = [{"source": 0, "target": 1, "type": "distance", "value": "200 m"}]
CONTAINS = [{"source": 0, "target": 1, "type": "contains"}]
PARK = node(0, "park", leaf("leisure", "park"))
PLAYGROUND = node(1, "playground", leaf("leisure", "playground"))
BENCHES = node(0, "bench", leaf("amenity", "bench"), kind="cluster", minPoints=3, maxDistance="50 m")
PIZZA = node(0, "pizza", leaf("amenity", "restaurant"), leaf("cuisine", "pizza"))
ITALIAN = node(0, "italian", leaf("amenity", "restaurant"), leaf("cuisine", "ITALIAN"))
NAMED = node(0, "named", leaf("name", "cafe", "~"))
STREET_OR = {"id": 0, "type": "nwr", "name": "either", "filters": [
    {"or": [leaf("cuisine", "pizza"), leaf("shop", "bakery"), leaf("name", "кафе москва", "~")]}]}
LINKED = node(2, "restaurant", leaf("amenity", "restaurant"))

SEARCHES = {
    "box": ([CAFE], None, BBOX),
    "list value": ([PIZZA], None, BBOX),
    "capitals": ([ITALIAN], None, BBOX),
    "name": ([NAMED], None, BBOX),
    "or": ([STREET_OR], None, BBOX),
    "distance": ([CAFE, PHARMACY], DISTANCE, BBOX),
    "contains": ([PARK, PLAYGROUND], CONTAINS, BBOX),
    "cluster": ([BENCHES], None, BBOX),
    "polygon": ([CAFE], None, {"type": "area", "value": "Invented West", "geometry": WEST}),
    "polygon distance": ([CAFE, PHARMACY], DISTANCE, {"type": "area", "value": "Invented West", "geometry": WEST}),
    "chain": ([CAFE, PHARMACY, node(2, "school", leaf("amenity", "school"))],
              DISTANCE + [{"source": 1, "target": 2, "type": "distance", "value": "1 km"}], BBOX),
}


def build(nodes, edges, area, temp_tables):
    from lib.utils import clean_spot_query, set_area
    import app as app_module

    with app_module.app.app_context():
        data = clean_spot_query({"area": copy.deepcopy(area), "nodes": copy.deepcopy(nodes), "edges": edges or []})
        set_area(data)
        return constructor.construct_plan(data, temp_tables=temp_tables)


def text(statements):
    return "\n".join(repr(s) for s in statements)


def test_the_copy_of_the_migration_is_the_import_repositorys():
    if not IMPORT_COPY.exists():
        pytest.skip("the import folder (infra/osm2pgsql) is not here")
    assert DATA.read_text() == IMPORT_COPY.read_text()


def test_without_temp_tables_the_plan_is_one_query(monkeypatch):
    monkeypatch.setenv("TABLE_VIEW", "planet")
    setup, query = build([CAFE, PHARMACY], DISTANCE, BBOX, temp_tables=False)
    assert setup == [] and "MATERIALIZED" not in repr(query).replace("NOT MATERIALIZED", "")


def test_only_the_related_nodes_become_temporary_tables(monkeypatch):
    monkeypatch.setenv("TABLE_VIEW", "planet")
    lone = node(2, "school", leaf("amenity", "school"))
    setup, query = build([CAFE, PHARMACY, lone], DISTANCE, BBOX, temp_tables=True)
    statements = text(setup)
    assert statements.count("CREATE TEMP TABLE") == 2 and "ON COMMIT DROP" in statements
    assert "__t0" in statements and "__t1" in statements and "__t2" not in statements
    # a distance reads the projected geometry only; "contains" the stored one only
    assert "USING gist (transformed_geom)" in statements and "USING gist (geom)" not in statements
    assert statements.count("ANALYZE") == 2
    assert "NOT MATERIALIZED" in repr(query)
    setup, _ = build([PARK, PLAYGROUND], CONTAINS, BBOX, temp_tables=True)
    assert "USING gist (geom)" in text(setup) and "USING gist (transformed_geom)" not in text(setup)


def test_a_node_without_a_relation_makes_no_temporary_table(monkeypatch):
    monkeypatch.setenv("TABLE_VIEW", "planet")
    assert build([CAFE], None, BBOX, temp_tables=True)[0] == []


def test_every_set_is_cut_in_its_own_branch(monkeypatch):
    monkeypatch.setenv("TABLE_VIEW", "planet")
    monkeypatch.setenv("MAX_NODES_PER_SET", "7")
    query = repr(build([CAFE, PHARMACY], DISTANCE, BBOX, temp_tables=False)[1])
    assert "ROW_NUMBER(" not in query and query.count("AS branch LIMIT ") == 2 and query.count("Literal(8)") == 2


def test_the_token_test_follows_the_plain_one_as_its_own_condition(monkeypatch):
    monkeypatch.setenv("TABLE_VIEW", "planet")
    from lib.ctes.construct_where_clause import construct_cte_where_clause, equal_value_sql
    filters = [{"or": [leaf("cuisine", "Pizza"), leaf("name", "cafe", "~")]}, leaf("height", "3 m", ">")]
    import app as app_module
    with app_module.app.app_context():
        g.area, g.utm = {"type": "bbox", "bbox": [7, 50, 7.1, 50.1]}, 32632
        monkeypatch.setenv("TAG_TOKENS", "off")
        plain = repr(construct_cte_where_clause(filters))
        monkeypatch.setenv("TAG_TOKENS", "on")
        both = repr(construct_cte_where_clause(filters))
        # "auto" without a database is today's SQL (no database even when an earlier test opened the
        # pool on one that has the token index, e.g. the benchmark's loader output)
        monkeypatch.setenv("TAG_TOKENS", "auto")
        from lib import database

        def no_database():
            raise RuntimeError("no database in this test")

        monkeypatch.setattr(database, "get_db", no_database)
        speed.forget()
        assert repr(construct_cte_where_clause(filters)) == plain
        speed.forget()
    assert "spot_tag_tokens" not in plain
    # the plain conditions come first, the token one once, for the filter that has a "="
    assert both.count("spot_tag_tokens(tags) @>") == 1
    assert both.index("lower(tags->>") < both.index("spot_tag_tokens(tags) @>")
    assert "spot_tag_tokens" in repr(equal_value_sql("cuisine", "Pizza", tokens=True))
    assert "spot_tag_tokens" not in repr(equal_value_sql("cuisine", "Pizza"))


def test_the_name_test_is_a_like_on_the_cleaned_text(monkeypatch):
    from lib.ctes.construct_where_clause import contains_text_sql
    query = repr(contains_text_sql("name", "Café Rhein"))
    assert "LIKE" in query and "strpos(lower(regexp_replace" not in query and "COALESCE(lower(regexp" not in query


@pytest.fixture
def indexed(test_database):
    """The migration applied to the throw-away database, and removed again afterwards."""
    connection = psycopg2.connect(dbname=test_database["name"], user=test_database["user"],
                                  password=test_database["password"], host=test_database["host"],
                                  port=test_database["port"], connect_timeout=10)
    connection.autocommit = True
    with connection.cursor() as cursor:
        cursor.execute(DATA.read_text())
    speed.forget()
    yield connection
    with connection.cursor() as cursor:
        cursor.execute("DROP FUNCTION spot_tag_tokens(jsonb) CASCADE")
        cursor.execute("DROP INDEX IF EXISTS planet_trgm_name, planet_trgm_brand, planet_trgm_short_name, "
                       "planet_trgm_name_en, planet_trgm_int_name, planet_trgm_official_name, planet_trgm_addr_street")
    connection.close()
    speed.forget()


def test_db_the_migration_runs_twice_and_auto_notices_it(db_client, indexed, monkeypatch):
    with indexed.cursor() as cursor:
        cursor.execute(DATA.read_text())   # idempotent
        cursor.execute("SELECT count(*) FROM pg_indexes WHERE tablename = 'planet' AND "
                       "(indexname LIKE 'planet_trgm_%' OR indexname = 'planet_tag_tokens_gin')")
        assert cursor.fetchone()[0] == 9      # the token index, seven trigram indexes on keys, the names index
    import app as app_module

    monkeypatch.setenv("TAG_TOKENS", "auto")
    speed.forget()
    with app_module.app.app_context():
        assert speed.tag_tokens_ready() is True
    with indexed.cursor() as cursor:
        cursor.execute("DROP INDEX planet_tag_tokens_gin")
    speed.forget()
    with app_module.app.app_context():
        assert speed.tag_tokens_ready() is False   # the function alone does not count: no index, no use


@pytest.mark.parametrize("name", list(SEARCHES))
def test_db_the_same_rows_whatever_the_speed_settings(db_client, indexed, monkeypatch, name):
    nodes, edges, area = SEARCHES[name]
    monkeypatch.setenv("TAG_TOKENS", "off")
    monkeypatch.setenv("TEMP_TABLES", "off")
    plain = found(run(db_client, nodes, edges, area=area))
    assert any(plain.values()) or name == "polygon distance"
    for tokens, temp in (("on", "off"), ("off", "on"), ("on", "on")):
        monkeypatch.setenv("TAG_TOKENS", tokens)
        monkeypatch.setenv("TEMP_TABLES", temp)
        assert found(run(db_client, nodes, edges, area=area)) == plain, (tokens, temp)


def test_db_the_list_and_capital_matches_come_from_the_tokens(db_client, indexed, monkeypatch):
    monkeypatch.setenv("TAG_TOKENS", "on")
    assert found(run(db_client, [PIZZA]))["pizza"] == {"node/901", "node/903"}
    assert found(run(db_client, [ITALIAN]))["italian"] == {"node/901", "node/902"}


def test_db_the_temporary_tables_are_gone_after_a_search(db_client, indexed, monkeypatch):
    monkeypatch.setenv("TEMP_TABLES", "on")
    run(db_client, [CAFE, PHARMACY], DISTANCE)
    with indexed.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM pg_class WHERE relname LIKE '\\_\\_t%'")
        assert cursor.fetchone()[0] == 0


def test_db_a_cut_set_is_flagged_with_the_limit_in_each_branch(db_client, monkeypatch):
    monkeypatch.setenv("MAX_NODES_PER_SET", "2")
    for temp in ("off", "on"):
        monkeypatch.setenv("TEMP_TABLES", temp)
        answer = run(db_client, [CAFE, PHARMACY], [{"source": 0, "target": 1, "type": "distance", "value": "1 km"}])
        body = answer.get_json()
        assert answer.status_code == 200 and body["sets"]["stats"]["cafe"] == 2
        assert body["warnings"][0]["type"] == "maxNodesExceeded" and body["warnings"][0]["sets"] == ["cafe"]


def test_db_the_polygon_is_simplified_once_and_sent_as_a_constant(db_client, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    import app as app_module
    monkeypatch.setattr(app_module, "environment", "development")
    area = {"type": "area", "value": "Invented West", "geometry": WEST}
    body = run(db_client, [CAFE, PHARMACY], DISTANCE, area=area).get_json()
    assert body["query"].count("ST_SimplifyPreserveTopology") == 0 and "::geometry" in body["query"]
    assert run(db_client, [CAFE], area=area).get_json()["sets"]["stats"] == {"cafe": 1}


def test_db_timeout_zero_is_no_limit_with_the_temporary_tables(db_client, monkeypatch):
    # PostgreSQL reads statement_timeout 0 as "no limit"; the shared deadline must not turn it into 1 ms
    monkeypatch.setenv("TEMP_TABLES", "on")
    monkeypatch.setenv("TIMEOUT", "0")
    answer = run(db_client, [CAFE, PHARMACY], DISTANCE)
    assert answer.status_code == 200, answer.get_json()
