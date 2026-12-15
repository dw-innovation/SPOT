"""sql/speed.sql indexes the road and line numbers of an object.

`spot_ref_tokens(tags)` holds ref, int_ref, nat_ref, reg_ref and official_ref, each item of a ";" list cleaned like a
name ("L 124" and "l-124" are "l124"); a GIN index per table answers the query API's whole-token test, and is stamped
and rebuilt like the other indexes. Invented data; no image needed.

    IMPORT_TEST_DB      libpq URL of a PostGIS server's `postgres` database (unset: skipped)
"""
from __future__ import annotations

import pytest

from tests.test_speed_sql_27a import ROOT, TEST_DB, db, run_speed  # noqa: F401  (db is a fixture)

pytestmark = pytest.mark.skipif(not TEST_DB, reason="IMPORT_TEST_DB is not set")


def tokens(conn, tags):
    cur = conn.cursor()
    cur.execute("SELECT spot_ref_tokens(%s::jsonb)", (tags,))
    return cur.fetchone()[0]


def test_the_numbers_of_every_ref_key_each_item_of_a_list_cleaned(db):
    run_speed(db)
    assert tokens(db, '{"ref": "L 124;L183", "int_ref": "E 40", "name": "Talweg"}') == ["e40", "l124", "l183"]
    assert tokens(db, '{"ref": "A-555", "nat_ref": "a 555"}') == ["a555"]
    assert tokens(db, '{"name": "Bus 106"}') is None          # a name is not a number


def test_the_index_is_used_and_stamped_and_rebuilt_when_the_body_changes(db):
    cur = db.cursor()
    cur.execute("UPDATE nodes SET tags = tags || jsonb_build_object('ref', 'L ' || node_id) WHERE node_id <= 3")
    run_speed(db)
    cur.execute("SELECT obj_description('nodes_ref_tokens_gin'::regclass, 'pg_class')")
    assert cur.fetchone()[0].startswith("spot_ref_tokens ")
    cur.execute("SET enable_seqscan = off")
    cur.execute("EXPLAIN SELECT count(*) FROM nodes WHERE spot_ref_tokens(tags) @> ARRAY['l2']")
    assert "nodes_ref_tokens_gin" in " ".join(row[0] for row in cur.fetchall())
    cur.execute("SELECT count(*) FROM nodes WHERE spot_ref_tokens(tags) @> ARRAY['l2']")
    assert cur.fetchone()[0] == 1                               # "l2" only, not "l20"..."l200" (no such ref)
    cur.execute("RESET enable_seqscan")
    source = (ROOT / "sql" / "speed.sql").read_text()
    changed = source.replace("AND c.token <> ''", "AND c.token <> '' AND c.token <> 'never'")
    assert changed != source
    db.notices.clear()
    cur.execute(changed)
    assert any("spot_ref_tokens(): rebuilding" in n for n in db.notices), db.notices
