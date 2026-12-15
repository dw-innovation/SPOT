"""Layer 1, the data: what the imports wrote into PostGIS, checked against pinned figures and against
the extracts themselves.

The extracts are pinned by checksum (`e2e/osm.sha256`) and imported by fixed code (`osm_prod`: the
import repository's `data/filter.lua` and its 47 keys; `osm_full`: the benchmark's loader,
`stack/loader`, the whole OSM data), so the row counts are fixed too: a different count means the import changed (on purpose:
update PINNED with the reason; by accident: a bug). A fixed sample of rows (the same ids every run)
is read again in the .osm.pbf files: tags, positions, open and closed ways, relation types.
"""

from __future__ import annotations

import hashlib
import os
from functools import lru_cache
from pathlib import Path

from ..config import REPO
from . import CaseSkipped, case, check

# Rows per primitive type and geometry type after `e2e/stack.sh import` (osm_prod: sessions 2 and 13,
# measured again in 18e; osm_full: the loader, session 25), for the extracts of e2e/osm.sha256.
PINNED = {
    "osm_full": {("node", "POINT"): 1_025_182, ("way", "LINESTRING"): 973_051, ("way", "POLYGON"): 2_951_133,
                 ("relation", "LINESTRING"): 545, ("relation", "MULTILINESTRING"): 9_410,
                 ("relation", "MULTIPOLYGON"): 832, ("relation", "POLYGON"): 10_961,
                 ("relation", "GEOMETRYCOLLECTION"): 20_136},
    "osm_prod": {("node", "POINT"): 914_859, ("way", "LINESTRING"): 954_632, ("way", "POLYGON"): 2_930_204,
                 ("relation", "LINESTRING"): 195, ("relation", "MULTILINESTRING"): 7_503,
                 ("relation", "MULTIPOLYGON"): 830, ("relation", "POLYGON"): 10_744},
}
PINNED_BOUNDARIES = {"osm_prod": 2_463}
SAMPLE = 30          # rows per primitive type and database
POLYGONS = {"POLYGON", "MULTIPOLYGON"}
LINES = {"LINESTRING", "MULTILINESTRING"}


def chosen() -> dict[str, str]:
    """BENCH_DATA_DBS="db:kind,..." checks other databases (kind osm_prod or osm_full: which import's
    rules apply), e.g. an extract imported by older code to see a case fail before its fix."""
    out = {}
    for item in filter(None, (os.getenv("BENCH_DATA_DBS") or "").split(",")):
        db, _, kind = item.strip().partition(":")
        out[db] = kind or "osm_prod"
    return out


def kind(db: str) -> str:
    return chosen().get(db, db)


def present(ctx) -> list[str]:
    if "dbs" not in ctx.cache:
        ctx.cache["dbs"] = list(chosen()) or [db for db in ctx.databases() if db in PINNED]
    if not ctx.cache["dbs"]:
        raise CaseSkipped("neither osm_full nor osm_prod is imported (e2e/stack.sh import)")
    return ctx.cache["dbs"]


LOADER = REPO / "stack" / "loader"


@lru_cache(maxsize=1)
def loader_version() -> str:
    """The loader's version as load.sh stamps it: a hash of the files it runs, the SQL without its comment lines."""
    sql = (LOADER / "sql" / "speed.sql").read_bytes().splitlines(keepends=True)
    files = b"".join((LOADER / f).read_bytes() for f in ("load.sh", "spot_loader.lua"))
    return hashlib.sha256(files + b"".join(ln for ln in sql if not ln.lstrip().startswith(b"--"))).hexdigest()[:16]


def prod_allowed(ctx) -> set[str] | None:
    path = Path(ctx.e2e.root) / "SPOT-osm2pgsql-docker" / "data" / "allowed_tags.txt"
    if not path.exists():
        return None
    keys = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            keys.add(line)
    return keys


def counts(ctx, db: str) -> dict:
    rows = ctx.sql("SELECT primitive_type, GeometryType(geom) AS g, count(*) AS n FROM planet GROUP BY 1, 2", db=db)
    return {(r["primitive_type"], r["g"]): r["n"] for r in rows}


@case("data-row-counts", layer=1, target="data", needs=("db",))
def _(ctx):
    """Rows per primitive and geometry type equal the pinned figures of the frozen extracts."""
    notes = []
    for db in present(ctx):
        got = counts(ctx, db)
        ctx.cache[f"counts:{db}"] = got
        if db not in PINNED:
            notes.append(f"{db} {sum(got.values()):,} rows (not pinned)")
            continue
        wrong = {k: (got.get(k, 0), v) for k, v in PINNED[db].items() if got.get(k, 0) != v}
        extra = {k: n for k, n in got.items() if k not in PINNED[db]}
        check(not wrong and not extra, f"{db}: " + "; ".join(
            [f"{t} {g} {n:,} (pinned {p:,})" for (t, g), (n, p) in wrong.items()] +
            [f"{t} {g} {n:,} (not pinned)" for (t, g), n in extra.items()]))
        if db in PINNED_BOUNDARIES:
            n = ctx.sql("SELECT count(*) AS n FROM boundaries", db=db)[0]["n"]
            check(n == PINNED_BOUNDARIES[db], f"{db}: boundaries {n:,} (pinned {PINNED_BOUNDARIES[db]:,})")
        notes.append(f"{db} {sum(got.values()):,} rows")
    if all(db not in PINNED for db in present(ctx)):
        raise CaseSkipped("no pinned database among " + ", ".join(present(ctx)) + ": " + "; ".join(notes))
    return "; ".join(notes)


def sample(ctx, db: str) -> dict[str, list[dict]]:
    key = f"sample:{db}"
    if key not in ctx.cache:
        order = "ORDER BY md5(primitive_type || node_id::text) LIMIT %d" % SAMPLE
        ctx.cache[key] = {
            "node": ctx.sql("SELECT node_id AS id, tags, ST_X(geom) AS lon, ST_Y(geom) AS lat FROM planet "
                            f"WHERE primitive_type = 'node' {order}", db=db),
            "way": ctx.sql("SELECT node_id AS id, tags, GeometryType(geom) AS g, CASE WHEN GeometryType(geom) = "
                           "'POLYGON' THEN ST_NPoints(ST_ExteriorRing(geom)) ELSE ST_NPoints(geom) END AS points "
                           f"FROM planet WHERE primitive_type = 'way' {order}", db=db),
            "relation": ctx.sql("SELECT node_id AS id, tags, GeometryType(geom) AS g FROM planet "
                                f"WHERE primitive_type = 'relation' {order}", db=db),
        }
    return ctx.cache[key]


def tag_problems(db: str, stored: dict, original: dict, allowed: set[str] | None) -> list[str]:
    """What is wrong with a row's stored tags against the extract's: a value changed or invented, or
    a key left out that the import keeps (osm_full keeps every key; osm_prod keeps its allowed keys)."""
    problems = [f"{k}={v!r} (extract: {original.get(k)!r})" for k, v in stored.items() if original.get(k) != v]
    for k in original:
        if k in stored:
            continue
        if kind(db) == "osm_full":
            problems.append(f"{k} left out")
        if kind(db) == "osm_prod" and allowed is not None and k in allowed:
            problems.append(f"{k} left out (an allowed key)")
    return problems


def row_problems(db: str, kind_: str, row: dict, original: dict | None, allowed) -> list[str]:
    if original is None:
        return ["not in the extracts"]
    problems = tag_problems(db, row["tags"] or {}, original["tags"], allowed)
    if kind_ == "node":
        if abs(row["lon"] - original["lon"]) > 1e-7 or abs(row["lat"] - original["lat"]) > 1e-7:
            problems.append(f"at {row['lon']},{row['lat']} (extract {original['lon']},{original['lat']})")
    elif kind_ == "way":
        if not original["closed"] and row["g"] not in LINES:
            problems.append(f"an open way stored as {row['g']}")
        if row["g"] in POLYGONS and not original["closed"]:
            problems.append("a polygon from a way that is not closed")
        if row["points"] != original["refs"]:
            problems.append(f"{row['points']} points for {original['refs']} nodes")
    else:
        rtype = original["tags"].get("type")
        expected = POLYGONS if rtype in ("multipolygon", "boundary") else LINES if rtype in ("route", "waterway") else set()
        if kind(db) == "osm_full":   # the loader: any other type, and a failed polygon or line, keeps its members
            expected = expected | {"GEOMETRYCOLLECTION"}
        if row["g"] not in expected:
            problems.append(f"type={rtype} stored as {row['g']}")
    return problems


@case("data-sample-against-extracts", layer=1, target="data", needs=("db", "pbf"))
def _(ctx):
    """A fixed sample of rows (30 nodes, ways and relations per database) equals the extracts."""
    dbs = present(ctx)
    wanted = {"node": set(), "way": set(), "relation": set()}
    for db in dbs:
        for kind, rows in sample(ctx, db).items():
            wanted[kind].update(r["id"] for r in rows)
    originals = ctx.pbf({k: sorted(v) for k, v in wanted.items()})
    allowed = prod_allowed(ctx)
    bad, checked = [], 0
    for db in dbs:
        for kind, rows in sample(ctx, db).items():
            for row in rows:
                checked += 1
                problems = row_problems(db, kind, row, originals.get(f"{kind}/{row['id']}"), allowed)
                if problems:
                    bad.append(f"{db} {kind}/{row['id']}: {', '.join(problems[:3])}")
    check(not bad, f"{len(bad)} of {checked} rows differ from the extracts: " + "; ".join(bad[:4]))
    return f"{checked} rows read again in the extracts, all equal"


@case("data-loader-contract", layer=1, target="data", bugs=("Loader-contract",), needs=("db",))
def _(ctx):
    """osm_full is the loader's output of its current files: the stamp, the contract's columns, and the
    indexes the query API and sql/speed.sql expect (stack/loader/README.md)."""
    notes = [loader_contract(ctx, db) for db in full_dbs(ctx)]
    return "; ".join(notes)


def full_dbs(ctx) -> list[str]:
    dbs = [db for db in present(ctx) if kind(db) == "osm_full"]
    if not dbs:
        raise CaseSkipped("osm_full is not imported")
    return dbs


def loader_contract(ctx, db: str) -> str:
    stamp = {r["key"]: r["value"] for r in ctx.sql(
        "SELECT key, value FROM spot_loader", db=db)} if ctx.sql(
        "SELECT to_regclass('public.spot_loader') IS NOT NULL AS x", db=db)[0]["x"] else {}
    check(stamp, f"{db} has no loader stamp (not loaded by stack/loader: e2e/stack.sh import full)")
    check(stamp.get("loader_version") == loader_version(),
          f"{db} was loaded by loader {stamp.get('loader_version')}, the files are {loader_version()} "
          "(e2e/stack.sh import full loads it again)")
    cols = {r["c"]: r["t"] for r in ctx.sql("SELECT column_name AS c, udt_name AS t FROM information_schema.columns "
                                            "WHERE table_schema = 'public' AND table_name = 'planet'", db=db)}
    want = {"node_id": "int8", "primitive_type": "text", "tags": "jsonb", "geom": "geometry"}
    check(all(cols.get(c) == t for c, t in want.items()), f"{db}: planet's columns {cols}")
    defs = " ".join(r["d"] for r in ctx.sql("SELECT indexdef AS d FROM pg_indexes WHERE tablename = 'planet'", db=db))
    for needle in ("USING gist (geom)", "USING gin (tags)", "spot_tag_tokens(tags)"):
        check(needle in defs, f"{db}: no index {needle}")
    check(defs.count("gin_trgm_ops") >= 7, f"{db}: {defs.count('gin_trgm_ops')} trigram indexes")
    return f"{db}: loader {stamp['loader_version']}, {stamp.get('osm2pgsql')}, {stamp.get('seconds')} s; contract met"


@case("data-loader-whole-data", layer=1, target="data", bugs=("Loader-all-tags", "Loader-kinds"), needs=("db",))
def _(ctx):
    """osm_full holds the whole data: metadata keys kept, objects with metadata keys only, every relation
    type (others as collections of their members), route relations with route and ref, the members."""
    return "; ".join(whole_data(ctx, db) for db in full_dbs(ctx))


def whole_data(ctx, db: str) -> str:
    one = lambda q: ctx.sql(q, db=db)[0]["n"]   # noqa: E731
    meta = one("SELECT count(*) AS n FROM (SELECT 1 FROM planet WHERE tags ? 'created_by' OR tags ? 'source' LIMIT 1000) s")
    check(meta >= 1000, f"{db}: only {meta} rows keep created_by or source")
    other = one("SELECT count(*) AS n FROM (SELECT 1 FROM planet WHERE primitive_type = 'relation' AND "
                "GeometryType(geom) = 'GEOMETRYCOLLECTION' AND tags->>'type' = 'restriction' LIMIT 100) s")
    check(other >= 100, f"{db}: only {other} turn restrictions (other relation types are left out)")
    routes = one("SELECT count(*) AS n FROM (SELECT 1 FROM planet WHERE primitive_type = 'relation' AND "
                 "tags->>'route' = 'bus' AND tags ? 'ref' LIMIT 100) s")
    check(routes >= 100, f"{db}: only {routes} bus routes with route=bus and a ref")
    members = one("SELECT count(*) AS n FROM (SELECT 1 FROM planet_members LIMIT 1000) s") if ctx.sql(
        "SELECT to_regclass('public.planet_members') IS NOT NULL AS x", db=db)[0]["x"] else 0
    check(members >= 1000, f"{db}: {members} relation members")
    return f"{db}: metadata keys, turn restrictions, bus routes by ref and the relation members are there"


@case("data-lines-present", layer=1, target="data", bugs=("INF4",), needs=("db",))
def _(ctx):
    """Open ways are lines: every database has line ways, highways among them (INF4: all were polygons)."""
    notes = []
    for db in present(ctx):
        got = ctx.cache.get(f"counts:{db}") or counts(ctx, db)
        lines = got.get(("way", "LINESTRING"), 0)
        check(lines > 0, f"{db}: no way is a line")
        roads = ctx.sql("SELECT count(*) AS n FROM (SELECT 1 FROM planet WHERE primitive_type = 'way' AND "
                        "tags ? 'highway' AND GeometryType(geom) = 'LINESTRING' LIMIT 1000) s", db=db)[0]["n"]
        check(roads >= 1000, f"{db}: only {roads} highways are lines")
        notes.append(f"{db} {lines:,} line ways")
    return "; ".join(notes)


@case("data-closed-ways-without-area-tags-are-lines", layer=1, target="data", bugs=("QA8",), needs=("db",))
def _(ctx):
    """A closed way is an area only when its tags say so: closed footways and fences stay lines (QA8)."""
    notes = []
    for db in present(ctx):
        n = ctx.sql("SELECT count(*) AS n FROM (SELECT 1 FROM planet WHERE primitive_type = 'way' AND "
                    "GeometryType(geom) = 'LINESTRING' AND ST_IsClosed(geom) AND (tags ? 'barrier' OR "
                    "tags->>'highway' = 'footway') LIMIT 100) s", db=db)[0]["n"]
        check(n >= 100, f"{db}: only {n} closed footways or barriers are lines")
        if kind(db) == "osm_full":   # osm_prod decides areas on all tags, then keeps 47 keys (area=yes is not one)
            wrong = ctx.sql("SELECT count(*) AS n FROM planet WHERE primitive_type = 'way' AND GeometryType(geom) = "
                            "'POLYGON' AND tags = '{\"highway\": \"footway\"}'::jsonb", db=db)[0]["n"]
            check(wrong == 0, f"{db}: {wrong} ways tagged only highway=footway are polygons")
        notes.append(f"{db} closed lines kept")
    return "; ".join(notes)


@case("data-relations-present", layer=1, target="data", bugs=("INF3",), needs=("db",))
def _(ctx):
    """Relations are imported: multipolygons with holes and route lines (INF3: the second process_relation won, 0 rows)."""
    notes = []
    for db in present(ctx):
        got = ctx.cache.get(f"counts:{db}") or counts(ctx, db)
        polygons = sum(n for (t, g), n in got.items() if t == "relation" and g in POLYGONS)
        lines = sum(n for (t, g), n in got.items() if t == "relation" and g in LINES)
        check(polygons > 0 and lines > 0, f"{db}: relations as polygons {polygons}, as lines {lines}")
        holes = ctx.sql("SELECT count(*) AS n FROM (SELECT 1 FROM planet WHERE primitive_type = 'relation' AND "
                        "GeometryType(geom) = 'POLYGON' AND ST_NumInteriorRings(geom) > 0 LIMIT 50) s", db=db)[0]["n"]
        check(holes >= 50, f"{db}: only {holes} multipolygon relations keep their holes")
        check(lines >= 50, f"{db}: only {lines} route or waterway relations are lines")
        notes.append(f"{db} {polygons:,} area and {lines:,} line relations")
    return "; ".join(notes)


@case("data-planet-view-and-indexes", layer=1, target="data", bugs=("QA24", "QA23"), needs=("db",))
def _(ctx):
    """The planet the query API reads exists with a GIN index on tags (osm_prod: the view the import image creates)."""
    notes = []
    for db in present(ctx):
        relkind = ctx.sql("SELECT c.relkind AS k FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                          "WHERE n.nspname = 'public' AND c.relname = 'planet'", db=db)
        check(relkind, f"{db}: no planet")
        gin = {r["t"] for r in ctx.sql("SELECT tablename AS t FROM pg_indexes WHERE schemaname = 'public' AND "
                                       "indexdef ILIKE '%USING gin (tags)%'", db=db)}
        if kind(db) == "osm_prod":
            check(relkind[0]["k"] == "v", f"{db}: planet is not the view over nodes, ways and relations")
            check({"nodes", "ways", "relations"} <= gin, f"{db}: GIN on tags only for {sorted(gin)}")
        else:
            check("planet" in gin, f"{db}: no GIN index on planet.tags")
        notes.append(f"{db} {'view' if relkind[0]['k'] == 'v' else 'table'}, GIN on {', '.join(sorted(gin))}")
    return "; ".join(notes)


@case("data-import-osm2pgsql-2", layer=1, target="data", bugs=("QA6",), needs=("db",))
def _(ctx):
    """The imports ran on osm2pgsql 2.x (QA6: the old filter.lua needed 1.x), osm_prod with the import repository's script."""
    notes = []
    for db in present(ctx):
        props = {r["property"]: r["value"] for r in ctx.sql("SELECT property, value FROM osm2pgsql_properties", db=db)}
        version = props.get("version", "")
        check(version.split(".")[0].isdigit() and int(version.split(".")[0]) >= 2, f"{db}: osm2pgsql {version!r}")
        if kind(db) == "osm_prod":
            check(props.get("style", "").endswith("filter.lua"), f"{db}: style {props.get('style')!r}")
        notes.append(f"{db} osm2pgsql {version}")
    return "; ".join(notes)
