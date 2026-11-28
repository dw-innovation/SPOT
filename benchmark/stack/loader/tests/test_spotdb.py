"""spotdb.py: the contract check and the comparison of two databases, on the invented extract. Needs
LOADER_TEST_DB (loader_helpers.py)."""
from __future__ import annotations

import importlib.util

import pytest

from loader_helpers import LOADER, TEST_DB, db_url, drop_database, needs_db, new_database, query, run_loader

spec = importlib.util.spec_from_file_location("spotdb", LOADER / "spotdb.py")
spotdb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(spotdb)


def test_spotdb_names_and_urls():
    assert spotdb.url("osm_full") == "postgresql://postgres:lodestar@127.0.0.1:55433/osm_full"
    assert spotdb.url("postgresql://u:p@h:1/x") == "postgresql://u:p@h:1/x"
    assert spotdb.label("postgresql://u:p@h:1/x") == "h:1/x"


def test_spotdb_compare_sample_counts_missing_other_tags_and_kinds():
    src = [{"id": 1, "tags": {"a": "1", "b": "2"}, "g": "POINT"}, {"id": 2, "tags": {"a": "1"}, "g": "POINT"},
           {"id": 3, "tags": {"a": "1"}, "g": "POLYGON"}]
    other = {1: {"id": 1, "tags": {"a": "1"}, "g": "POINT"}, 3: {"id": 3, "tags": {"a": "1"}, "g": "LINESTRING"}}
    got = spotdb.compare_sample(src, other)
    assert got["missing"] == [2] and got["tags_differ"] == [1] and got["equal"] == 1
    assert got["keys_only_here"] == [("b", 1)] and got["kind_differs"] == ["3 POLYGON -> LINESTRING"]


@pytest.fixture(scope="module")
def pair():
    if not TEST_DB:
        pytest.skip("LOADER_TEST_DB is not set")
    a, b = new_database(), new_database()
    try:
        run_loader(a, ["/osm/sample.osm"])
        run_loader(b, ["/osm/sample.osm"])
        yield a, b
    finally:
        drop_database(a)
        drop_database(b)


@needs_db
def test_spotdb_diff_of_two_equal_loads_is_empty(pair):
    a, b = pair
    r = spotdb.diff(db_url(a), db_url(b), n=50)
    assert all(k["a"] == k["b"] for k in r["kinds"]) and r["rows"]["a"] == r["rows"]["b"] == 17
    assert r["keys"]["only_a"] == r["keys"]["only_b"] == r["keys"]["count_differs"] == []
    for both in r["sample"].values():
        for s in both.values():
            assert s["equal"] == s["sampled"] and not s["missing"] and not s["kind_differs"]


@needs_db
def test_spotdb_diff_shows_a_filtered_importer(pair):
    a, b = pair
    # B as another importer might make it: metadata keys dropped, one relation left out, one way as a polygon
    query(b, "UPDATE planet SET tags = tags - 'created_by' - 'source' - 'note' WHERE primitive_type = 'node'")
    query(b, "DELETE FROM planet WHERE primitive_type = 'relation' AND node_id = 107")
    query(b, "UPDATE planet SET geom = ST_MakePolygon(geom) WHERE primitive_type = 'way' AND node_id = 12")
    r = spotdb.diff(db_url(a), db_url(b), n=50)
    kinds = {(k["primitive"], k["geometry"]): (k["a"], k["b"]) for k in r["kinds"]}
    assert kinds[("relation", "GEOMETRYCOLLECTION")] == (3, 2)
    assert kinds[("way", "POLYGON")] == (2, 3)
    assert ("created_by", 2) in r["keys"]["only_a"] and ("note", 1) in r["keys"]["only_a"]
    assert ("source", 2, 0) in r["keys"]["count_differs"] or ("source", 2) in r["keys"]["only_a"]
    nodes = r["sample"]["node"]["a_in_b"]
    assert sorted(nodes["tags_differ"]) == [1, 2, 3]
    assert dict(nodes["keys_only_here"])["created_by"] == 2
    assert r["sample"]["relation"]["a_in_b"]["missing"] == [107]
    assert r["sample"]["way"]["a_in_b"]["kind_differs"] == ["12 LINESTRING -> POLYGON"]
    spotdb.print_diff(r)   # the text report runs on it


@needs_db
def test_spotdb_check_fails_on_what_the_query_api_cannot_read():
    name = new_database()
    try:
        query(name, "CREATE EXTENSION IF NOT EXISTS postgis")
        assert spotdb.check(db_url(name))[0][0] == "fail"   # no planet
        query(name, "CREATE TABLE planet (node_id bigint, primitive_type text, tags json, geom geometry)")
        assert ("fail", "column tags is json, not jsonb") in spotdb.check(db_url(name))
        query(name, "DROP TABLE planet; CREATE TABLE planet (node_id bigint, primitive_type text, tags jsonb, geom geometry)")
        query(name, "INSERT INTO planet VALUES (1, 'node', '{\"a\": \"1\"}', ST_GeomFromText('POLYGON((0 0,1 0,1 1,0 0))', 4326)),"
                    " (2, 'nwr', '{\"a\": 1}', ST_GeomFromText('POINT(0 0)', 3857)), (2, 'nwr', '{}', ST_GeomFromText('POINT(0 0)', 3857))")
        result = spotdb.check(db_url(name), full=True)
        fails = [text for level, text in result if level == "fail"]
        assert any("SRID [3857]" in t for t in fails)
        assert any("not node, way, relation" in t for t in fails)
        assert any("node POLYGON" in t for t in fails)
        assert any("not strings" in t for t in fails)
        assert any("more than one row" in t for t in fails)
        assert any("no GiST index" in t for t in fails)
        assert spotdb.main(["check", db_url(name)]) == 1
    finally:
        drop_database(name)
