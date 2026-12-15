"""Finer spatial terms of imr.v2, all optional fields of the nodes, edges and area:

- `area.part`: a part of a named area: `north`, `south`, `east`, `west`, `northeast`, `northwest`,
  `southeast`, `southwest` (a half or a quarter of its bounding box) or `center` (its middle third);
  the outline is cut to it before the search (`cut_area_part`).
- `edge.direction` on a distance edge: the source lies in that compass direction of the target, within
  45 degrees of it (`direction_sql`); eight directions.
- `edge.min_value` on a distance edge: at least that far apart.
- `edge.negate`: no object of the target lies in that relation to the source ("no supermarket within
  300 m"); `edge.min_count` / `edge.max_count`: at least / at most so many do (`count_bounds`).
- `node.size`: `min_area`, `max_area` (m2, or "1 ha", "2 km2") and `min_length`, `max_length` of the
  object's own geometry.
- `node.top`: the `n` objects of a set that are the biggest, longest or nearest to another node (`to`).

An edge with one of these options keeps its direction: the source is the object the result is about
(`lib/utils.clean_spot_query` does not swap it).
"""

import json
import re

from psycopg2 import sql
from shapely.geometry import box, mapping, shape
from shapely.ops import unary_union

from .errors import SpotQueryError

BEARINGS = {"north": 0, "northeast": 45, "east": 90, "southeast": 135, "south": 180, "southwest": 225,
            "west": 270, "northwest": 315}
PARTS = tuple(BEARINGS) + ("center",)
EDGE_OPTIONS = ("direction", "negate", "min_count", "max_count", "min_value")
SIZE_KEYS = ("min_area", "max_area", "min_length", "max_length")
TOP_BY = ("area", "length", "distance")
MAX_TOP = 100

_AREA_UNITS = {"": 1.0, "m2": 1.0, "m²": 1.0, "sqm": 1.0, "sq m": 1.0, "ha": 10_000.0, "hectare": 10_000.0,
               "hectares": 10_000.0, "km2": 1_000_000.0, "km²": 1_000_000.0, "sqkm": 1_000_000.0,
               "sq km": 1_000_000.0, "acre": 4046.8564224, "acres": 4046.8564224}


def has_options(edge: dict) -> bool:
    return any(edge.get(key) not in (None, False) for key in EDGE_OPTIONS)


def area_metres(value, what: str = "a size") -> float:
    """An area in m2 from 5000, "5000 m2", "1.5 ha", "2 km2", "3 acres"."""
    if isinstance(value, bool):
        raise SpotQueryError("invalidSize", f"{what}: '{value}' is not an area")
    if isinstance(value, (int, float)):
        number, unit = float(value), ""
    else:
        found = re.fullmatch(r"\s*([0-9]+(?:[.,][0-9]+)?)\s*([^\d\s].*?)?\s*", str(value))
        if not found:
            raise SpotQueryError("invalidSize", f"{what}: '{value}' is not an area such as 5000 m2, 2 ha or 1 km2")
        number, unit = float(found.group(1).replace(",", ".")), (found.group(2) or "").strip().lower()
    if unit not in _AREA_UNITS:
        raise SpotQueryError("invalidSize", f"{what}: '{value}' has a unit this API does not know: '{unit}'")
    return number * _AREA_UNITS[unit]


def size_bounds(node: dict) -> dict:
    """{min_area, max_area} in m2 and {min_length, max_length} in m that the node's `size` holds."""
    from .utils import parse_length

    size = node.get("size")
    if not isinstance(size, dict):
        return {}
    bounds = {}
    for key in SIZE_KEYS:
        if size.get(key) in (None, ""):
            continue
        bounds[key] = area_metres(size[key], f"size.{key}") if "area" in key else parse_length(size[key])
    return bounds


def size_sql(node: dict, utm) -> sql.Composable | None:
    """The condition on a node's own geometry for its `size`, or None: an area limit holds only
    for polygons, a length limit for lines; an object of the other kind is left out."""
    parts = []
    for key, limit in size_bounds(node).items():
        measure = "ST_Area" if "area" in key else "ST_Length"
        kinds = "('POLYGON', 'MULTIPOLYGON')" if "area" in key else "('LINESTRING', 'MULTILINESTRING')"
        parts.append(sql.SQL("(GeometryType(geom) IN {kinds} AND {measure}(ST_Transform(geom, {utm})) {op} {limit})")
                     .format(kinds=sql.SQL(kinds), measure=sql.SQL(measure), utm=sql.Literal(utm),
                             op=sql.SQL(">=" if key.startswith("min") else "<="), limit=sql.Literal(limit)))
    return sql.SQL(" AND ").join(parts) if parts else None


def direction_sql(edge: dict, source: sql.Composable, target: sql.Composable) -> sql.Composable:
    """The source lies within 45 degrees of the compass direction of the target (centroids, grid north of
    the UTM zone)."""
    bearing = BEARINGS[edge["direction"]]
    azimuth = sql.SQL("ST_Azimuth(ST_Centroid({t}.transformed_geom), ST_Centroid({s}.transformed_geom))").format(
        s=source, t=target)
    # 0.7071 is cos 45 degrees: within 45 degrees either side of the bearing. The azimuth
    # is NULL when the two centroids coincide, which is no direction.
    return sql.SQL("({azimuth} IS NOT NULL AND cos({azimuth} - radians({bearing})) >= 0.70710678)").format(
        azimuth=azimuth, bearing=sql.Literal(bearing))


def count_bounds(edge: dict) -> tuple[int, int | None] | None:
    """(at least, at most or None) targets the source needs; None for an edge that is a plain join
    (one or more, which the join already says)."""
    low, high = edge.get("min_count"), edge.get("max_count")
    if edge.get("negate"):
        return (0, 0)
    if low is None and high is None:
        return None
    low = 0 if low is None else int(low)
    # At least one (or none) with no upper bound is what the plain join already says.
    if low <= 1 and high is None:
        return None
    return (low, None if high is None else int(high))


def is_joined(edge: dict) -> bool:
    """The target's objects are part of the answer: the edge is a join. An edge that asks for none
    (negate, at most so many) is only a condition on the source."""
    bounds = count_bounds(edge)
    return bounds is None or bounds[0] >= 1


def check_edge_options(edge: dict, what: str) -> None:
    """Raise SpotQueryError "invalidEdge" for options that contradict each other or the edge's kind."""
    direction = edge.get("direction")
    if direction is not None and direction not in BEARINGS:
        raise SpotQueryError("invalidEdge", f"{what}: direction '{direction}' is none of {', '.join(BEARINGS)}")
    if (direction is not None or edge.get("min_value") is not None) and edge.get("type") != "distance":
        raise SpotQueryError("invalidEdge", f"{what}: a direction or a minimum distance belongs on a distance edge")
    for key in ("min_count", "max_count"):
        value = edge.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
            raise SpotQueryError("invalidEdge", f"{what}: {key} must be a whole number, 0 or more")
    if edge.get("negate") and (edge.get("min_count") or 0) > 0:
        raise SpotQueryError("invalidEdge", f"{what}: 'negate' (none) and a minimum count above 0 contradict each other")
    low, high = edge.get("min_count"), edge.get("max_count")
    if low is not None and high is not None and low > high:
        raise SpotQueryError("invalidEdge", f"{what}: min_count {low} is above max_count {high}")
    if direction is not None and not is_joined(edge):
        raise SpotQueryError("invalidEdge", f"{what}: a direction cannot be given for objects that are to be absent")


def check_node_options(node: dict, ids: set) -> None:
    """Raise SpotQueryError "invalidSize" or "invalidTop" for a size or a top the node cannot take."""
    size_bounds(node)
    top = node.get("top")
    if top is None:
        return
    count = top.get("n") if isinstance(top, dict) else None
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= MAX_TOP:
        raise SpotQueryError("invalidTop", f"top.n must be a whole number from 1 to {MAX_TOP}")
    if top.get("by") not in TOP_BY:
        raise SpotQueryError("invalidTop", f"top.by must be one of {', '.join(TOP_BY)}")
    if top.get("order") not in (None, "asc", "desc"):
        raise SpotQueryError("invalidTop", "top.order must be asc or desc")
    if top["by"] == "distance" and top.get("to") not in ids:
        raise SpotQueryError("invalidTop", "top.by 'distance' needs 'to', the id of the node it is measured to")
    if top["by"] == "distance" and top.get("to") == node.get("id"):
        raise SpotQueryError("invalidTop", "top.to is the node itself")


def top_sql(node: dict, alias: sql.Composable) -> sql.Composable:
    """` ORDER BY ... LIMIT n` for a node's final rows (the biggest and longest first, the nearest first)."""
    top = node["top"]
    by = top["by"]
    if by == "distance":
        order = sql.SQL("(SELECT min(ST_Distance({a}.transformed_geom, __top.transformed_geom)) "
                        "FROM {to} __top)").format(a=alias, to=sql.Identifier(str(top["to"])))
        direction = top.get("order") or "asc"
    else:
        measure = "ST_Area" if by == "area" else "ST_Length"
        order = sql.SQL("{m}({a}.geom::geography)").format(m=sql.SQL(measure), a=alias)
        direction = top.get("order") or "desc"
    # osm_ids breaks ties, so the same data gives the same top n every time.
    return sql.SQL(" ORDER BY {order} {direction} NULLS LAST, {a}.osm_ids LIMIT {n}").format(
        order=order, direction=sql.SQL(direction.upper()), a=alias, n=sql.Literal(top["n"]))


def cut_area_part(geometry: dict, part: str) -> dict:
    """The GeoJSON geometry cut to a part of its bounding box (a half, a quarter, the middle third)."""
    if part not in PARTS:
        raise SpotQueryError("invalidAreaPart", f"the part '{part}' is none of {', '.join(PARTS)}")
    outline = shape(geometry)
    west, south, east, north = outline.bounds
    mid_x, mid_y = (west + east) / 2, (south + north) / 2
    if part == "center":
        window = box(west + (east - west) / 3, south + (north - south) / 3,
                     west + 2 * (east - west) / 3, south + 2 * (north - south) / 3)
    else:
        x0, x1 = (mid_x, east) if "east" in part else (west, mid_x) if "west" in part else (west, east)
        y0, y1 = (mid_y, north) if "north" in part else (south, mid_y) if "south" in part else (south, north)
        window = box(x0, y0, x1, y1)
    # buffer(0) repairs an invalid outline (a bow-tie ring) before it is cut.
    cut = outline.buffer(0).intersection(window)
    polygons = [g for g in getattr(cut, "geoms", [cut])
                if g.geom_type in ("Polygon", "MultiPolygon") and not g.is_empty]
    if not polygons:
        raise SpotQueryError("invalidAreaPart", f"the {part} part of the area is empty")
    return json.loads(json.dumps(mapping(unary_union(polygons))))
