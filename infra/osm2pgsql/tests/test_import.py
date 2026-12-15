"""Import tests: the image imports an invented extract (tests/data/sample.osm) into a throw-away
database and the tables are checked.

    IMPORT_TEST_DB      libpq URL of a PostGIS server's `postgres` database; the tests create
                        `spot_import_test_<random>` there and drop it at the end (unset: skipped)
    IMPORT_TEST_IMAGE   the image to test (default spot-osm2pgsql:test, built from this folder:
                        docker build --network host -t spot-osm2pgsql:test .)

The image runs with the host network, so the server must be reachable from the host.
"""
from __future__ import annotations

import os
import subprocess
import uuid
from pathlib import Path
from urllib.parse import unquote, urlparse

import pytest

psycopg2 = pytest.importorskip("psycopg2")

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "tests" / "data"
TEST_DB = os.environ.get("IMPORT_TEST_DB")
IMAGE = os.environ.get("IMPORT_TEST_IMAGE", "spot-osm2pgsql:test")

pytestmark = pytest.mark.skipif(not TEST_DB, reason="IMPORT_TEST_DB is not set")


def _server() -> dict:
    url = urlparse(TEST_DB)
    return {"host": url.hostname or "127.0.0.1", "port": str(url.port or 5432),
            "user": unquote(url.username or "postgres"), "password": unquote(url.password or "")}


def _connect(dbname: str):
    s = _server()
    conn = psycopg2.connect(host=s["host"], port=s["port"], user=s["user"], password=s["password"], dbname=dbname)
    conn.autocommit = True
    return conn


def docker_run(dbname: str, args: list[str] | None = None, env: dict | None = None,
               entrypoint: str | None = None) -> subprocess.CompletedProcess:
    """Run the image against `dbname`: with `args`, osm2pgsql's own arguments; without, the
    image's default command."""
    s = _server()
    pg_env = {"PGHOST": s["host"], "PGPORT": s["port"], "PGUSER": s["user"], "PGPASSWORD": s["password"],
              "PGDATABASE": dbname, **(env or {})}
    cmd = ["docker", "run", "--rm", "--network", "host",
           "-v", f"{ROOT / 'data'}:/data:ro", "-v", f"{SAMPLE}:/osm:ro"]
    for key, value in pg_env.items():
        cmd += ["-e", f"{key}={value}"]
    if entrypoint:
        cmd += ["--entrypoint", entrypoint]
    cmd.append(IMAGE)
    cmd += args or []
    return subprocess.run(cmd, capture_output=True, text=True, timeout=300)


def osm2pgsql_args(dbname: str) -> list[str]:
    s = _server()
    return ["-H", s["host"], "-P", s["port"], "-U", s["user"], "-d", dbname, "--number-processes", "1",
            "-O", "flex", "-S", "/data/filter.lua", "/osm/sample.osm"]


@pytest.fixture(scope="module")
def image():
    found = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, text=True)
    if found.returncode != 0:
        pytest.fail(f"image {IMAGE} not found; build it: docker build --network host -t {IMAGE} {ROOT}")
    return IMAGE


@pytest.fixture(scope="module")
def database(image):
    name = f"spot_import_test_{uuid.uuid4().hex[:8]}"
    admin = _connect("postgres")
    with admin.cursor() as cur:
        cur.execute(f'CREATE DATABASE "{name}"')
    db = _connect(name)
    with db.cursor() as cur:
        cur.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    db.close()
    yield name
    with admin.cursor() as cur:
        cur.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    admin.close()


@pytest.fixture(scope="module")
def imported(database):
    """The sample imported with filter.lua (osm2pgsql's arguments given explicitly)."""
    result = docker_run(database, osm2pgsql_args(database), entrypoint="osm2pgsql")
    assert result.returncode == 0, result.stderr[-3000:]
    conn = _connect(database)
    yield conn
    conn.close()


def rows(conn, sql: str, params=()) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def geometry_types(conn, table: str, id_column: str) -> dict[int, str]:
    return dict(rows(conn, f"SELECT {id_column}, GeometryType(geom) FROM {table}"))


# The import runs on osm2pgsql 2.x, and the image pins its version.

def test_image_has_osm2pgsql_2(image):
    out = subprocess.run(["docker", "run", "--rm", "--entrypoint", "osm2pgsql", image, "--version"],
                         capture_output=True, text=True, timeout=60)
    text = out.stdout + out.stderr
    assert "osm2pgsql version 2." in text, text


def test_import_runs_and_keeps_allowed_tags(imported):
    nodes = dict(rows(imported, "SELECT node_id, tags FROM nodes"))
    assert set(nodes) == {1}, "only the tagged node with an allowed key"
    assert nodes[1] == {"amenity": "cafe", "name": "Testcafe"}, "website is not an allowed key"
    ways = dict(rows(imported, "SELECT way_id, tags FROM ways"))
    assert ways[103] == {"building": "yes", "name": "Testhaus"}
    assert 111 not in ways


def test_dockerfile_pins_base_and_version():
    text = (ROOT / "Dockerfile").read_text()
    assert "latest" not in text
    assert "@sha256:" in text, "the base image is pinned by digest"
    assert "osm2pgsql=${OSM2PGSQL_VERSION}" in text, "the package version is pinned"


# One process_relation; multipolygons and boundaries kept, routes and waterways as lines.

def test_multipolygon_relation_is_imported_with_its_hole(imported):
    found = rows(imported, "SELECT tags, ST_Dimension(geom), ST_NumInteriorRings(ST_GeometryN(geom, 1)) "
                           "FROM relations WHERE relation_id = 201")
    assert found == [({"landuse": "forest", "name": "Testwald"}, 2, 1)]


def test_boundary_is_in_relations_and_boundaries(imported):
    assert rows(imported, "SELECT tags, ST_Dimension(geom) FROM relations WHERE relation_id = 202") == \
        [({"boundary": "administrative", "name": "Testdorf"}, 2)]
    boundaries = rows(imported, "SELECT tags FROM boundaries")
    assert [t for (t,) in boundaries] == [
        {"type": "boundary", "boundary": "administrative", "admin_level": "8", "name": "Testdorf"}]


def test_routes_and_waterways_are_lines(imported):
    found = dict(rows(imported, "SELECT relation_id, ST_Dimension(geom) FROM relations"))
    assert found.get(203) == 1 and found.get(206) == 1


def test_relations_without_geometry_or_tags_are_skipped(imported):
    ids = {r for (r,) in rows(imported, "SELECT relation_id FROM relations")}
    assert ids == {201, 202, 203, 206}, "site (204) and the untagged multipolygon (205) are skipped"


# Open ways are lines (roads, rivers, railways), not dropped.

def test_open_ways_are_lines(imported):
    found = {w: (t, g) for w, t, g in rows(imported, "SELECT way_id, tags, GeometryType(geom) FROM ways")}
    assert found.get(101) == ({"highway": "residential", "name": "Teststrasse"}, "LINESTRING")
    assert found.get(106) == ({"waterway": "river", "name": "Testfluss"}, "LINESTRING")


# A closed way is an area only when its tags say so (osm2pgsql's area rules, the same
# as the all-tags import of the benchmark); fences, roundabouts and loops stay lines.

def test_closed_ways_without_area_tags_are_lines(imported):
    found = geometry_types(imported, "ways", "way_id")
    assert found.get(102) == "LINESTRING", "a closed fence"
    assert found.get(104) == "LINESTRING", "a roundabout"
    assert found.get(110) == "LINESTRING", "a closed pedestrian street without area=yes"


def test_closed_ways_with_area_tags_are_polygons(imported):
    found = geometry_types(imported, "ways", "way_id")
    assert found.get(103) == "POLYGON", "a building"
    assert found.get(105) == "POLYGON", "a pedestrian square with area=yes"


# The planet view and its indexes are SQL in this repository (sql/planet.sql).

def apply_planet_sql(conn):
    with conn.cursor() as cur:
        cur.execute((ROOT / "sql" / "planet.sql").read_text())


def test_planet_view_has_the_query_apis_columns(imported):
    apply_planet_sql(imported)
    apply_planet_sql(imported)  # idempotent
    columns = rows(imported, "SELECT column_name FROM information_schema.columns "
                             "WHERE table_name = 'planet' ORDER BY ordinal_position")
    assert [c for (c,) in columns] == ["node_id", "primitive_type", "tags", "geom"]
    counts = dict(rows(imported, "SELECT primitive_type, count(*) FROM planet GROUP BY 1"))
    assert counts == {"node": 1, "way": 7, "relation": 4}
    assert rows(imported, "SELECT primitive_type FROM planet WHERE node_id = 201") == [("relation",)]


def test_tags_have_gin_and_geometries_gist_indexes(imported):
    apply_planet_sql(imported)
    indexes = rows(imported, "SELECT tablename, indexdef FROM pg_indexes WHERE schemaname = 'public'")
    for table in ("nodes", "ways", "relations"):
        defs = [d for t, d in indexes if t == table]
        assert any("USING gin (tags)" in d for d in defs), (table, defs)
        assert any("USING gist (geom)" in d for d in defs), (table, defs)


# sql/speed.sql adds the token index and the name indexes the query API's speed
# work reads, per table, and can run again.

def apply_speed_sql(conn):
    with conn.cursor() as cur:
        cur.execute((ROOT / "sql" / "speed.sql").read_text())


def test_cap_speed_tokens_are_lower_case_and_split_the_lists(imported):
    apply_speed_sql(imported)
    tokens = rows(imported, "SELECT spot_tag_tokens('{\"cuisine\": \"Italian; Pizza\", \"a=b\": \"c\"}'::jsonb)")[0][0]
    sep = chr(1)
    assert sorted(tokens) == sorted([f"cuisine{sep}italian; pizza", f"cuisine{sep}italian", f"cuisine{sep}pizza", f"a=b{sep}c"])
    assert rows(imported, "SELECT spot_tag_tokens('{}'::jsonb)")[0][0] == []


def test_cap_speed_every_table_gets_its_indexes_and_a_second_run_changes_nothing(imported):
    apply_planet_sql(imported)
    apply_speed_sql(imported)
    first = rows(imported, "SELECT tablename, indexname FROM pg_indexes WHERE schemaname = 'public' ORDER BY 1, 2")
    apply_speed_sql(imported)
    assert rows(imported, "SELECT tablename, indexname FROM pg_indexes WHERE schemaname = 'public' ORDER BY 1, 2") == first
    for table in ("nodes", "ways", "relations"):
        names = {i for t, i in first if t == table}
        assert f"{table}_tag_tokens_gin" in names and f"{table}_trgm_name" in names and f"{table}_trgm_name_en" in names
        assert f"{table}_trgm_addr_street" in names
    # the view and the boundaries table are not indexed by it
    assert not any(t == "planet" for t, _ in first)


# The image's default command expands its settings: it imports $PBF_PATH into
# $PGDATABASE and runs sql/planet.sql; osm2pgsql's own arguments still work.

@pytest.fixture()
def empty_database(image):
    name = f"spot_import_test_{uuid.uuid4().hex[:8]}"
    admin = _connect("postgres")
    with admin.cursor() as cur:
        cur.execute(f'CREATE DATABASE "{name}"')
    db = _connect(name)
    with db.cursor() as cur:
        cur.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    yield name, db
    db.close()
    with admin.cursor() as cur:
        cur.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    admin.close()


def test_default_command_imports_and_creates_the_view(empty_database):
    name, db = empty_database
    for _ in range(2):  # a second import replaces the first, with the view in place
        result = docker_run(name, env={"PBF_PATH": "/osm/sample.osm"})
        assert result.returncode == 0, (result.stdout + result.stderr)[-3000:]
        counts = dict(rows(db, "SELECT primitive_type, count(*) FROM planet GROUP BY 1"))
        assert counts == {"node": 1, "way": 7, "relation": 4}


def test_osm2pgsql_arguments_still_work(image):
    out = subprocess.run(["docker", "run", "--rm", image, "--version"], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and "osm2pgsql version" in out.stdout + out.stderr


def test_image_has_no_password_and_ships_its_script(image):
    out = subprocess.run(["docker", "image", "inspect", image, "--format", "{{json .Config.Env}}"],
                         capture_output=True, text=True, timeout=60)
    assert "PGPASSWORD" not in out.stdout
    listing = subprocess.run(["docker", "run", "--rm", "--entrypoint", "ls", image, "/data", "/sql"],
                             capture_output=True, text=True, timeout=60)
    for name in ("filter.lua", "allowed_tags.txt", "planet.sql", "speed.sql"):
        assert name in listing.stdout
