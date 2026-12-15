"""A changed body of spot_tag_tokens() left the token index
stale and "=" silently lost rows. sql/speed.sql stamps the index with a fingerprint of the function's
source and rebuilds an index whose stamp is not the current one. Invented data; no image needed.

    IMPORT_TEST_DB      libpq URL of a PostGIS server's `postgres` database (unset: skipped)
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path
from urllib.parse import unquote, urlparse

import pytest

psycopg2 = pytest.importorskip("psycopg2")

ROOT = Path(__file__).resolve().parents[1]
TEST_DB = os.environ.get("IMPORT_TEST_DB")
pytestmark = pytest.mark.skipif(not TEST_DB, reason="IMPORT_TEST_DB is not set")

SEP = chr(1)
PIZZA = f"cuisine{SEP}pizza"


def connect(dbname):
    url = urlparse(TEST_DB)
    conn = psycopg2.connect(host=url.hostname or "127.0.0.1", port=url.port or 5432, user=unquote(url.username or "postgres"),
                            password=unquote(url.password or ""), dbname=dbname)
    conn.autocommit = True
    return conn


@pytest.fixture
def db():
    name = f"spot_speed_test_{uuid.uuid4().hex[:8]}"
    admin = connect("postgres")
    admin.cursor().execute(f'CREATE DATABASE "{name}"')
    conn = connect(name)
    cur = conn.cursor()
    cur.execute("CREATE TABLE nodes (node_id bigint, tags jsonb)")
    cur.execute("INSERT INTO nodes SELECT i, jsonb_build_object('cuisine', 'Pizza;Italian', 'name', 'n' || i) "
                "FROM generate_series(1, 200) i")
    yield conn
    conn.close()
    admin.cursor().execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    admin.close()


def run_speed(conn):
    notices = []
    conn.notices.clear()
    conn.cursor().execute((ROOT / "sql" / "speed.sql").read_text())
    notices.extend(conn.notices)
    return notices


def count(conn, index_scan: bool):
    cur = conn.cursor()
    cur.execute(f"SET enable_seqscan = {'off' if index_scan else 'on'}")
    cur.execute(f"SET enable_bitmapscan = {'on' if index_scan else 'off'}")
    cur.execute("SELECT count(*) FROM nodes WHERE spot_tag_tokens(tags) @> ARRAY[%s]", (PIZZA,))
    n = cur.fetchone()[0]
    cur.execute("RESET enable_seqscan")
    cur.execute("RESET enable_bitmapscan")
    return n


def stamp(conn):
    cur = conn.cursor()
    cur.execute("SELECT obj_description('nodes_tag_tokens_gin'::regclass, 'pg_class')")
    return cur.fetchone()[0]


def test_a_second_run_does_not_rebuild_a_current_index(db):
    run_speed(db)
    assert stamp(db).startswith("spot_tag_tokens ") and count(db, True) == count(db, False) == 200
    oid = db.cursor()
    oid.execute("SELECT relfilenode FROM pg_class WHERE relname = 'nodes_tag_tokens_gin'")
    before = oid.fetchone()[0]
    assert not any("rebuilding" in n for n in run_speed(db))
    oid.execute("SELECT relfilenode FROM pg_class WHERE relname = 'nodes_tag_tokens_gin'")
    assert oid.fetchone()[0] == before


def test_an_index_built_by_another_body_is_rebuilt_not_left_stale(db):
    cur = db.cursor()
    # an index made by an older version of the function (no splitting of ";" lists), without a stamp
    cur.execute("""CREATE FUNCTION spot_tag_tokens(tags jsonb) RETURNS text[] LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
        SELECT COALESCE(array_agg(DISTINCT t.key || chr(1) || lower(t.value)), ARRAY[]::text[]) FROM jsonb_each_text(tags) t $$""")
    cur.execute("CREATE INDEX nodes_tag_tokens_gin ON nodes USING gin (spot_tag_tokens(tags))")
    assert count(db, True) == 0 and count(db, False) == 0   # the old function has no `cuisine=pizza` token
    # the new source replaces the function; the old index would now answer 0 rows against 200
    notices = run_speed(db)
    assert any("rebuilding" in n for n in notices), notices
    assert count(db, True) == 200 and count(db, False) == 200


def test_a_new_version_of_the_file_with_another_function_body_rebuilds_the_index(db):
    run_speed(db)
    source = (ROOT / "sql" / "speed.sql").read_text()
    changed = source.replace("THEN ARRAY[lower(t.value)] ||", "THEN ARRAY[lower(t.value), 'extra' || chr(1) || 'token'] ||")
    assert changed != source
    cur = db.cursor()
    cur.execute(changed)                          # the next release of speed.sql: the body changed
    assert any("rebuilding" in n for n in db.notices), db.notices
    for scan in (True, False):
        cur.execute(f"SET enable_seqscan = {'off' if scan else 'on'}")
        cur.execute("SELECT count(*) FROM nodes WHERE spot_tag_tokens(tags) @> ARRAY[%s]", (f"cuisine{SEP}extra{SEP}token",))
        assert cur.fetchone()[0] == 200, scan     # the index finds what the new body says, as a scan does
