import json
import re
from flask import g
import requests
from shapely import wkb
from shapely.wkb import loads as wkb_loads
from shapely.geometry import (
    MultiPolygon,
    Polygon,
    MultiPoint,
    LineString,
    Point,
    mapping,
    shape,
)
from math import cos, radians
import psycopg2.errors
from psycopg2 import sql
from collections import defaultdict
import os


from .ctes.construct_search_area import AreaInvalidError, construct_search_area_geometry
from . import area_kinds, finer_terms
from .errors import SpotQueryError

"""
Geospatial utilities for Spot:
- Geometry conversions between PostGIS (WKB) and GeoJSON.
- Area handling (bbox/geometry), UTM zone detection, and size validation.
- Result shaping (GeoJSON FeatureCollection and "spots" aggregation).
- Graph spec validation and canonicalization (sorting/normalizing).

The functions here are designed to work with Flask's request context (`flask.g`)
and PostGIS-enabled queries (via `psycopg2.sql`).
"""

def geom_bin_to_geojson(geom_bin):
    """Convert a PostGIS hex‑WKB geometry to a GeoJSON geometry mapping.

    Args:
        geom_bin (str | bytes): Hex-encoded WKB string (or bytes) returned by PostGIS.

    Returns:
        dict: A GeoJSON geometry mapping (as produced by `shapely.geometry.mapping`).

    Raises:
        shapely.errors.ReadingError: If the geometry cannot be parsed.
    """
    geom_wkt = wkb.loads(geom_bin, hex=True)  # Convert binary geometry to WKT
    return mapping(geom_wkt)  # Convert WKT to GeoJSON


def add_center_to_geojson(geojson_feature):
    """Compute and attach the centroid of a GeoJSON feature as `properties.center`.

    Args:
        geojson_feature (dict): A GeoJSON Feature with a valid `geometry`.

    Side Effects:
        Mutates `geojson_feature["properties"]["center"]` to a GeoJSON Point mapping.

    Raises:
        ValueError: If `geometry` is missing or invalid.
    """
    geometry_shape = shape(geojson_feature["geometry"])
    centroid = geometry_shape.centroid
    center_point = Point(centroid.x, centroid.y).__geo_interface__
    geojson_feature["properties"]["center"] = center_point


def results_to_geojson(results):
    """Convert a sequence of DB result rows into a GeoJSON FeatureCollection.

    Each row is expected to contain a PostGIS geometry (under key `"geom"`) and
    any additional attributes that will be placed under `properties`. The geometry
    is converted from hex‑WKB to a GeoJSON geometry. A centroid is added to each
    feature under `properties.center`.

    Args:
        results (list[dict]): Iterable of row dicts where `"geom"` is a hex‑WKB.

    Returns:
        dict: A GeoJSON FeatureCollection mapping.

    Notes:
        The `"geom"` key is removed from each row before it is assigned to
        `properties`.
    """
    features = []

    for result in results:
        geom_geojson = geom_bin_to_geojson(
            result["geom"]
        )  # Convert geometry to GeoJSON

        # Remove 'geom' key from the result before assigning to properties since it's not needed in the properties
        del result["geom"]

        feature = {
            "type": "Feature",
            "geometry": geom_geojson,
            "properties": result,
        }

        add_center_to_geojson(feature)  # Add center point to the feature

        features.append(feature)

    geojson = {
        "type": "FeatureCollection",
        "features": features,
    }

    return geojson


# Metres per unit, by the unit as written (lower case). A value without a unit is in metres.
LENGTH_UNITS = {
    "m": 1, "meter": 1, "meters": 1, "metre": 1, "metres": 1,
    "km": 1000, "kilometer": 1000, "kilometers": 1000, "kilometre": 1000, "kilometres": 1000,
    "cm": 0.01, "centimeter": 0.01, "centimeters": 0.01, "centimetre": 0.01, "centimetres": 0.01,
    "mm": 0.001, "millimeter": 0.001, "millimeters": 0.001, "millimetre": 0.001, "millimetres": 0.001,
    "ft": 0.3048, "foot": 0.3048, "feet": 0.3048, "'": 0.3048, "\u2032": 0.3048,
    "in": 0.0254, "inch": 0.0254, "inches": 0.0254, '"': 0.0254, "\u2033": 0.0254,
    "yd": 0.9144, "yard": 0.9144, "yards": 0.9144,
    "mi": 1609.344, "mile": 1609.344, "miles": 1609.344,
    "nmi": 1852, "nautical mile": 1852, "nautical miles": 1852,
}

# Words of time: "5 minutes" (or "10 min walk") is a travel time, which SPOT cannot search.
TIME_WORDS = {
    "s", "sec", "secs", "second", "seconds", "min", "mins", "minute", "minutes", "minuten",
    "h", "hr", "hrs", "hour", "hours", "std", "stunde", "stunden",
}

# A number with "." or "," marks (read by `_read_number`), then an optional unit; the
# sign may be the Unicode minus.
_QUANTITY = re.compile(
    r"\s*(?P<sign>[-+\u2212]?)\s*(?P<number>\d+(?:[.,]\d+)*|[.,]\d+)\s*(?P<unit>\D.*?)?\s*"
)


_FEET_INCHES = re.compile(r"\s*(?P<feet>\d+)\s*['\u2032]\s*(?P<inches>\d+(?:\.\d+)?)\s*[\"\u2033]\s*")


def _read_number(text: str):
    """The number in "1,5", "1,100", "1.000,5", "12,345,678" or ".5", else None.

    A comma is a decimal comma unless every group after it has three digits and the first
    group is not "0" ("1,100" = 1100, "1,5" = 1.5, "0,500" = 0.5). With both marks, the last
    one is the decimal mark. A single "." is always a decimal point ("1.000" = 1); several
    are thousands separators ("1.000.000").
    """
    if "," in text and "." in text:
        decimal = "," if text.rfind(",") > text.rfind(".") else "."
        thousands = "." if decimal == "," else ","
        whole, _, fraction = text.rpartition(decimal)
        groups = whole.split(thousands)
        if decimal in whole or not _thousands_groups(groups):
            return None
        return float("".join(groups) + "." + fraction)
    for mark in (",", "."):
        if mark in text:
            groups = text.split(mark)
            if len(groups) == 2 and not (mark == "," and _thousands_groups(groups) and groups[0] != "0"):
                return float(groups[0] + "." + groups[1])
            if _thousands_groups(groups) and groups[0] != "0":
                return float("".join(groups))
            return None
    return float(text)


def _thousands_groups(groups) -> bool:
    return 1 <= len(groups[0]) <= 3 and groups[0] != "" and all(len(g) == 3 for g in groups[1:])


def _split_quantity(value, code: str, what: str):
    """(signed number, unit in lower case) of a value such as "1,5 km", "-3", 50 or "25'".

    Raises:
        SpotQueryError: `code` if the whole value is not a number, optionally followed by a
            word or mark.
    """
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise SpotQueryError(code, f"{value!r} is not {what}")
    if isinstance(value, (int, float)):
        # NaN (the only value not equal to itself) and infinity are not lengths.
        if value != value or value in (float("inf"), float("-inf")):
            raise SpotQueryError(code, f"{value!r} is not {what}")
        return float(value), ""
    match = _QUANTITY.fullmatch(value)
    if not match:
        raise SpotQueryError(code, f"'{value}' is not {what}")
    number = _read_number(match.group("number"))
    if number is None:
        raise SpotQueryError(code, f"'{value}' does not start with a number this API can read")
    if match.group("sign") in ("-", "\u2212"):
        number = -number
    unit = " ".join((match.group("unit") or "").lower().split())
    return number, unit


def parse_length(value, allow_negative: bool = False) -> float:
    """A length in metres, from a value such as "1,5 km", "2 kilometres", "50 feet", "6'5\"" or 100.

    The whole value must be a number and, optionally, a unit of `LENGTH_UNITS` (no unit is
    metres; case, a space before the unit and a trailing "." do not matter).

    Args:
        value (str | int | float): The value as the query holds it.
        allow_negative (bool): False for distances; True for values a tag is compared with
            (an elevation below sea level).

    Returns:
        float: The length in metres, rounded to a micrometre.

    Raises:
        SpotQueryError: "invalidDistance" (a ValueError) with the reason: not a number and a
            unit, a unit this API does not know, a travel time, or a negative distance.
    """
    feet_inches = _FEET_INCHES.fullmatch(value) if isinstance(value, str) else None
    if feet_inches:
        return round(float(feet_inches.group("feet")) * 0.3048 + float(feet_inches.group("inches")) * 0.0254, 6)
    number, unit = _split_quantity(value, "invalidDistance", "a distance: a number and a unit such as m, km, ft or mi")
    unit = unit.rstrip(".") if unit not in ("'", '"') else unit
    if unit and unit not in LENGTH_UNITS:
        if unit.split()[0] in TIME_WORDS:
            raise SpotQueryError(
                "invalidDistance", f"'{value}' is a travel time; SPOT searches by distance (m, km, ft, mi)"
            )
        raise SpotQueryError("invalidDistance", f"'{value}' has a unit this API does not know: '{unit}'")
    if number < 0 and not allow_negative:
        raise SpotQueryError("invalidDistance", f"'{value}' is negative")
    return round(number * LENGTH_UNITS.get(unit, 1), 6)


def distance_to_meters(distance_str) -> str:
    """A distance (a relation's value, a cluster's maxDistance) in metres, as text ("1500.0").

    See `parse_length`; a distance may not be negative.

    Raises:
        SpotQueryError: "invalidDistance" if the value is not a distance ("5 minutes",
            "about 200 m", "-5 m", "***any***"). It is a ValueError.
    """
    return str(parse_length(distance_str))


# Keys whose values are lengths: their values are converted to metres before they are compared
# (the same keys as the end-to-end benchmark's reference queries).
LENGTH_KEYS = ("height", "width", "length", "min_height", "roof:height", "est_height", "ele")

# The value that means "the key is present, whatever its value".
ANY_VALUE = "***any***"


def parse_number(value) -> float:
    """A plain number, from a value such as "10", "-1", "2,5" or "1,000,000".

    Raises:
        SpotQueryError: "invalidNumber" if the value is not a number alone ("1m", "50 km/h").
    """
    number, unit = _split_quantity(value, "invalidNumber", "a number")
    if unit:
        raise SpotQueryError(
            "invalidNumber", f"'{value}' is not a number: only lengths (height, width, ...) take a unit"
        )
    return number


def is_any(value) -> bool:
    """True for the value that tests only whether the key is present, in any case.

    The bundles write it `***any***`, a few `***ANY***` (8 road bundles); both used to differ, and
    `***ANY***` was compared as the text "***ANY***", which no tag holds.
    """
    return isinstance(value, str) and value.strip().lower() == ANY_VALUE


def filter_value(filter):
    """The value a tag test compares with, as the SQL gets it.

    `***any***` stays as it is, whatever the key: it tests only that the key is present (it
    used to go through the unit conversion first, so "buildings with a height" was refused).
    Values of length keys are lengths in metres, for every operator, and may be negative (an
    elevation); every other value compared with "<" or ">" is a plain number (it used to be
    read as a length too, so a population of "1m" was 1); other values are used as written.

    Args:
        filter (dict): A leaf filter with "key", "operator" and "value".

    Returns:
        str: The value to compare with.

    Raises:
        SpotQueryError: "invalidDistance" for a length key whose value is not a length,
            "invalidNumber" for a "<"/">" value of another key that is not a number.
    """
    key = filter.get("key", "key")
    operator = filter.get("operator", "operator")
    value = filter.get("value", "value")

    if is_any(value):
        return value

    if key in LENGTH_KEYS:
        return str(parse_length(value, allow_negative=True))

    if operator in [">", "<"]:
        return str(parse_number(value))

    return value


def get_utm(longitude: float, latitude: float) -> int:
    """The EPSG code of the projection the query measures distances in, for a lon/lat centre.

    The UTM zone of the point (326xx north, 327xx south), with the zone exceptions of the UTM
    grid: south-west Norway is zone 32 (56-64° N, 3-12° E) and Svalbard zones 31, 33, 35 and
    37 (72-84° N). Beyond UTM's latitudes, the polar stereographic UPS (EPSG 32661 north of
    84° N, 32761 south of 80° S). It used to return the zone "61" for longitude 180 (EPSG
    32661, the UPS north pole), ignore the exceptions, and refuse polar areas.

    Args:
        longitude (float): Longitude in degrees, in [-180, 180].
        latitude (float): Latitude in degrees, in [-90, 90].

    Returns:
        int: The EPSG code.

    Raises:
        ValueError: If the longitude or latitude is out of range.
    """
    if not (-180 <= longitude <= 180):
        raise ValueError("Longitude out of range.")
    if not (-90 <= latitude <= 90):
        raise ValueError("Latitude out of range.")
    if latitude > 84:
        return 32661
    if latitude < -80:
        return 32761
    # Longitude 180 would give zone 61: it belongs to zone 60.
    zone = min(int((longitude + 180) / 6) + 1, 60)
    if 56 <= latitude < 64 and 3 <= longitude < 12:
        zone = 32
    elif 72 <= latitude <= 84 and 0 <= longitude < 42:
        zone = 31 if longitude < 9 else 33 if longitude < 21 else 35 if longitude < 33 else 37
    return (32600 if latitude >= 0 else 32700) + zone


def wrap_longitude(longitude: float) -> float:
    """The longitude in [-180, 180]: 190 is -170, -185 is 175; 180 and -180 stay."""
    if -180 <= longitude <= 180:
        return longitude
    return (longitude + 180) % 360 - 180


def split_box(bbox):
    """The boxes a map view covers, and its centre: ([[min lon, min lat, max lon, max lat], ...], lon, lat).

    A map panned across the date line sends longitudes beyond ±180 ([170, 0, 190, 10]), and a
    box across it, once wrapped, has its western edge east of its eastern one ([170, 0,
    -170, 10]). Such a box is the two boxes on either side of the line; a view 360° wide or
    more is the whole width. Longitudes outside ±180 used to fail ("Longitude out of range"),
    and a box across the line was read as the 340° between its edges.

    Raises:
        ValueError: If a latitude is outside ±90 or the south edge is north of the north edge.
    """
    min_lon, min_lat, max_lon, max_lat = (float(value) for value in bbox)
    if not (-90 <= min_lat <= max_lat <= 90):
        raise ValueError(f"the box's latitudes {min_lat}, {max_lat} are not south to north within ±90")
    center_lat = (min_lat + max_lat) / 2
    width = max_lon - min_lon
    if width >= 360:
        return [[-180.0, min_lat, 180.0, max_lat]], 0.0, center_lat
    if width == 0 and abs(min_lon) == 180:
        # both edges on the date line: wrapping read it as the whole width (-180 to 180)
        raise ValueError("the box has no width: its west and east edges are both on the date line")
    if width < 0:
        # written west edge east of the east edge: the box crosses the date line
        width += 360
    center_lon = wrap_longitude(min_lon + width / 2)
    west, east = wrap_longitude(min_lon), wrap_longitude(min_lon + width)
    # The date line is -180 on a west edge and 180 on an east edge.
    if west == 180:
        west = -180.0
    if east == -180:
        east = 180.0
    if west <= east:
        return [[west, min_lat, east, max_lat]], center_lon, center_lat
    return [[west, min_lat, 180.0, max_lat], [-180.0, min_lat, east, max_lat]], center_lon, center_lat


def check_area_resolved(spot_query):
    """Raise SpotQueryError "areaNotResolved: ..." (a 400) unless the area has an outline or a box.

    The frontend looks an area name up (geocodes it) and sends the outline; when that has not
    happened, the query came with `{"type": "area", "value": "Bonn"}` alone. The API answered
    "'geometry'" (a KeyError's text: the testers' "geometry" error in Bonn and Athens), since the
    schema, a jsonschema dump. A malformed area is left to the schema.
    """
    area = spot_query.get("area") if isinstance(spot_query, dict) else None
    if not isinstance(area, dict):
        return
    if area.get("type") == "area" and area.get("geometry") is None:
        name = area.get("value")
        raise SpotQueryError(
            "areaNotResolved",
            f"the area {name!r} has no outline; look it up (geocode it) and send its geometry, or "
            "search the map view" if name else "the area has neither a name nor an outline (geometry)",
        )
    if area.get("type") == "bbox" and area.get("bbox") in (None, []):
        raise SpotQueryError("areaNotResolved", "the map view's box (bbox) is missing; send the box of the view")
    area_kinds.check_part_resolved(area)


def unwrap_area_feature(spot_query):
    """The query with a GeoJSON Feature (or a FeatureCollection of areas) as its area's outline
    replaced by the geometry, in place; anything else is left for the schema to judge.

    The geocoders and map tools hand out Features; the API takes a geometry. A Feature used to
    reach PostGIS and fail there ("invalid GeoJson representation", a 500), a FeatureCollection
    shapely ("Unknown geometry type"). A collection of several polygons becomes one MultiPolygon.

    Returns:
        dict: the same query.
    """
    area = spot_query.get("area") if isinstance(spot_query, dict) else None
    geometry = area.get("geometry") if isinstance(area, dict) else None
    if not isinstance(geometry, dict):
        return spot_query
    _unwrap_geometry(area, geometry)
    part = area.get("part")
    if part and area.get("type") == "area" and isinstance(area.get("geometry"), dict):
        # The north of Hamburg, the middle of Lyon: the outline is cut to that part first
        try:
            area["geometry"] = finer_terms.cut_area_part(area["geometry"], str(part).lower())
            area.pop("part")
        except Exception:
            pass   # a part that is none of the eight or the centre, an outline that is no polygon: left to the checks
    return spot_query


def _unwrap_geometry(area, geometry):
    if geometry.get("type") == "FeatureCollection":
        parts = [feature.get("geometry") for feature in geometry.get("features") or []
                 if isinstance(feature, dict)]
        if len(parts) == 1:
            geometry = {"type": "Feature", "geometry": parts[0]}
        elif parts and all(isinstance(part, dict) and part.get("type") in ("Polygon", "MultiPolygon")
                           for part in parts):
            polygons = []
            for part in parts:
                polygons += [part["coordinates"]] if part["type"] == "Polygon" else part["coordinates"]
            area["geometry"] = {"type": "MultiPolygon", "coordinates": polygons}
            return
    if geometry.get("type") == "Feature" and isinstance(geometry.get("geometry"), dict):
        area["geometry"] = geometry["geometry"]


def response_area(spot_query):
    """The `area` of a /run-spot-query answer.

    `RESPONSE_AREA=full` (the default) echoes the area as the query was read, the outline
    included: the frontend draws the search area from it. `summary` answers only its type, its
    name, its centre and its bounds, since the client sent the outline itself and a detailed
    one can be most of the answer; the frontend has to draw its own outline first.
    """
    area = getattr(g, "area", None)
    if area is None or os.getenv("RESPONSE_AREA", "full").strip().lower() != "summary":
        return area
    summary = {"type": area.get("type"), "center": area.get("center")}
    name = ((spot_query or {}).get("area") or {}).get("value")
    if name:
        summary["value"] = name
    if area.get("type") == "bbox":
        summary["bbox"] = area.get("bbox")
    elif area.get("geometry"):
        summary["bbox"] = list(shape(json.loads(area["geometry"])).bounds)
    elif area.get("outline"):
        summary["bbox"] = list(shape(json.loads(area["outline"])).bounds)
    return summary


def set_area(data: str) -> None:
    """Parse the incoming area spec (bbox or polygon) and populate `g.area` & `g.utm`.

    Supports:
      - `{"area": {"type": "bbox", "bbox": [min_lon, min_lat, max_lon, max_lat]}}`
      - `{"area": {"type": "area", "geometry": <GeoJSON Polygon/MultiPolygon>}}`

    For a bbox, the longitudes are wrapped and a box across the date line becomes two
    (`split_box`, in `g.area["boxes"]`), and the center is the middle of the box; for a
    polygon, the centroid is computed using Shapely. In both cases the UTM EPSG is
    determined from the center/centroid and stored in `g.utm`.

    Args:
        data (dict): Area payload as described above.

    Raises:
        AreaInvalidError: If anything goes wrong while parsing or computing.
    """
    try:
        type = data["area"]["type"]

        if not hasattr(g, "area"):
            g.area = {}

        if type == "bbox":
            g.area["type"] = "bbox"
            boxes, center_lon, center_lat = split_box(data["area"]["bbox"])
            # A box across the date line keeps its own west and east edges (west is above east).
            g.area["bbox"] = boxes[0] if len(boxes) == 1 else [boxes[0][0], boxes[0][1], boxes[1][2], boxes[0][3]]
            g.area["boxes"] = boxes
            g.area["center"] = [center_lon, center_lat]
            g.utm = get_utm(center_lon, center_lat)

        elif type == "area":
            g.area["type"] = "area"
            part = area_kinds.part_of(data["area"])
            g.area["geometry"] = part["geometry"]

            centroid = part["shape"].centroid
            g.area["center"] = [centroid.x, centroid.y]
            g.utm = get_utm(centroid.x, centroid.y)

        elif type in area_kinds.NEW_KINDS:
            # a circle, a band along a line, several areas (imr.v2): distances are measured
            # in the UTM zone of their centre, as for an outline
            g.area.update(area_kinds.set_area_kind(data["area"]))
            g.utm = get_utm(*g.area["center"])
        else:
            raise ValueError(f"unknown area type {type!r}")
    except SpotQueryError:
        raise   # a radius that is not a length: a 400 with its reason
    except Exception as e:
        print(f"An error occurred in area.py: {e}")
        raise AreaInvalidError(e)


def check_area_surface(db, spot_query=None):
    """Validate that the selected area does not exceed the configured size limit.

    Uses the current `g.area` and `g.utm` to compute the area (in m²) and compares
    it to `MAX_AREA` (in km²) taken from the environment (default: 5000). A larger area is
    refused with "areaExceedsLimit", unless the query is given and counting first is on
    (`AREA_COUNT`): then the objects of every node are counted in the area and the
    search runs when each node has at most `AREA_COUNT_LIMIT` (`lib/area_kinds.py`).

    Args:
        db (psycopg2.extensions.connection): Open database connection.
        spot_query (dict | None): The cleaned query, for counting.

    Returns:
        dict | None: The counts per node when the area was counted, else None.

    Raises:
        AreaInvalidError: If the area is larger than the allowed maximum (`area_kinds.AreaTooLarge`
            when it was counted: the message is "areaExceedsLimit" and it carries the counts).
    """
    try:
        area = calculate_area_size(db)
    except psycopg2.errors.InternalError_ as exc:
        # PostGIS could not read the outline (a GeoJSON it refuses); the text of its error is not
        # for the client, and the outline is the client's to fix
        print(f"An outline PostGIS could not read: {type(exc).__name__}")
        db.rollback()
        raise AreaInvalidError("the outline could not be read as a geometry") from None
    except psycopg2.errors.DataException as exc:
        print(f"An outline PostGIS could not read: {type(exc).__name__}")
        db.rollback()
        raise AreaInvalidError("the outline could not be read as a geometry") from None

    area_sqkm = area / 1e6
    g.area["area_km2"] = round(area_sqkm, 3)

    max_area = int(os.getenv("MAX_AREA", 5000))

    if area_sqkm <= max_area:
        return None
    ceiling = area_kinds.counted_ceiling_km2()
    if spot_query is None or not area_kinds.count_first_enabled() or (ceiling > 0 and area_sqkm > ceiling):
        raise AreaInvalidError("areaExceedsLimit")
    try:
        return area_kinds.count_nodes(db, spot_query, area_sqkm)
    except area_kinds.AreaTooLarge as too_large:
        raise AreaInvalidError(too_large) from None


def calculate_area_size(db) -> float:
    """Compute the surface of the active area in square meters.

    Measured on the spheroid (`geography`), so the size is right anywhere: it used to be
    measured in the UTM zone of the area's centre, which stretches an area far from that
    zone's middle and failed for polar areas. For an outline, a circle, a band along a line and
    several areas it also makes the outline the search tests against, once, and keeps it in
    `g.area["search_area_hex"]` (for a circle, a band or several areas also as GeoJSON in
    `g.area["outline"]`, which the answer echoes so a client can draw it).

    Args:
        db (psycopg2.extensions.connection): Open database connection.

    Returns:
        float: Area in square meters.

    Raises:
        KeyError: If `g.area` is not set or missing required keys.
        psycopg2.Error: If the SQL execution fails.
    """
    cursor = db.cursor()
    if g.area["type"] in area_kinds.NEW_KINDS:
        query = sql.SQL(
            "WITH outline AS MATERIALIZED (SELECT ({measured}) AS measured, ({searched}) AS searched)"
            " SELECT ST_Area(ST_Segmentize(measured, 1)::geography), encode(ST_AsEWKB(searched), 'hex'),"
            " ST_AsGeoJSON(searched, 6) FROM outline"
        ).format(measured=area_kinds.outline_sql(g.area), searched=area_kinds.outline_sql(g.area, for_search=True))
        cursor.execute(query)
        size, g.area["search_area_hex"], g.area["outline"] = cursor.fetchone()
        return size
    if g.area["type"] == "area":
        # the outline as given, not the simplified one the search uses
        # made valid first: a bow-tie or a self-touching ring has areas that cancel (or a
        # negative one), so its size was measured far too small and passed the limit
        area = sql.SQL("ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON({}), 4326))").format(sql.Literal(g.area["geometry"]))
    else:
        area = construct_search_area_geometry()
    # edges cut into pieces of at most 1° first: as geography an edge is a great circle, so a
    # box's long east-west edges took the short way round (a box the whole width wide measured
    # 0 km², one 180° wide failed with "Antipodal edge detected"); small outlines are unchanged
    if g.area["type"] == "area":
        # the simplified outline the search tests against, made once here and written into the query as
        # a constant (EWKB in hex): it used to be parsed and simplified again for every node's CTE
        query = sql.SQL(
            "SELECT ST_Area(ST_Segmentize(({area}), 1)::geography),"
            " encode(ST_AsEWKB({search_area}), 'hex')"
        ).format(area=area, search_area=construct_search_area_geometry(from_geojson=True))
        cursor.execute(query)
        size, g.area["search_area_hex"] = cursor.fetchone()
        return size
    box = g.area.get("bbox") if g.area["type"] == "bbox" else None
    if box and float(box[2]) - float(box[0]) >= 180:
        # a box 180° wide or more, measured whole, is a ring that runs once round the globe: its size came out
        # a fraction of the true one (a box the whole width wide and ±60° high: 69 M km² for 442 M km²). Cut
        # into slices of 30° of longitude, each measured as geography, and added up.
        query = sql.SQL(
            "SELECT sum(ST_Area(ST_Segmentize(ST_Intersection(({area}), ST_MakeEnvelope(x, -90, x + 30, 90, 4326)), 1)"
            "::geography)) FROM generate_series(-180, 150, 30) AS x"
        ).format(area=area)
        cursor.execute(query)
        return cursor.fetchone()[0]
    query = sql.SQL("SELECT ST_Area(ST_Segmentize(({area}), 1)::geography)").format(area=area)
    cursor.execute(query)

    return cursor.fetchone()[0]


def get_spots(results):
    """Aggregate raw geometry rows into "spots" grouped by primary OSM ID.

    For each record, geometries are decoded from WKB and their coordinates
    are accumulated per primary OSM ID. A small lat/lon buffer (~100 m)
    is applied to build a bbox around all coordinates for that spot.

    Args:
        results (list[dict]): Rows expected to include:
            - "primary_osm_ids" (iterable[int|str]): One or more primary OSM IDs.
            - "osm_ids" (int|str): The row's OSM ID.
            - "geom" (bytes): WKB geometry (NOT hex-encoded).
            - "tags" (dict | None): Optional tag mapping.

    Returns:
        list[dict]: Each item has:
            - "bbox": [minx, miny, maxx, maxy]
            - "id": primary OSM ID
            - "tags": tags (from the row where `osm_ids == primary_osm_id`, if any)
            - "nodes": unique list of member OSM IDs

    Notes:
        - Supports Point, LineString, Polygon, and MultiPolygon. Others are ignored.
        - Buffer uses a crude degrees approximation (sufficient for small extents).
    """
    grouped = defaultdict(lambda: {"coords": [], "tags": None, "nodes": []})
    spots = []

    for record in results:
        primary_osm_id = record["primary_osm_ids"]  # Assuming this is an array

        for primary_osm_id in primary_osm_id:
            if record["osm_ids"] == primary_osm_id:
                grouped[primary_osm_id]["tags"] = record["tags"]

            grouped[primary_osm_id]["nodes"].append(record["osm_ids"])

            geom = wkb_loads(record["geom"], hex=False)
            coords = []

            if isinstance(geom, Point):
                coords = [geom.coords[0]]
            elif isinstance(geom, LineString):
                coords = list(geom.coords)
            elif isinstance(geom, Polygon):
                coords = list(geom.exterior.coords)
            elif isinstance(geom, MultiPolygon):
                for (
                    polygon
                ) in (
                    geom.geoms
                ):  # Corrected iteration over each Polygon in a MultiPolygon
                    coords.extend(list(polygon.exterior.coords))

            else:
                pass

            grouped[primary_osm_id]["coords"].extend(coords)

    buffer_meters = 100
    buffer_lat = buffer_meters / 111000.0

    for primary_osm_id, data in grouped.items():
        multi_point = MultiPoint(data["coords"])
        minx, miny, maxx, maxy = multi_point.bounds
        buffer_lon = buffer_meters / (111000.0 * cos(radians(miny)))

        minx -= buffer_lon
        miny -= buffer_lat
        maxx += buffer_lon
        maxy += buffer_lat

        bbox = [minx, miny, maxx, maxy]
        tags = data["tags"]
        nodes = list(set(data["nodes"]))  # Remove duplicates """

        spots.append({"bbox": bbox, "id": primary_osm_id, "tags": tags, "nodes": nodes})

    return spots


def validate_spot_query(spot_query):
    """Validate the graph specification for a Spot query.

    Runs after the schema check (`lib.imr_schema`), and checks what the schema cannot: nodes
    present and unique, well-formed edges (no self-loops, no duplicates or inverted duplicates),
    each node with at least one filter (directly or nested in `and`/`or`), and every value
    the query converts readable (`check_values`). Each check reads only what the checks before
    it guarantee, so a malformed query is a ValueError, never a TypeError or KeyError (a 500).

    Args:
        spot_query (dict): Must include:
            - "nodes": list of {"id": ..., "name": ..., "filters": ...}
            - "edges": optional list of {"source": id, "target": id, ...}

    Raises:
        ValueError: With one of these codes (string):
            - "missingNodes"
            - "missingNodeIdOrName"
            - "missingFilterInNode"
            - "duplicateNodeIds"
            - "duplicateNodeNames"
            - "missingEdgeSourceOrTarget"
            - "selfReferencingEdge"
            - "edgeSourceOrTargetNotInNodes"
            - "duplicateOrInvertedEdge"
        SpotQueryError: (a ValueError) "invalidDistance: ..." from `check_values`.
    """
    if not isinstance(spot_query, dict):
        raise ValueError("missingNodes")

    edges, nodes = spot_query.get("edges"), spot_query.get("nodes")

    if not isinstance(nodes, list) or not all(isinstance(node, dict) for node in nodes):
        raise ValueError("missingNodes")

    for node in nodes:
        if node.get("id") is None or not node.get("name"):
            raise ValueError("missingNodeIdOrName")
        if not validate_has_filter(node.get("filters")):
            raise ValueError("missingFilterInNode")

    node_ids = {node["id"] for node in nodes}
    node_names = {node["name"] for node in nodes}
    names = {node["id"]: node["name"] for node in nodes}

    if len(node_ids) != len(nodes):
        raise ValueError("duplicateNodeIds")

    if len(node_names) != len(nodes):
        raise ValueError("duplicateNodeNames")

    seen_edges = set()
    for edge in edges or []:
        source, target = edge.get("source"), edge.get("target")

        if None in [source, target]:
            raise ValueError("missingEdgeSourceOrTarget")

        if source == target:
            raise ValueError("selfReferencingEdge")

        if not {source, target}.issubset(node_ids):
            raise ValueError("edgeSourceOrTargetNotInNodes")

        edge_tuple = (min(source, target), max(source, target))
        if edge_tuple in seen_edges:
            raise ValueError("duplicateOrInvertedEdge")

        seen_edges.add(edge_tuple)
        finer_terms.check_edge_options(
            edge, f"the relation between '{names.get(source)}' and '{names.get(target)}'")

    for node in nodes:
        finer_terms.check_node_options(node, node_ids)

    part = (spot_query.get("area") or {}).get("part") if isinstance(spot_query.get("area"), dict) else None
    if part is not None and str(part).lower() not in finer_terms.PARTS:
        raise SpotQueryError("invalidAreaPart", f"the part '{part}' is none of {', '.join(finer_terms.PARTS)}")

    check_values(spot_query)


def _leaf_filters(filters):
    """Every key/operator/value test in a filter tree."""
    for filter_node in filters or []:
        if "and" in filter_node or "or" in filter_node:
            yield from _leaf_filters(filter_node.get("and") or filter_node.get("or"))
        else:
            yield filter_node


def check_values(spot_query):
    """Check every value the query builder converts, before anything is built.

    The same conversions the builder uses (`distance_to_meters`, `filter_value`), so
    /validate-spot-query rejects what /run-spot-query could not run: a distance or cluster
    spacing without a known unit ("5 minutes", "about 200 m", "-5 m"), a length that is not a
    number with a unit, and a "<"/">" value of another key that is not a number.

    Raises:
        SpotQueryError: "invalidDistance" or "invalidNumber", saying which node or relation
            holds the value.
    """
    names = {node.get("id"): node.get("name") for node in spot_query.get("nodes") or []}

    for node in spot_query.get("nodes") or []:
        if node.get("type") == "cluster":
            try:
                distance_to_meters(node.get("maxDistance", "50"))
            except SpotQueryError as error:
                raise error.where(f"maxDistance of the cluster '{node.get('name')}'")
        for leaf in _leaf_filters(node.get("filters")):
            try:
                filter_value(leaf)
            except SpotQueryError as error:
                raise error.where(
                    f"the filter {leaf.get('key')} {leaf.get('operator')} of '{node.get('name')}'"
                )

    for edge in spot_query.get("edges") or []:
        if edge.get("type") == "distance":
            try:
                distance_to_meters(edge.get("value"))
            except SpotQueryError as error:
                raise error.where(
                    f"the distance between '{names.get(edge.get('source'))}' and "
                    f"'{names.get(edge.get('target'))}'"
                )


def validate_has_filter(filter_nodes):
    """Check whether a filter tree contains at least one `{"key": ...}` predicate.

    The filter schema is expected to be a list of nodes where each node either:
    - Has a `"key"` (a terminal predicate), or
    - Has `"and"` / `"or"` with nested lists following the same schema.

    Args:
        filter_nodes (list | None): Filter nodes list or `None`.

    Returns:
        bool: True if at least one terminal predicate exists; False otherwise.
    """
    if not filter_nodes:
        return False

    for filter_node in filter_nodes:
        if "key" in filter_node:
            return True
        elif "and" in filter_node:
            if validate_has_filter(filter_node["and"]):
                return True
        elif "or" in filter_node:
            if validate_has_filter(filter_node["or"]):
                return True
    return False


def clean_spot_query(spot_query):
    """Canonicalize a Spot graph spec by sorting nodes/edges and orienting distance edges.

    - Nodes are sorted by `"id"`.
    - A "distance" edge with `source >= target` gets its endpoints swapped so that
      `source < target` (a distance has no direction). A "contains" edge keeps its direction:
      its source contains its target (it used to be swapped as well, which did not matter
      while "contains" was a symmetric intersection).
    - Edges are then sorted by their lower and higher endpoint.

    Args:
        spot_query (dict): A graph specification with `nodes` and `edges`.

    Returns:
        dict: The same dict instance, mutated in place and returned for convenience.
    """
    nodes, edges = spot_query.get("nodes", []), spot_query.get("edges", []) or []

    # Sort nodes by 'id'
    sorted_nodes = sorted(nodes, key=lambda x: x["id"])
    spot_query["nodes"] = sorted_nodes

    for edge in edges:
        source, target = edge.get("source"), edge.get("target")
        # Only a plain distance edge may be swapped: a contains edge, a direction or a count
        # depends on which end is the source.
        if edge.get("type") != "contains" and not finer_terms.has_options(edge) and source >= target:
            edge["source"], edge["target"] = target, source

    sorted_edges = sorted(edges, key=lambda x: (min(x["source"], x["target"]), max(x["source"], x["target"])))
    spot_query["edges"] = sorted_edges

    return spot_query
