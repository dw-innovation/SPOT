# /// script
# requires-python = ">=3.10"
# dependencies = ["psycopg2-binary==2.9.10"]
# ///
"""Check a database against the SPOT data contract, and compare two databases.

    uv run stack/loader/spotdb.py check <db> [--view planet] [--full]
    uv run stack/loader/spotdb.py diff <db A> <db B> [--view planet] [--view-b planet] [--sample 300]
                                       [--no-keys] [--json out.json]

<db> is a libpq URL (postgresql://user:password@host:port/name) or, for the benchmark's stack, just
the database's name (osm_full, osm_prod: postgresql://postgres:lodestar@127.0.0.1:55433/<name>).

`check` reads what the SPOT query API reads (README.md, "The contract"): the table or view named by
its TABLE_VIEW, the columns node_id, primitive_type, tags (jsonb) and geom (EPSG:4326), the kinds of
geometry per primitive type, and the indexes the query API and sql/speed.sql expect. Exit 1 when a
required part is missing; a recommended one only warns.

`diff` compares two databases that hold the same extracts, e.g. ours and another importer's: rows
per primitive type and geometry type, the database's size, how often each key is used (--no-keys:
not counted, a full read of both tables), and a fixed sample of objects of each primitive type (the
same ids every run: ORDER BY md5) looked up in the other database, both ways: missing, tags equal,
tags that differ (which keys), geometry kind that differs. Nothing is written to either database.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from urllib.parse import urlparse

import psycopg2
import psycopg2.extras
from psycopg2 import sql

STACK = "postgresql://postgres:lodestar@127.0.0.1:55433/{}"
PRIMITIVES = ("node", "way", "relation")
# The geometry kinds each primitive type may have (the contract; any importer).
KINDS = {
    "node": {"POINT"},
    "way": {"LINESTRING", "POLYGON"},
    "relation": {"POINT", "LINESTRING", "POLYGON", "MULTIPOINT", "MULTILINESTRING", "MULTIPOLYGON",
                 "GEOMETRYCOLLECTION"},
}
INTEGER_TYPES = {"bigint", "integer"}
TEXT_TYPES = {"text", "character varying", "character"}


def url(db: str) -> str:
    return db if "://" in db or "=" in db else STACK.format(db)


def label(db: str) -> str:
    if "://" not in db:
        return db
    u = urlparse(db)
    return f"{u.hostname}:{u.port or 5432}/{u.path.lstrip('/')}"


def connect(db: str):
    conn = psycopg2.connect(url(db), connect_timeout=10)
    conn.set_session(readonly=True, autocommit=True)
    return conn


def rows(conn, query, params=None) -> list[dict]:
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(query, params)
        return [dict(r) for r in cur.fetchall()]


def base_tables(conn, view: str) -> list[str]:
    """The tables behind `view` (itself when it is a table), as the query API's TAG_TOKENS check reads them."""
    return [r["t"] for r in rows(conn, """
        SELECT c.relname AS t FROM pg_class c WHERE c.oid = to_regclass(%(v)s) AND c.relkind IN ('r', 'p')
        UNION
        SELECT base.relname FROM pg_rewrite r
        JOIN pg_depend d ON d.objid = r.oid AND d.classid = 'pg_rewrite'::regclass
        JOIN pg_class base ON base.oid = d.refobjid AND base.relkind IN ('r', 'p')
        WHERE r.ev_class = to_regclass(%(v)s) AND d.refobjid <> r.ev_class
        ORDER BY 1""", {"v": view})]


def indexes(conn, table: str) -> list[str]:
    return [r["d"] for r in rows(conn, "SELECT indexdef AS d FROM pg_indexes WHERE schemaname = 'public' "
                                       "AND tablename = %s", (table,))]


def check(db: str, view: str = "planet", full: bool = False) -> list[tuple[str, str]]:
    """(level, text) per point of the contract; level ok, warn (recommended) or fail (required)."""
    out: list[tuple[str, str]] = []
    conn = connect(db)
    try:
        kind = rows(conn, "SELECT relkind FROM pg_class WHERE oid = to_regclass(%s)", (view,))
        if not kind:
            return [("fail", f"no table or view {view!r} (the query API's TABLE_VIEW)")]
        out.append(("ok", f"{view} is a {dict(r='table', v='view', m='materialized view', p='partitioned table').get(kind[0]['relkind'], kind[0]['relkind'])}"))
        cols = {r["name"]: r["type"] for r in rows(conn, """
            SELECT a.attname AS name, format_type(a.atttypid, NULL) AS type FROM pg_attribute a
            WHERE a.attrelid = to_regclass(%s) AND a.attnum > 0 AND NOT a.attisdropped""", (view,))}
        wanted = {"node_id": INTEGER_TYPES, "primitive_type": TEXT_TYPES, "tags": {"jsonb"}, "geom": {"geometry"}}
        for name, types in wanted.items():
            if name not in cols:
                out.append(("fail", f"column {name} is missing"))
            elif cols[name] not in types:
                out.append(("fail", f"column {name} is {cols[name]}, not {' or '.join(sorted(types))}"))
            else:
                out.append(("ok", f"column {name} {cols[name]}"))
        if any(level == "fail" for level, _ in out):
            return out
        q = sql.Identifier(view)
        srids = rows(conn, sql.SQL("SELECT DISTINCT ST_SRID(geom) AS s FROM (SELECT geom FROM {} LIMIT 10000) g").format(q))
        bad_srid = sorted(r["s"] for r in srids if r["s"] != 4326)
        out.append(("fail", f"geometries with SRID {bad_srid} (want 4326)") if bad_srid else ("ok", "SRID 4326"))
        per = rows(conn, sql.SQL("SELECT primitive_type AS p, GeometryType(geom) AS g, count(*) AS n FROM {} "
                                 "GROUP BY 1, 2 ORDER BY 1, 2").format(q))
        unknown = [r for r in per if r["p"] not in KINDS]
        wrong = [r for r in per if r["p"] in KINDS and r["g"] not in KINDS[r["p"]]]
        if unknown:
            out.append(("fail", "primitive_type values not node, way, relation: " +
                        ", ".join(f"{r['p']!r} ({r['n']:,})" for r in unknown)))
        if wrong:
            out.append(("fail", "geometry kinds the contract does not allow: " +
                        ", ".join(f"{r['p']} {r['g']} ({r['n']:,})" for r in wrong)))
        total = sum(r["n"] for r in per)
        out.append(("ok", f"{total:,} rows: " + ", ".join(f"{r['p']} {r['g']} {r['n']:,}" for r in per)))
        missing = [p for p in PRIMITIVES if not any(r["p"] == p for r in per)]
        if missing:
            out.append(("warn", f"no rows of {', '.join(missing)}"))
        nulls = rows(conn, sql.SQL("SELECT count(*) FILTER (WHERE tags IS NULL) AS t, count(*) FILTER (WHERE geom IS NULL) AS g, "
                                   "count(*) FILTER (WHERE node_id IS NULL OR primitive_type IS NULL) AS i, "
                                   "count(*) FILTER (WHERE jsonb_typeof(tags) <> 'object') AS o FROM {}").format(q))[0]
        for key, what in (("t", "tags"), ("g", "geom"), ("i", "node_id or primitive_type")):
            if nulls[key]:
                out.append(("fail", f"{nulls[key]:,} rows without {what}"))
        if nulls["o"]:
            out.append(("fail", f"{nulls['o']:,} rows whose tags are not a JSON object"))
        not_text = rows(conn, sql.SQL("SELECT count(*) AS n FROM (SELECT tags FROM {} LIMIT 100000) s, jsonb_each(s.tags) e "
                                      "WHERE jsonb_typeof(e.value) <> 'string'").format(q))[0]["n"]
        if not_text:
            out.append(("fail", f"{not_text:,} tag values (in the first 100,000 rows) are not strings"))
        if full:
            dup = rows(conn, sql.SQL("SELECT count(*) AS n FROM (SELECT 1 FROM {} GROUP BY primitive_type, node_id "
                                     "HAVING count(*) > 1) d").format(q))[0]["n"]
            out.append(("fail", f"{dup:,} objects have more than one row") if dup else ("ok", "one row per object"))
        tables = base_tables(conn, view)
        if not tables:
            out.append(("warn", f"no table behind {view}: indexes not checked"))
        for table in tables:
            defs = indexes(conn, table)
            has = lambda needle: any(needle in d for d in defs)   # noqa: E731
            out.append(("ok", f"{table}: GiST on geom") if has("USING gist (geom)") else
                       ("fail", f"{table}: no GiST index on geom (every query reads the area through it)"))
            out.append(("ok", f"{table}: GIN on tags") if has("USING gin (tags)") else
                       ("warn", f"{table}: no GIN index on tags (\"has the key\" scans the table)"))
            out.append(("ok", f"{table}: token index for \"=\" (sql/speed.sql)") if has("spot_tag_tokens(tags)") else
                       ("warn", f"{table}: no token index (run sql/speed.sql; the query API then reads \"=\" without it)"))
            trgm = sum("gin_trgm_ops" in d for d in defs)
            out.append(("ok", f"{table}: {trgm} trigram indexes for \"~\"") if trgm >= 8 else
                       ("warn", f"{table}: {trgm} of 8 trigram indexes for \"~\" (run sql/speed.sql)"))
            out.append(("ok", f"{table}: names index (spot_name_text, every name key)") if has("spot_name_text(tags)") else
                       ("warn", f"{table}: no names index (run sql/speed.sql; the query API then reads the key name alone)"))
        stamp = rows(conn, "SELECT key, value FROM spot_loader") if rows(
            conn, "SELECT to_regclass('public.spot_loader') IS NOT NULL AS x")[0]["x"] else []
        if stamp:
            s = {r["key"]: r["value"] for r in stamp}
            out.append(("ok", f"loaded by the SPOT loader {s.get('loader_version')} ({s.get('osm2pgsql')}, "
                              f"{s.get('seconds')} s, {s.get('finished')})"))
    finally:
        conn.close()
    return out


# ---------------------------------------------------------------------------------------- diff

def kinds(conn, view: str) -> dict[tuple[str, str], int]:
    return {(r["p"], r["g"]): r["n"] for r in rows(conn, sql.SQL(
        "SELECT primitive_type AS p, GeometryType(geom) AS g, count(*) AS n FROM {} GROUP BY 1, 2").format(sql.Identifier(view)))}


def key_counts(conn, view: str) -> Counter:
    return Counter({r["k"]: r["n"] for r in rows(conn, sql.SQL(
        "SELECT k, count(*) AS n FROM {}, jsonb_object_keys(tags) k GROUP BY k").format(sql.Identifier(view)))})


def sample(conn, view: str, primitive: str, n: int) -> list[dict]:
    return rows(conn, sql.SQL("SELECT node_id AS id, tags, GeometryType(geom) AS g FROM {} WHERE primitive_type = %s "
                              "ORDER BY md5(primitive_type || node_id::text) LIMIT %s").format(sql.Identifier(view)),
                (primitive, n))


def lookup(conn, view: str, primitive: str, ids: list[int]) -> dict[int, dict]:
    if not ids:
        return {}
    got = rows(conn, sql.SQL("SELECT node_id AS id, tags, GeometryType(geom) AS g FROM {} WHERE primitive_type = %s "
                             "AND node_id = ANY(%s)").format(sql.Identifier(view)), (primitive, ids))
    out: dict[int, dict] = {}
    for r in got:   # an importer that writes an object twice: keep the first, count it
        if r["id"] in out:
            out[r["id"]]["twice"] = True
        else:
            out[r["id"]] = r
    return out


def compare_sample(src: list[dict], other: dict[int, dict]) -> dict:
    """What happened to each sampled object of one database in the other."""
    res = {"sampled": len(src), "missing": [], "equal": 0, "tags_differ": [], "kind_differs": [], "twice": 0}
    only_here, only_there, values = Counter(), Counter(), Counter()
    for row in src:
        hit = other.get(row["id"])
        if hit is None:
            res["missing"].append(row["id"])
            continue
        res["twice"] += bool(hit.get("twice"))
        a, b = row["tags"] or {}, hit["tags"] or {}
        if row["g"] != hit["g"]:
            res["kind_differs"].append(f"{row['id']} {row['g']} -> {hit['g']}")
        if a == b:
            res["equal"] += 1
            continue
        res["tags_differ"].append(row["id"])
        only_here.update(k for k in a if k not in b)
        only_there.update(k for k in b if k not in a)
        values.update(k for k in a if k in b and a[k] != b[k])
    res["keys_only_here"] = only_here.most_common(15)
    res["keys_only_there"] = only_there.most_common(15)
    res["values_differ"] = values.most_common(15)
    return res


def diff(db_a: str, db_b: str, view_a: str = "planet", view_b: str = "planet", n: int = 300, keys: bool = True) -> dict:
    a, b = connect(db_a), connect(db_b)
    try:
        report = {"a": label(db_a), "b": label(db_b), "view_a": view_a, "view_b": view_b}
        ka, kb = kinds(a, view_a), kinds(b, view_b)
        report["kinds"] = [{"primitive": p, "geometry": g, "a": ka.get((p, g), 0), "b": kb.get((p, g), 0)}
                           for p, g in sorted(set(ka) | set(kb))]
        report["rows"] = {"a": sum(ka.values()), "b": sum(kb.values())}
        report["size"] = {side: rows(c, "SELECT pg_database_size(current_database()) AS s")[0]["s"]
                          for side, c in (("a", a), ("b", b))}
        if keys:
            ca, cb = key_counts(a, view_a), key_counts(b, view_b)
            report["keys"] = {"a": len(ca), "b": len(cb),
                              "only_a": sorted(((k, ca[k]) for k in ca if k not in cb), key=lambda x: -x[1])[:30],
                              "only_b": sorted(((k, cb[k]) for k in cb if k not in ca), key=lambda x: -x[1])[:30],
                              "count_differs": sorted(((k, ca[k], cb[k]) for k in ca if k in cb and ca[k] != cb[k]),
                                                      key=lambda x: -abs(x[1] - x[2]))[:30]}
        report["sample"] = {}
        for p in PRIMITIVES:
            sa, sb = sample(a, view_a, p, n), sample(b, view_b, p, n)
            report["sample"][p] = {
                "a_in_b": compare_sample(sa, lookup(b, view_b, p, [r["id"] for r in sa])),
                "b_in_a": compare_sample(sb, lookup(a, view_a, p, [r["id"] for r in sb])),
            }
    finally:
        a.close()
        b.close()
    return report


def mb(n: int) -> str:
    return f"{n / 1048576:,.0f} MB"


def print_diff(r: dict) -> None:
    print(f"A = {r['a']} ({r['view_a']}), B = {r['b']} ({r['view_b']})")
    print(f"rows: A {r['rows']['a']:,}, B {r['rows']['b']:,} ({r['rows']['b'] - r['rows']['a']:+,}); "
          f"database size: A {mb(r['size']['a'])}, B {mb(r['size']['b'])}")
    print(f"  {'primitive':9s} {'geometry':19s} {'A':>11s} {'B':>11s} {'B - A':>10s}")
    for k in r["kinds"]:
        print(f"  {k['primitive']:9s} {k['geometry']:19s} {k['a']:>11,} {k['b']:>11,} {k['b'] - k['a']:>+10,}")
    if "keys" in r:
        k = r["keys"]
        print(f"keys: A {k['a']:,} distinct, B {k['b']:,}")
        if k["only_a"]:
            print("  only in A: " + ", ".join(f"{key} ({n:,})" for key, n in k["only_a"][:12]))
        if k["only_b"]:
            print("  only in B: " + ", ".join(f"{key} ({n:,})" for key, n in k["only_b"][:12]))
        if k["count_differs"]:
            print("  used differently often: " + ", ".join(f"{key} {x:,} -> {y:,}" for key, x, y in k["count_differs"][:12]))
    for p, both in r["sample"].items():
        for way, s in (("A in B", both["a_in_b"]), ("B in A", both["b_in_a"])):
            line = (f"sample {p:8s} {way}: {s['sampled']} sampled, {s['equal']} equal, {len(s['missing'])} missing, "
                    f"{len(s['tags_differ'])} with other tags, {len(s['kind_differs'])} of another geometry kind")
            if s["twice"]:
                line += f", {s['twice']} twice in the other"
            print(line)
            if s["missing"]:
                print(f"    missing: {', '.join(map(str, s['missing'][:8]))}")
            if s["keys_only_here"]:
                print("    keys left out: " + ", ".join(f"{key} ({n})" for key, n in s["keys_only_here"][:8]))
            if s["keys_only_there"]:
                print("    keys added: " + ", ".join(f"{key} ({n})" for key, n in s["keys_only_there"][:8]))
            if s["values_differ"]:
                print("    values differ: " + ", ".join(f"{key} ({n})" for key, n in s["values_differ"][:8]))
            if s["kind_differs"]:
                print(f"    geometry: {'; '.join(s['kind_differs'][:5])}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="check one database against the contract")
    c.add_argument("db")
    c.add_argument("--view", default="planet", help="the query API's TABLE_VIEW (default planet)")
    c.add_argument("--full", action="store_true", help="also check one row per object (reads the whole table)")
    d = sub.add_parser("diff", help="compare two databases")
    d.add_argument("a")
    d.add_argument("b")
    d.add_argument("--view", default="planet")
    d.add_argument("--view-b", default=None, help="B's TABLE_VIEW (default: --view)")
    d.add_argument("--sample", type=int, default=300, help="objects per primitive type and side (default 300)")
    d.add_argument("--no-keys", action="store_true", help="do not count the keys (a full read of both tables)")
    d.add_argument("--json", help="also write the report as JSON")
    args = parser.parse_args(argv)
    if args.cmd == "check":
        result = check(args.db, args.view, args.full)
        for level, text in result:
            print(f"{level:4s} {text}")
        failed = sum(level == "fail" for level, _ in result)
        print(f"{label(args.db)}: " + (f"{failed} required part(s) missing" if failed else "meets the contract"))
        return 1 if failed else 0
    report = diff(args.a, args.b, args.view, args.view_b or args.view, args.sample, keys=not args.no_keys)
    print_diff(report)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=1, ensure_ascii=False, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
