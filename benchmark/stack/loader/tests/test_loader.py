"""The loader on an invented extract (data/sample.osm): every tag kept, every kind of object present
with its tags, the contract's columns and indexes, the notes, the members, the stamp, and that a
second load and the settings behave. Needs LOADER_TEST_DB (conftest.py)."""
from __future__ import annotations

import hashlib
import json

import pytest

from loader_helpers import DATA, LOADER, db_url, drop_database, needs_db, new_database, osm_objects, query, run_loader

# (primitive_type, id) -> geometry kind, for every tagged object that has a geometry
EXPECTED = {
    ("node", 1): "POINT", ("node", 2): "POINT", ("node", 3): "POINT", ("node", 4): "POINT", ("node", 5): "POINT",
    ("way", 10): "LINESTRING",          # an open way
    ("way", 11): "POLYGON",             # a closed building
    ("way", 12): "LINESTRING",          # a closed fence: not an area
    ("way", 13): "POLYGON",             # a square: highway=pedestrian with area=yes
    ("way", 16): "LINESTRING",          # a river
    ("relation", 100): "POLYGON",       # a multipolygon with a hole
    ("relation", 101): "MULTILINESTRING",   # a bus route (osm2pgsql 2.1 keeps the merged line as a multi)
    ("relation", 102): "LINESTRING",    # a waterway relation
    ("relation", 103): "GEOMETRYCOLLECTION",   # a site: its node and way members
    ("relation", 104): "GEOMETRYCOLLECTION",   # a multipolygon that does not close: members kept
    ("relation", 106): "POLYGON",       # an administrative boundary
    ("relation", 107): "GEOMETRYCOLLECTION",   # a turn restriction
}


def planet(name: str) -> dict[tuple[str, int], dict]:
    return {(p, i): {"tags": t, "kind": g} for p, i, t, g in
            query(name, "SELECT primitive_type, node_id, tags, GeometryType(geom) FROM planet")}


def test_loader_keeps_every_tag_of_every_object(loaded):
    rows = planet(loaded)
    objects = osm_objects(DATA / "sample.osm")
    for (p, i), row in rows.items():
        assert row["tags"] == objects[f"{p}/{i}"]["tags"], f"{p}/{i}"
    cafe = rows[("node", 1)]["tags"]
    # metadata keys stay too (no tag filter), and names in any script
    assert {"created_by", "source", "note", "fixme", "tiger:county", "name:mk"} <= set(cafe)
    assert cafe["name"] == "Café Kölsch" and cafe["name:mk"] == "Кафе Келн"
    # objects whose only tags are metadata keys are rows as well
    assert rows[("node", 2)]["tags"] == {"source": "survey"} and ("node", 3) in rows


def test_loader_every_kind_of_object_is_a_row_with_its_geometry(loaded):
    rows = planet(loaded)
    assert {k: v["kind"] for k, v in rows.items()} == EXPECTED
    # untagged nodes and ways (vertices, members) have no rows
    assert not [k for k in rows if k[1] >= 1000 or k in (("way", 14), ("way", 15), ("way", 17))]
    holes = query(loaded, "SELECT ST_NumInteriorRings(geom) FROM planet WHERE primitive_type = 'relation' AND node_id = 100")
    assert holes == [(1,)]
    # the route keeps route, ref and network; the boundary its admin_level
    assert rows[("relation", 101)]["tags"]["ref"] == "603" and rows[("relation", 101)]["tags"]["network"] == "VRS"
    assert rows[("relation", 106)]["tags"]["admin_level"] == "8"
    # the site's collection holds its bench and its building's outline
    parts = query(loaded, "SELECT GeometryType((ST_Dump(geom)).geom) FROM planet WHERE node_id = 103 AND osm_type = 'R'")
    assert sorted(p for (p,) in parts) == ["LINESTRING", "POINT"]


def test_loader_notes_say_why_an_object_has_no_row_or_another_geometry(loaded):
    notes = {(t, i): n for t, i, n in query(loaded, "SELECT osm_type, osm_id, note FROM spot_loader_notes")}
    assert notes == {("W", 19): "no geometry", ("R", 105): "no geometry",
                     ("R", 104): "type=multipolygon not built: members kept as a collection"}


def test_loader_relation_members_in_planet_members(loaded):
    got = query(loaded, "SELECT relation_id, seq, member_type, member_id, role FROM planet_members ORDER BY 1, 2")
    assert [g for g in got if g[0] == 101] == [(101, 1, "node", 5, "stop"), (101, 2, "way", 17, ""), (101, 3, "way", 18, "")]
    assert (105, 1, "relation", 101, "") in got and (100, 2, "way", 15, "inner") in got


def test_loader_contract_columns_srid_and_indexes(loaded):
    cols = dict(query(loaded, "SELECT column_name, data_type FROM information_schema.columns WHERE table_name = 'planet'"))
    assert {k: cols[k] for k in ("node_id", "primitive_type", "tags", "geom")} == {
        "node_id": "bigint", "primitive_type": "text", "tags": "jsonb", "geom": "USER-DEFINED"}
    assert query(loaded, "SELECT DISTINCT ST_SRID(geom) FROM planet") == [(4326,)]
    defs = " | ".join(d for (d,) in query(loaded, "SELECT indexdef FROM pg_indexes WHERE tablename = 'planet'"))
    for needle in ("USING gist (geom)", "USING gin (tags)", "spot_tag_tokens(tags)", "(osm_type, node_id)"):
        assert needle in defs
    assert defs.count("gin_trgm_ops") == 8      # seven keys and spot_name_text(tags)
    import importlib.util
    spec = importlib.util.spec_from_file_location("spotdb", LOADER / "spotdb.py")
    spotdb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(spotdb)
    result = spotdb.check(db_url(loaded), full=True)
    assert not [r for r in result if r[0] != "ok"], result


def test_loader_stamp_names_the_loader_version_of_these_files(loaded):
    stamp = dict(query(loaded, "SELECT key, value FROM spot_loader"))
    sql = (LOADER / "sql" / "speed.sql").read_bytes().splitlines(keepends=True)  # without its comment lines
    files = b"".join((LOADER / f).read_bytes() for f in ("load.sh", "spot_loader.lua"))
    files += b"".join(ln for ln in sql if not ln.lstrip().startswith(b"--"))
    assert stamp["loader_version"] == hashlib.sha256(files).hexdigest()[:16]
    assert stamp["osm2pgsql"].startswith("osm2pgsql version 2.") and stamp["inputs"].startswith("sample.osm ")


@needs_db
def test_loader_a_second_load_and_the_sql_alone_give_the_same_rows():
    name = new_database()
    try:
        run_loader(name, ["/osm/sample.osm"])
        first = planet(name)
        run_loader(name, ["/osm/sample.osm"])
        run_loader(name, ["sql"])
        assert planet(name) == first
        # slim mode (as for a country) gives the same rows
        run_loader(name, ["/osm/sample.osm"], env={"LOADER_SLIM": "on"})
        assert planet(name) == first
        assert query(name, "SELECT count(*) FROM pg_tables WHERE tablename LIKE 'planet_osm_%%'") == [(0,)]
    finally:
        drop_database(name)


@needs_db
def test_loader_other_relations_skip_setting_and_a_foreign_view():
    name = new_database()
    try:
        run_loader(name, ["/osm/sample.osm"], env={"SPOT_LOADER_OTHER_RELATIONS": "skip"})
        rows = planet(name)
        assert ("relation", 103) not in rows and ("relation", 107) not in rows
        assert ("relation", 104) in rows and ("relation", 100) in rows   # multipolygons stay
        notes = dict(((t, i), n) for t, i, n in query(name, "SELECT osm_type, osm_id, note FROM spot_loader_notes"))
        assert notes[("R", 103)] == "skipped: type=site"
        # a planet that is a view belongs to another importer: the loader stops and leaves it
        query(name, "DROP TABLE planet; CREATE VIEW planet AS SELECT 1 AS node_id")
        done = run_loader(name, ["/osm/sample.osm"], check=False)
        assert done.returncode == 2 and "not a table" in done.stderr
        assert query(name, "SELECT count(*) FROM planet") == [(1,)]
    finally:
        drop_database(name)


@needs_db
def test_loader_without_input_says_so():
    name = new_database()
    try:
        done = run_loader(name, ["load"], check=False)
        assert done.returncode == 2 and "no input" in done.stderr
    finally:
        drop_database(name)


@pytest.mark.parametrize("copy", ["SPOT-osm2pgsql-docker/sql/speed.sql",
                                  "kid2-spot-osm-query-api/app/tests/data/speed.sql"])
def test_loader_speed_sql_is_the_query_apis(copy):
    other = LOADER.parents[2] / copy
    if not other.exists():
        pytest.skip(f"no checkout of {copy.split('/')[0]}")
    assert (LOADER / "sql" / "speed.sql").read_bytes() == other.read_bytes()
