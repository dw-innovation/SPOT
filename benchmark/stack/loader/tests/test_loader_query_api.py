"""The query API's own tests on the loader's output: the invented features of its test database
(`app/tests/pg_fixture.py`, FEATURES) are written as an OSM extract, loaded by the loader, and the
query API's whole suite runs on that database (QUERY_API_TEST_LOADED_DB) instead of the table it
fills itself. Needs LOADER_TEST_DB, the query API's checkout next to this repository, and uv."""
from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from xml.sax.saxutils import quoteattr

import pytest

from loader_helpers import LOADER, TEST_DB, drop_database, needs_db, new_database, query, run_loader

QUERY_API = LOADER.parents[2] / "kid2-spot-osm-query-api"
FIXTURE = QUERY_API / "app" / "tests" / "pg_fixture.py"
FIRST_VERTEX = 50_000_000   # ids of the untagged vertices, far from the features' own ids


def features() -> list[tuple]:
    spec = importlib.util.spec_from_file_location("query_api_pg_fixture", FIXTURE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.FEATURES


def coordinates(wkt: str) -> list[tuple[str, str]]:
    return re.findall(r"(-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)", wkt)


def to_osm(items: list[tuple]) -> str:
    """FEATURES as OSM XML: a POINT is a tagged node; a LINESTRING or POLYGON a tagged way over new
    untagged nodes (a polygon's way is closed: its last node is its first); sorted by id, as
    osm2pgsql wants its input."""
    nodes, ways, next_id = [], [], FIRST_VERTEX

    def tags(t: dict) -> str:
        return "".join(f"<tag k={quoteattr(k)} v={quoteattr(v)}/>" for k, v in t.items())

    for primitive, osm_id, t, wkt in items:
        points = coordinates(wkt)
        if primitive == "node":
            assert wkt.startswith("POINT"), wkt
            lon, lat = points[0]
            nodes.append((osm_id, f'<node id="{osm_id}" version="1" lat="{lat}" lon="{lon}">{tags(t)}</node>'))
            continue
        assert primitive == "way" and wkt.startswith(("LINESTRING", "POLYGON")), (primitive, wkt)
        refs = []
        closed = wkt.startswith("POLYGON")
        for lon, lat in (points[:-1] if closed else points):
            next_id += 1
            nodes.append((next_id, f'<node id="{next_id}" version="1" lat="{lat}" lon="{lon}"/>'))
            refs.append(next_id)
        if closed:
            refs.append(refs[0])
        ways.append((osm_id, f'<way id="{osm_id}" version="1">' + "".join(f'<nd ref="{r}"/>' for r in refs) + tags(t) + "</way>"))
    return '<?xml version="1.0" encoding="UTF-8"?>\n<osm version="0.6" generator="spot-loader-tests">\n' + \
        "\n".join(text for _, text in sorted(nodes) + sorted(ways)) + "\n</osm>\n"


def test_loader_query_api_features_as_osm_keep_ids_kinds_and_tags():
    if not FIXTURE.exists():
        pytest.skip("no checkout of kid2-spot-osm-query-api")
    text = to_osm(features())
    assert text.count("<way ") == sum(f[0] == "way" for f in features())
    assert '<tag k="height" v="8\'6&quot;"/>' in text


@needs_db
def test_loader_query_api_suite_passes_on_the_loaders_output():
    if not FIXTURE.exists():
        pytest.skip("no checkout of kid2-spot-osm-query-api")
    if not shutil.which("uv"):
        pytest.skip("uv is not installed")
    items = features()
    folder = Path(tempfile.mkdtemp(prefix="spot-loader-qa-"))
    name = new_database("spot_loader_qa")
    try:
        (folder / "features.osm").write_text(to_osm(items), encoding="utf-8")
        run_loader(name, ["/osm/features.osm"], data=folder)
        got = {(p, i): g for p, i, g in query(name, "SELECT primitive_type, node_id, GeometryType(geom) FROM planet")}
        want = {(p, i): w.split("(")[0] for p, i, _, w in items}
        assert got == want
        reqs = folder / "requirements.txt"
        reqs.write_text("".join(line + "\n" for line in (QUERY_API / "app" / "requirements.txt").read_text().splitlines()
                                if not line.startswith("psycopg2==")))
        cmd = ["uv", "run", "--no-project", "--python", "3.11", "--with", "pytest", "--with", "psycopg2-binary==2.9.7",
               "--with-requirements", str(reqs), "python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]
        env = {**os.environ, "QUERY_API_TEST_DB": TEST_DB, "QUERY_API_TEST_LOADED_DB": name,
               "PYTHONDONTWRITEBYTECODE": "1"}
        done = subprocess.run(cmd, cwd=QUERY_API / "app", capture_output=True, text=True, timeout=1500, env=env)
        tail = (done.stdout + done.stderr).strip().splitlines()[-15:]
        assert done.returncode == 0, "\n".join(tail)
        summary = tail[-1]
        assert "passed" in summary and "failed" not in summary and "error" not in summary, summary
    finally:
        drop_database(name)
        shutil.rmtree(folder, ignore_errors=True)
