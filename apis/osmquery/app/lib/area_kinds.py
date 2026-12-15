"""The kinds of search area of imr.v2 beyond an outline and a box, and counting before a
large search.

- `circle`: everything within `radius` of a point (`center`, [lon, lat]): around an address, a
  place or coordinates.
- `along`: everything within `radius` of a geometry (`geometry`, in practice a road or a river
  as a line): the band along it.
- `areas`: several areas at once (`areas`, each of type area, circle or along): an object in any
  of them is found.

Each kind becomes one outline in WGS84, made once per request by the size check
(`utils.calculate_area_size`), which writes the outline the search tests against into the query
as a constant, as for a named area. The band and the circle are buffers on the spheroid
(`geography`), so a radius is metres anywhere.

Counting first (`AREA_COUNT`, default `on`): an area larger than `MAX_AREA` (km²) used to be
refused outright. Now the objects of every node are counted in the area first, each count stopping
at `AREA_COUNT_LIMIT` + 1 (default 10000) and all of them under `AREA_COUNT_TIMEOUT` milliseconds
(default 5000). When every node has at most `AREA_COUNT_LIMIT` objects there, the search runs at
any size, which is what a rare object in a whole country needs; otherwise the answer is the 422
`areaExceedsLimit`, now with the counts, so the user can narrow the area. `AREA_COUNT=off` keeps
the fixed cap. `MAX_AREA_COUNTED` (km², default 0: none) is an outer limit beyond which nothing is
counted.
"""

import json
import os

import psycopg2.errors
from psycopg2 import sql
from shapely.geometry import shape, Point
from shapely.ops import unary_union

from .errors import SpotQueryError

NEW_KINDS = ("circle", "along", "areas")
OUTLINE_TYPES = ("Polygon", "MultiPolygon")

# A circle is a polygon of 4 x CIRCLE_SEGMENTS corners: 128 corners cut at most 0.03% of the radius.
CIRCLE_SEGMENTS = 32
# The band along a line is simplified by this much (degrees, about 10 m) before the search tests it.
BAND_SIMPLIFY = 0.0001


def radius_metres(area: dict) -> float:
    """The radius of a circle or a band in metres (`parse_length`, as a distance is read).

    Raises:
        SpotQueryError: "invalidRadius" when it is not a length above 0.
    """
    from .utils import parse_length  # utils imports this module

    raw = area.get("radius")
    try:
        metres = parse_length(raw)
    except SpotQueryError as error:
        raise SpotQueryError("invalidRadius", error.detail) from None
    if metres <= 0:
        raise SpotQueryError("invalidRadius", f"the radius {raw!r} is not above 0")
    return metres


def part_of(raw: dict) -> dict:
    """One area of the query as the request keeps it (`g.area`, or one of its `parts`).

    Raises:
        ValueError: for an outline that is not a polygon, a circle without its centre or a band
            without its line (the route answers 422 `areaInvalid`), SpotQueryError for a radius.
    """
    kind = raw.get("type")
    if kind == "area":
        geometry = raw.get("geometry")
        if not isinstance(geometry, dict) or geometry.get("type") not in OUTLINE_TYPES:
            # a line or a point has no surface: it passed the size limit with 0 km²
            got = geometry.get("type") if isinstance(geometry, dict) else None
            raise ValueError(f"the outline must be a Polygon or MultiPolygon, not {got!r}")
        return {"type": "area", "geometry": json.dumps(geometry).replace("\\\"", "\""),
                "shape": shape(geometry)}
    if kind == "circle":
        center = raw.get("center")
        if not (isinstance(center, (list, tuple)) and len(center) == 2
                and all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in center)):
            raise ValueError("a circle needs its centre as [lon, lat]")
        lon, lat = float(center[0]), float(center[1])
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            raise ValueError(f"the circle's centre {center!r} is not a longitude and a latitude")
        return {"type": "circle", "center": [lon, lat], "radius_m": radius_metres(raw),
                "shape": Point(lon, lat)}
    if kind == "along":
        geometry = raw.get("geometry")
        if not isinstance(geometry, dict) or not geometry.get("type"):
            raise ValueError("a band along a line needs the line's geometry")
        return {"type": "along", "geometry": json.dumps(geometry).replace("\\\"", "\""),
                "radius_m": radius_metres(raw), "shape": shape(geometry)}
    raise ValueError(f"an area of type {kind!r} cannot be one of several areas")


def set_area_kind(raw: dict) -> dict:
    """`g.area` for a circle, a band or several areas: its parts and its centre ([lon, lat])."""
    kind = raw["type"]
    if kind == "areas":
        parts = [part_of(p) for p in raw.get("areas") or [] if isinstance(p, dict)]
        if len(parts) < 2:
            raise ValueError("several areas need at least two")
    else:
        parts = [part_of(raw)]
    centre = unary_union([p["shape"] for p in parts]).centroid
    area = {"type": kind, "parts": [{k: v for k, v in p.items() if k != "shape"} for p in parts],
            "center": [centre.x, centre.y]}
    if kind == "circle":
        area["radius_m"] = parts[0]["radius_m"]
    return area


def _part_sql(part: dict, for_search: bool) -> sql.Composable:
    if part["type"] == "area":
        geometry = sql.SQL("ST_SetSRID(ST_GeomFromGeoJSON({}), 4326)").format(sql.Literal(part["geometry"]))
        if for_search:
            # 0.001 degrees, about 100 m; the outline that is measured is not simplified.
            return sql.SQL("ST_SimplifyPreserveTopology({}, 0.001)").format(geometry)
        return sql.SQL("ST_MakeValid({})").format(geometry)
    if part["type"] == "circle":
        lon, lat = part["center"]
        return sql.SQL(
            "ST_Buffer(ST_SetSRID(ST_MakePoint({lon}, {lat}), 4326)::geography, {r}, {segments})::geometry"
        ).format(lon=sql.Literal(lon), lat=sql.Literal(lat), r=sql.Literal(part["radius_m"]),
                 segments=sql.Literal(f"quad_segs={CIRCLE_SEGMENTS}"))
    band = sql.SQL(
        "ST_Buffer(ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON({line}), 4326))::geography, {r})::geometry"
    ).format(line=sql.Literal(part["geometry"]), r=sql.Literal(part["radius_m"]))
    if for_search:
        return sql.SQL("ST_SimplifyPreserveTopology({}, {})").format(band, sql.Literal(BAND_SIMPLIFY))
    return band


def outline_sql(area: dict, for_search: bool = False) -> sql.Composable:
    """The area's outline in WGS84: as measured (`for_search` False) or as the search tests it."""
    parts = [_part_sql(p, for_search) for p in area["parts"]]
    if len(parts) == 1:
        return parts[0]
    return sql.SQL("ST_Union(ARRAY[{}])").format(sql.SQL(", ").join(parts))


def check_part_resolved(raw, where: str = "the area") -> None:
    """Raise SpotQueryError "areaNotResolved" unless a circle has its centre, a band its line and
    every one of several areas is resolved."""
    if not isinstance(raw, dict):
        return
    kind = raw.get("type")
    name = raw.get("value")
    if kind == "circle" and raw.get("center") is None:
        raise SpotQueryError(
            "areaNotResolved",
            f"{where}: the circle around {name!r} has no centre; look the place up (geocode it) and send its "
            "center as [lon, lat]" if name else f"{where}: the circle has neither a place nor a centre")
    if kind == "along" and raw.get("geometry") is None:
        raise SpotQueryError(
            "areaNotResolved",
            f"{where}: the band along {name!r} has no line; look it up (geocode it) and send its geometry"
            if name else f"{where}: the band has neither a name nor a line (geometry)")
    if kind == "areas":
        for number, part in enumerate(raw.get("areas") or [], 1):
            if isinstance(part, dict) and part.get("type") == "area" and part.get("geometry") is None:
                raise SpotQueryError(
                    "areaNotResolved",
                    f"area {number} of several, {part.get('value')!r}, has no outline; look it up (geocode it) "
                    "and send its geometry")
            check_part_resolved(part, f"area {number} of several")


# --------------------------------------------------------------------------------------------- #
# Counting before a large search


def _number(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return float(default)


def count_first_enabled() -> bool:
    return os.getenv("AREA_COUNT", "on").strip().lower() not in ("off", "false", "0", "no")


def count_limit() -> int:
    return max(1, int(_number("AREA_COUNT_LIMIT", 10000)))


def count_timeout_ms() -> int:
    return max(1, int(_number("AREA_COUNT_TIMEOUT", 5000)))


def counted_ceiling_km2() -> float:
    return _number("MAX_AREA_COUNTED", 0)


class AreaTooLarge(Exception):
    """An area beyond the limit: the 422 `areaExceedsLimit` with what was found (`detail`, `counts`)."""

    def __init__(self, detail: str, counts: dict | None = None, area_km2: float | None = None):
        super().__init__("areaExceedsLimit")
        self.detail = detail
        self.counts = counts or {}
        self.area_km2 = area_km2


def count_nodes(db, spot_query: dict, area_km2: float) -> dict:
    """The objects of every node in the area, each count cut at `AREA_COUNT_LIMIT` + 1:
    {node name: count}. Raises AreaTooLarge when a node has more, or when counting takes longer
    than `AREA_COUNT_TIMEOUT`."""
    from .ctes.construct_where_clause import construct_cte_where_clause

    limit = count_limit()
    table = sql.Identifier(os.getenv("TABLE_VIEW"))
    columns = [
        sql.SQL("(SELECT count(*) FROM (SELECT 1 FROM {table} WHERE {where} LIMIT {cut}) AS counted)").format(
            table=table, where=construct_cte_where_clause(node.get("filters") or []), cut=sql.Literal(limit + 1))
        for node in spot_query["nodes"]
    ]
    names = [str(node.get("name") or node.get("id")) for node in spot_query["nodes"]]
    cursor = db.cursor()
    try:
        cursor.execute(sql.SQL("SET LOCAL statement_timeout = {}").format(sql.Literal(count_timeout_ms())))
        cursor.execute(sql.SQL("SELECT {}").format(sql.SQL(", ").join(columns)))
        counts = dict(zip(names, (int(c) for c in cursor.fetchone())))
    except psycopg2.errors.QueryCanceled:
        db.rollback()
        raise AreaTooLarge(
            f"the area is {area_km2:,.0f} km², larger than {int(_number('MAX_AREA', 5000)):,} km², and counting "
            f"what it holds took longer than {count_timeout_ms() / 1000:g} s; name a smaller area",
            area_km2=area_km2) from None
    db.rollback()   # ends the transaction of the count: its time limit goes with it
    over = {name: count for name, count in counts.items() if count > limit}
    if over:
        found = ", ".join(f"more than {limit:,} {name}" for name in over)
        raise AreaTooLarge(
            f"the area is {area_km2:,.0f} km², larger than {int(_number('MAX_AREA', 5000)):,} km², and holds "
            f"{found}; name a smaller area or a rarer object",
            counts=counts, area_km2=area_km2)
    return counts
