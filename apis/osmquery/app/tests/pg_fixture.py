"""A throw-away PostGIS database with a few invented features, for the DB-backed tests.

`QUERY_API_TEST_DB` names a PostgreSQL server with PostGIS where the tests may create a
database (a libpq URL, e.g. postgresql://postgres:test@127.0.0.1:55434/postgres; see
`scripts/test-db.sh` for a throw-away server in Docker). Each test session creates its own
database `spot_qa_test_<random>`, fills a `planet` table with the features below (the columns
the API reads: node_id, primitive_type, tags, geom), and drops the database at the end. Without
the variable the DB-backed tests are skipped.

`QUERY_API_TEST_LOADED_DB` names a database on that server that an importer has already filled
with the same features (the benchmark's loader test writes them as an OSM extract and loads it):
the tests then run on that database as it is, its `planet` made by the importer, and leave it in
place. The tests may add and drop the speed indexes there.

The features are invented, in an empty square of about 1.4 x 1.1 km (lon 7.000-7.020,
lat 50.000-50.010, UTM zone 32N). At this latitude 0.001 degrees of longitude are about 71.7 m,
0.001 degrees of latitude about 111.2 m.
"""

import json
import os
import uuid

import psycopg2
from psycopg2 import sql
from psycopg2.extensions import make_dsn, parse_dsn

ENV = "QUERY_API_TEST_DB"
LOADED_ENV = "QUERY_API_TEST_LOADED_DB"

BOX = [7.000, 50.000, 7.020, 50.010]

# The western half of the square only (lon 7.000-7.010): cafe 102 and 103 lie outside it.
WEST = {"type": "Polygon", "coordinates": [[[7.000, 50.000], [7.010, 50.000], [7.010, 50.010],
                                            [7.000, 50.010], [7.000, 50.000]]]}


def square(lon, lat, size=0.0005):
    return (f"POLYGON(({lon} {lat}, {lon + size} {lat}, {lon + size} {lat + size}, "
            f"{lon} {lat + size}, {lon} {lat}))")


# (primitive_type, node_id, tags, WKT)
FEATURES = [
    # cafes: 101 west, 102 east, 103 north-centre; 109 outside the square
    ("node", 101, {"amenity": "cafe", "name": "Testcafe Eins"}, "POINT(7.0050 50.0050)"),
    ("node", 102, {"amenity": "cafe", "name": "Zweites Cafe"}, "POINT(7.0150 50.0050)"),
    ("node", 103, {"amenity": "cafe"}, "POINT(7.0105 50.0080)"),
    ("node", 109, {"amenity": "cafe"}, "POINT(7.0500 50.0500)"),
    # a pharmacy about 73 m east of cafe 101, and about 640 m from cafe 102
    ("node", 201, {"amenity": "pharmacy"}, "POINT(7.0060 50.0050)"),
    # three benches about 10 m apart, and one alone
    ("node", 301, {"amenity": "bench"}, "POINT(7.01200 50.00200)"),
    ("node", 302, {"amenity": "bench"}, "POINT(7.01214 50.00200)"),
    ("node", 303, {"amenity": "bench"}, "POINT(7.01228 50.00205)"),
    ("node", 304, {"amenity": "bench"}, "POINT(7.01800 50.00900)"),
    # buildings with heights
    ("way", 401, {"building": "yes", "height": "12"}, square(7.0140, 50.0030)),
    ("way", 402, {"building": "yes", "height": "25"}, square(7.0160, 50.0030)),
    # heights with units, as OSM allows them: 10 m, 40 ft (12.19 m), 8'6" (2.59 m); and none
    ("way", 403, {"building": "yes", "height": "10 m"}, square(7.0140, 50.0040)),
    ("way", 404, {"building": "yes", "height": "40 ft"}, square(7.0150, 50.0040)),
    ("way", 405, {"building": "yes", "height": "8'6\""}, square(7.0160, 50.0040)),
    ("way", 406, {"building": "yes"}, square(7.0170, 50.0040)),
    # a road in a tunnel (layer -1) and one on a bridge (layer 1); a town with a population
    ("way", 701, {"highway": "service", "tunnel": "yes", "layer": "-1"},
     "LINESTRING(7.0010 50.0090, 7.0030 50.0090)"),
    ("way", 702, {"highway": "service", "bridge": "yes", "layer": "1"},
     "LINESTRING(7.0010 50.0095, 7.0030 50.0095)"),
    ("node", 801, {"place": "town", "population": "25000"}, "POINT(7.0190 50.0010)"),
    # a park with a playground inside, and a playground outside it
    ("way", 501, {"leisure": "park", "name": "Invented Park"},
     "POLYGON((7.002 50.002, 7.004 50.002, 7.004 50.004, 7.002 50.004, 7.002 50.002))"),
    ("node", 601, {"leisure": "playground"}, "POINT(7.0030 50.0030)"),
    ("node", 602, {"leisure": "playground"}, "POINT(7.0080 50.0030)"),
    # a playground area across the park's eastern edge (7.004): it overlaps the park, it is not in it
    ("way", 603, {"leisure": "playground"}, square(7.0038, 50.0025)),
    # a waste basket on the park's southern outline
    ("node", 604, {"amenity": "waste_basket"}, "POINT(7.0030 50.0020)"),
    # a canal bending around the square's north-east corner: its bounding box overlaps the
    # square, the canal itself never enters it
    ("way", 704, {"waterway": "canal"}, "LINESTRING(7.0150 50.0115, 7.0250 50.0115, 7.0250 50.0050)"),
    # two ferry terminals on either side of the date line, and one 20° west of it
    ("node", 921, {"amenity": "ferry_terminal"}, "POINT(179.9990 -16.5000)"),
    ("node", 922, {"amenity": "ferry_terminal"}, "POINT(-179.9990 -16.5000)"),
    ("node", 923, {"amenity": "ferry_terminal"}, "POINT(160.0000 -16.5000)"),
    # two rivers mapped as centre lines, one 100 m wide by its tag, one without a width; a school
    # 80 m from the first's centre line and one about 56 m from the second's
    ("way", 705, {"waterway": "river", "width": "100"}, "LINESTRING(7.0000 50.0060, 7.0020 50.0060)"),
    ("node", 605, {"amenity": "school"}, "POINT(7.0010 50.00672)"),
    ("way", 706, {"waterway": "river"}, "LINESTRING(7.0000 50.0005, 7.0020 50.0005)"),
    ("node", 606, {"amenity": "school"}, "POINT(7.0010 50.00100)"),
    # a residential street that crosses the first river (705) at 7.0010/50.0060, one that does not
    ("way", 711, {"highway": "residential", "name": "Querstrasse"}, "LINESTRING(7.0010 50.0055, 7.0010 50.0065)"),
    ("way", 712, {"highway": "residential", "name": "Fernstrasse"}, "LINESTRING(7.0100 50.0010, 7.0120 50.0010)"),
    # three picnic tables about 10 m apart, each tagged differently
    ("node", 911, {"leisure": "picnic_table"}, "POINT(7.01850 50.00600)"),
    ("node", 912, {"leisure": "picnic_table", "covered": "yes"}, "POINT(7.01864 50.00600)"),
    ("node", 913, {"leisure": "picnic_table", "material": "wood"}, "POINT(7.01878 50.00604)"),
    # restaurants: a ";" list of cuisines, a value in capitals, names with accents and in Cyrillic
    ("node", 901, {"amenity": "restaurant", "cuisine": "italian;pizza", "name": "Café Kölsch"},
     "POINT(7.0040 50.0070)"),
    ("node", 902, {"amenity": "restaurant", "cuisine": "Italian", "name": "Кафе Москва"},
     "POINT(7.0045 50.0070)"),
    ("node", 903, {"amenity": "restaurant", "cuisine": "pizza", "name": "Cafe Rhein"},
     "POINT(7.0050 50.0072)"),
    # museums for the name test: a name in Cyrillic with a German and an English name, an
    # umlaut, a digraph, another name in "alt_name"
    ("node", 951, {"tourism": "museum", "name": "Музеј на Охрид", "name:de": "Ohrid Museum",
                   "name:en": "Ohrid Museum"}, "POINT(7.0060 50.0075)"),
    ("node", 952, {"tourism": "museum", "name": "Kennedybrücke Museum"}, "POINT(7.0062 50.0075)"),
    ("node", 953, {"tourism": "museum", "name": "Museum am Fluss", "alt_name": "Kennedy Bridge Museum"},
     "POINT(7.0064 50.0075)"),
    ("node", 954, {"tourism": "museum", "name": "Münchener Straße Museum"}, "POINT(7.0066 50.0075)"),
    ("node", 955, {"tourism": "museum", "name": "Altes Museum"}, "POINT(7.0068 50.0075)"),
    ("node", 956, {"tourism": "museum", "name": "Haus der Musik", "brand": "Altes Haus"},
     "POINT(7.0070 50.0075)"),
    # road and line numbers in "ref" (a ";" list on one road), a route whose name has no number (as a line), and a
    # longer number that must not match a shorter one
    ("way", 981, {"highway": "motorway", "ref": "A 555"}, "LINESTRING(7.0150 50.0080, 7.0170 50.0080)"),
    ("way", 982, {"highway": "secondary", "ref": "L 124;L183", "name": "Talweg"},
     "LINESTRING(7.0150 50.0085, 7.0170 50.0085)"),
    # (two bus routes as lines: the loader's contract test turns the fixture into OSM ways and nodes only)
    ("way", 983, {"route": "bus", "ref": "106", "name": "Linie Nord - Sued"},
     "LINESTRING(7.0150 50.0090, 7.0170 50.0090)"),
    ("way", 984, {"route": "bus", "ref": "1067", "name": "Linie West - Ost"},
     "LINESTRING(7.0150 50.0095, 7.0170 50.0095)"),
    # kiosks with opening hours: all week, Monday to Saturday with a lunch break, past midnight on
    # Fridays, closed on Sundays by a later rule, a comment, and none
    ("node", 971, {"shop": "kiosk", "opening_hours": "24/7"}, "POINT(7.0100 50.0020)"),
    ("node", 972, {"shop": "kiosk", "opening_hours": "Mo-Sa 08:00-12:00,14:00-18:00"}, "POINT(7.0102 50.0020)"),
    ("node", 973, {"shop": "kiosk", "opening_hours": "Fr,Sa 22:00-02:00"}, "POINT(7.0104 50.0020)"),
    ("node", 974, {"shop": "kiosk", "opening_hours": "Mo-Su 06:00-22:00; Su,PH off"}, "POINT(7.0106 50.0020)"),
    ("node", 975, {"shop": "kiosk", "opening_hours": "\"nach Vereinbarung\""}, "POINT(7.0108 50.0020)"),
    ("node", 976, {"shop": "kiosk"}, "POINT(7.0110 50.0020)"),
]


def admin_dsn():
    return os.environ.get(ENV)


def loaded_db():
    return os.environ.get(LOADED_ENV) or None


def config(dsn, name):
    """The app's connection settings for database `name` on the server of `dsn`."""
    parts = parse_dsn(make_dsn(dsn, dbname=name))
    return {
        "name": name,
        "user": parts.get("user"),
        "password": parts.get("password"),
        "host": parts.get("host", "127.0.0.1"),
        "port": parts.get("port", "5432"),
    }


def create(dsn):
    """Create the database and fill it. Returns its connection settings for the app's pool."""
    name = f"spot_qa_test_{uuid.uuid4().hex[:10]}"
    admin = psycopg2.connect(dsn, connect_timeout=10)
    admin.autocommit = True
    with admin.cursor() as cursor:
        cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    admin.close()

    test_dsn = make_dsn(dsn, dbname=name)
    connection = psycopg2.connect(test_dsn, connect_timeout=10)
    with connection, connection.cursor() as cursor:
        cursor.execute("CREATE EXTENSION IF NOT EXISTS postgis")
        cursor.execute(
            "CREATE TABLE planet (node_id bigint, primitive_type text, tags jsonb,"
            " geom geometry(Geometry, 4326))"
        )
        for primitive_type, node_id, tags, wkt in FEATURES:
            cursor.execute(
                "INSERT INTO planet VALUES (%s, %s, %s, ST_GeomFromText(%s, 4326))",
                (node_id, primitive_type, json.dumps(tags), wkt),
            )
        cursor.execute("CREATE INDEX ON planet USING gist (geom)")
        cursor.execute("ANALYZE planet")
    connection.close()

    return name, config(dsn, name)


def drop(dsn, name):
    admin = psycopg2.connect(dsn, connect_timeout=10)
    admin.autocommit = True
    with admin.cursor() as cursor:
        cursor.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
    admin.close()
