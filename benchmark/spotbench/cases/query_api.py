"""Layer 4, the query API alone: invented queries against the stack's query API on the frozen extracts
(schema, error codes, units, names, areas, clusters), with the bug each case guards.

Expectations are relations that hold on any import of the extracts (two spellings of one distance
find the same ids; every name found contains the word; a swapped "contains" finds nothing), or
are read again from PostGIS, so a reimport does not break them; the few fixed objects are found by
SQL first.
"""

from __future__ import annotations

import json
import re

from e2e.lengths import parse_length

from . import CaseSkipped, case, check

BONN = [7.09, 50.725, 7.11, 50.74]          # the centre of Bonn: cafés, pharmacies, playgrounds
KOELN = [6.90, 50.90, 7.00, 51.00]
SKOPJE = [21.40, 41.98, 21.46, 42.01]
BONN_NORTH = [6.95, 50.75, 7.20, 50.85]     # Bonn's north and Troisdorf: buildings of 30 m
NEEDS = ("stack",)


def leaf(key, value, op="="):
    return {"key": key, "operator": op, "value": value}


def nwr(i, name, *filters, **extra):
    return {"id": i, "type": "nwr", "name": name, "filters": list(filters), **extra}


def imr(nodes, edges=(), bbox=BONN, area=None):
    return {"area": area or {"type": "bbox", "bbox": list(bbox)}, "nodes": list(nodes), "edges": list(edges)}


def cafes_near_pharmacies(distance: str) -> dict:
    return imr([nwr(0, "cafe", leaf("amenity", "cafe")), nwr(1, "pharmacy", leaf("amenity", "pharmacy"))],
               [{"source": 0, "target": 1, "type": "distance", "value": distance}])


def refused(ctx, path: str, query, code: str | None = None, status: int = 400) -> str:
    """The query is refused with `status`, as JSON, the message starting with `code` (when given)."""
    answer = ctx.query(path, query)
    body = answer.body if isinstance(answer.body, dict) else {}
    check(answer.status == status, f"{path} answered {answer.status} (expected {status}): {str(answer.body)[:160]}")
    check(body.get("status") == "error" and body.get("message"), f"{path}: not a JSON error: {str(answer.body)[:120]}")
    if code:
        check(body["message"].startswith(code), f"{path}: message {body['message'][:120]!r} (expected {code}: ...)")
    return body["message"]


def ids(answer: dict, name: str | None = None) -> set:
    if name is None:
        return set().union(*answer["ids"].values()) if answer["ids"] else set()
    return answer["ids"].get(name, set())


def features(answer: dict, name: str | None = None) -> list[dict]:
    return [f["properties"] for f in answer["results"]["features"]
            if name is None or f["properties"]["set_name"] == name]


def clean(text: str) -> str:
    return "".join(ch for ch in str(text).casefold() if ch.isalnum())


# -- the schema and the error answers -------------------------------------------------------------

@case("query-api-draft-with-display-name-and-spatial-term", layer=4, target="query API", bugs=("INF20",), needs=NEEDS)
def _(ctx):
    """A draft with an area by name, display_name and spatial_term validates (the fields the services send)."""
    draft = imr([nwr(0, "cafe", leaf("amenity", "cafe"), display_name="cafés"),
                 nwr(1, "pharmacy", leaf("amenity", "pharmacy"))],
                [{"source": 0, "target": 1, "type": "distance", "value": "100 m", "spatial_term": "near"}],
                area={"type": "area", "value": "Bonn"})
    answer = ctx.query("/validate-spot-query", draft)
    check(answer.status == 200, f"validate answered {answer.status}: {str(answer.body)[:160]}")


@case("query-api-schema-gaps-are-400s", layer=4, target="query API", bugs=("QA11",), needs=NEEDS)
def _(ctx):
    """Queries that ended in a 500 are 400s that name the field: empty group, empty name, cluster without name, minPoints 0, 3-number box."""
    cafe = leaf("amenity", "cafe")
    bad = {
        "an empty or-group": imr([nwr(0, "cafe", {"or": []})]),
        "an empty node name": imr([nwr(0, "", cafe)]),
        "a cluster without a name": imr([{"id": 0, "type": "cluster", "filters": [cafe], "minPoints": 2,
                                          "maxDistance": "50 m"}]),
        "minPoints 0": imr([{"id": 0, "type": "cluster", "name": "cafe", "filters": [cafe], "minPoints": 0,
                             "maxDistance": "50 m"}]),
        "a box of 3 numbers": imr([nwr(0, "cafe", cafe)], bbox=BONN[:3]),
        "no nodes": imr([]),
    }
    for what, query in bad.items():
        try:
            refused(ctx, "/run-spot-query", query)
        except AssertionError as error:
            raise AssertionError(f"{what}: {error}") from None
    cluster = imr([{"id": 0, "type": "cluster", "name": "cafe", "filters": [cafe], "minPoints": 3.0,
                    "maxDistance": "50 m"}])
    ctx.run(cluster)
    return f"{len(bad)} refused with a 400, minPoints 3.0 runs"


@case("query-api-checks-each-part-before-reading-it", layer=4, target="query API", bugs=("QA11",), needs=NEEDS)
def _(ctx):
    """A node without id or name and an edge to a node that is not there are 400s, not a TypeError's 500."""
    cafe = leaf("amenity", "cafe")
    refused(ctx, "/validate-spot-query", imr([{"type": "nwr", "filters": [cafe]}]))
    refused(ctx, "/validate-spot-query", imr([nwr(0, "cafe", cafe)], [{"source": 0, "target": 7, "type": "distance",
                                                                     "value": "50 m"}]))


@case("query-api-unrunnable-values-are-400s", layer=4, target="query API", bugs=("QA3",), needs=NEEDS)
def _(ctx):
    """A travel time, words around a distance and a height in words are 400 invalidDistance at validate and at run, not a 500 "empty query"."""
    for distance in ("5 minutes", "about 200 m", "-200 m"):
        for path in ("/validate-spot-query", "/run-spot-query"):
            refused(ctx, path, cafes_near_pharmacies(distance), "invalidDistance")
    tall = imr([nwr(0, "building", leaf("building", "***any***"), leaf("height", "tall", ">"))])
    refused(ctx, "/run-spot-query", tall)


@case("query-api-errors-are-json", layer=4, target="query API", bugs=("QA3",), needs=NEEDS)
def _(ctx):
    """An unknown route and a wrong method answer JSON with an errorType (not an HTML page)."""
    for method, path, status, kind in (("GET", "/no-such-route", 404, "notFound"),
                                       ("GET", "/run-spot-query", 405, "methodNotAllowed")):
        answer = ctx.query(path, None, method=method)
        check(answer.status == status and isinstance(answer.body, dict) and answer.body.get("errorType") == kind,
              f"{method} {path}: {answer.status} {str(answer.body)[:100]}")


@case("query-api-area-not-resolved", layer=4, target="query API", bugs=("TF-geometry",), needs=NEEDS)
def _(ctx):
    """An area sent by name only is a 400 "areaNotResolved: ..." (the testers' 422 'geometry'), and a schema error is one line."""
    refused(ctx, "/run-spot-query", imr([nwr(0, "cafe", leaf("amenity", "cafe"))],
                                        area={"type": "area", "value": "Bonn"}), "areaNotResolved")
    message = refused(ctx, "/run-spot-query", imr([nwr(0, "cafe", leaf("amenity", "cafe"))],
                                                  area={"type": "polygon", "value": 3}), "schemaInvalid")
    check("\n" not in message, f"the schema error has {message.count(chr(10)) + 1} lines")


# -- units and comparisons ------------------------------------------------------------------------

@case("query-api-one-distance-reading", layer=4, target="query API", bugs=("QA2",), needs=NEEDS)
def _(ctx):
    """'0,2 km', '200 m', '200 metres' and '656.168 ft' find the same cafés; '1,100 m' is 1100 m; '2 kilometres' runs."""
    base = ids(ctx.run(cafes_near_pharmacies("200 m")))
    check(base, "no café within 200 m of a pharmacy in the centre of Bonn")
    for spelling in ("0,2 km", "0.2 km", "200 metres", "656.168 ft"):
        check(ids(ctx.run(cafes_near_pharmacies(spelling))) == base, f"{spelling!r} finds other objects than '200 m'")
    check(ids(ctx.run(cafes_near_pharmacies("1,100 m"))) == ids(ctx.run(cafes_near_pharmacies("1100 m"))),
          "'1,100 m' is not 1100 m")
    ctx.run(cafes_near_pharmacies("2 kilometres"))
    return f"{len(base)} objects for every spelling"


def heights(answer, key="height"):
    return [parse_length(p["tags"].get(key)) for p in features(answer)]


@case("query-api-height-equals-in-metres", layer=4, target="query API", bugs=("QA1",), needs=NEEDS)
def _(ctx):
    """height = 30 m finds the buildings whose height tag reads 30 m (with or without its unit), and height = ***any*** runs as "has a height"."""
    query = imr([nwr(0, "building", leaf("building", "***any***"), leaf("height", "30 m"))], bbox=BONN_NORTH)
    found = heights(ctx.run(query))
    check(found, "no building with height 30 m north of Bonn")
    check(all(h is not None and abs(h - 30) < 1e-3 for h in found), f"heights found: {sorted(set(found))[:6]}")
    anyh = ctx.run(imr([nwr(0, "building", leaf("building", "***any***"), leaf("height", "***any***"))]))
    check(features(anyh) and all("height" in p["tags"] for p in features(anyh)),
          "height = ***any*** finds nothing, or buildings without a height")
    return f"{len(found)} buildings of 30 m"


@case("query-api-lengths-and-numbers-compare", layer=4, target="query API", bugs=("QA9",), needs=NEEDS)
def _(ctx):
    """> and < compare lengths in metres and other keys as numbers (negatives too); a unit on a count is a 400 invalidNumber."""
    tall = heights(ctx.run(imr([nwr(0, "building", leaf("building", "***any***"), leaf("height", "30 m", ">"))],
                               bbox=KOELN)))
    check(tall and all(h is not None and h > 30 for h in tall), f"> 30 m found heights {sorted(set(tall))[:5]}")
    under = ctx.run(imr([nwr(0, "underground", leaf("layer", "0", "<"))], bbox=KOELN))
    layers = [float(p["tags"]["layer"]) for p in features(under)]
    check(layers and all(v < 0 for v in layers), f"layer < 0 found {sorted(set(layers))[:5]}")
    refused(ctx, "/run-spot-query", imr([nwr(0, "building", leaf("building:levels", "1m", ">"))]), "invalidNumber")
    return f"{len(tall)} buildings over 30 m, {len(layers)} objects below ground"


@case("query-api-tag-number-with-thousands-comma", layer=4, target="query API", bugs=("QA1", "QA9"), needs=NEEDS)
def _(ctx):
    """A tag written '1,128' reads as 1128 m like a value (it read as 1.128): length > 1100 m finds it."""
    rows = ctx.sql("SELECT primitive_type || '/' || node_id AS id, ST_X(ST_PointOnSurface(geom)) AS x, "
                   "ST_Y(ST_PointOnSurface(geom)) AS y FROM planet WHERE tags->>'length' = '1,128' LIMIT 1")
    if not rows:
        raise CaseSkipped(f"no object with length=1,128 in {ctx.db}")
    x, y = rows[0]["x"], rows[0]["y"]
    answer = ctx.run(imr([nwr(0, "long", leaf("length", "1100 m", ">"))], bbox=[x - 0.01, y - 0.01, x + 0.01, y + 0.01]))
    check(rows[0]["id"] in ids(answer), f"{rows[0]['id']} (length=1,128) is not longer than 1100 m")


# -- values, names, contains, clusters ----------------------------------------------------------

@case("query-api-any-in-any-case-and-lists", layer=4, target="query API", bugs=("QA20",), needs=NEEDS)
def _(ctx):
    """***ANY*** is a presence test in any case, and cuisine = pizza (or PIZZA) matches 'italian;pizza'."""
    lower = ids(ctx.run(imr([nwr(0, "x", leaf("amenity", "restaurant"), leaf("cuisine", "***any***"))])))
    upper = ids(ctx.run(imr([nwr(0, "x", leaf("amenity", "restaurant"), leaf("cuisine", "***ANY***"))])))
    check(lower and lower == upper, f"***ANY*** finds {len(upper)}, ***any*** {len(lower)}")
    pizza = ctx.run(imr([nwr(0, "pizza", leaf("cuisine", "pizza"))], bbox=KOELN))
    listed = [p for p in features(pizza) if ";" in p["tags"].get("cuisine", "")]
    check(listed, "cuisine = pizza finds no 'a;pizza' list")
    check(ids(pizza) == ids(ctx.run(imr([nwr(0, "pizza", leaf("cuisine", "PIZZA"))], bbox=KOELN))),
          "cuisine = PIZZA finds other objects than pizza")
    return f"{len(lower)} restaurants with a cuisine, {len(listed)} pizza places in a list"


@case("query-api-names-in-any-script", layer=4, target="query API", bugs=("CAP-bug1",), needs=NEEDS)
def _(ctx):
    """name ~ 'Кафе' finds only objects with a name with Кафе (it matched every name), and 'Café' is not 'Cafe'.
    Since CAP-c5 a name test reads every name of the object (alt_name, name:<language>), so each name counts."""
    def all_names(tags):
        return [v for k, v in tags.items() if k in ("name", "alt_name", "official_name", "short_name", "old_name",
                                                   "int_name", "loc_name") or k.startswith("name:")]

    cyr = ctx.run(imr([nwr(0, "x", leaf("name", "Кафе", "~"))], bbox=SKOPJE))
    names = [p["tags"] for p in features(cyr)]
    check(names and all(any("кафе" in clean(n) for n in all_names(t)) for t in names),
          f"names found: {[t.get('name') for t in names if not any('кафе' in clean(n) for n in all_names(t))][:3]}")
    cafe = ctx.run(imr([nwr(0, "x", leaf("name", "Café", "~"))], bbox=KOELN))
    names2 = [p["tags"] for p in features(cafe)]
    check(names2 and all(any("café" in clean(n) for n in all_names(t)) for t in names2),
          f"Café also finds {[t.get('name') for t in names2 if not any('café' in clean(n) for n in all_names(t))][:3]}")
    return f"{len(names)} Кафе, {len(names2)} Café"


@case("query-api-names-by-other-name-start-end-and-spelling", layer=4, target="query API", bugs=("CAP-c5",), needs=NEEDS)
def _(ctx):
    """A name test also reads name:<language>, and 'Ma*' starts with, '*ma' ends with, ae/ä oe/ö ue/ü ss/ß are one."""
    def names_of(value, bbox):
        return [p["tags"] for p in features(ctx.run(imr([nwr(0, "x", leaf("name", value, "~"))], bbox=bbox)))]

    names = ("name", "alt_name", "official_name", "short_name", "old_name", "int_name", "loc_name")

    english = names_of("Museum of Macedonia", SKOPJE)             # the object's name is Cyrillic, its name:en is English
    check(any(t.get("name:en") == "Museum of Macedonia" and "Музеј" in t.get("name", "") for t in english),
          "a Cyrillic name is not found by its name:en")
    def any_name(tags, test):
        return any(test(clean(v)) for k, v in tags.items() if k in names or k.startswith("name:"))

    starts = names_of("Grundschule*", KOELN)
    check(starts and all(any_name(t, lambda n: n.startswith("grundschule")) for t in starts),
          f"'Grundschule*' found {[t.get('name') for t in starts if not any_name(t, lambda n: n.startswith('grundschule'))][:3]}")
    ends = names_of("*банка", SKOPJE)
    check(ends and all(any_name(t, lambda n: n.endswith("банка")) for t in ends),
          f"'*банка' found {[t.get('name') for t in ends if not any_name(t, lambda n: n.endswith('банка'))][:3]}")
    check(any("Kennedybrücke" in t.get("name", "") for t in names_of("Kennedybruecke", BONN)),
          "'Kennedybruecke' does not find Kennedybrücke")
    return f"{len(english)} by name:en, {len(starts)} start, {len(ends)} end"


@case("query-api-name-of-punctuation-only", layer=4, target="query API", bugs=("CAP-bug1",), needs=NEEDS)
def _(ctx):
    """name ~ '&' looks for '&' as written (cleaned to nothing it matched every name)."""
    found = ctx.run(imr([nwr(0, "x", leaf("name", "&", "~"))], bbox=KOELN))
    names = [p["tags"].get("name", "") for p in features(found)]
    check(names and all("&" in n for n in names), f"'&' also finds {[n for n in names if '&' not in n][:3]}")


@case("query-api-contains-keeps-its-direction", layer=4, target="query API", bugs=("CAP-bug4", "INF18"), needs=NEEDS)
def _(ctx):
    """Parks containing a playground are found; a playground "containing" a park finds nothing (it was read as intersects)."""
    park, playground = nwr(0, "park", leaf("leisure", "park")), nwr(1, "playground", leaf("leisure", "playground"))
    forward = ctx.run(imr([park, playground], [{"source": 0, "target": 1, "type": "contains"}], bbox=KOELN))
    check(ids(forward, "park"), "no park contains a playground in Köln")
    backward = ctx.run(imr([park, playground], [{"source": 1, "target": 0, "type": "contains"}], bbox=KOELN))
    check(not ids(backward, "playground"), f"{len(ids(backward, 'playground'))} playgrounds 'contain' a park")
    return f"{len(ids(forward, 'park'))} parks"


@case("query-api-cluster-over-mixed-tags", layer=4, target="query API", bugs=("CAP-bug3",), needs=NEEDS)
def _(ctx):
    """A cluster of benches or waste baskets is one row per group with at least minPoints members, whatever their tags."""
    cluster = {"id": 0, "type": "cluster", "name": "seat", "minPoints": 3, "maxDistance": "15 m",
               "filters": [{"or": [leaf("amenity", "bench"), leaf("amenity", "waste_basket")]}]}
    rows = features(ctx.run(imr([cluster], bbox=KOELN)))
    check(rows, "no cluster of benches and baskets in Köln")
    small = [r for r in rows if len(r.get("osm_ids") or []) < 3]
    check(not small, f"{len(small)} of {len(rows)} clusters have fewer than 3 members (split by tags)")
    members = [i for r in rows for i in r["osm_ids"]]
    check(len(members) == len(set(members)), "an object is in two clusters")
    mixed = sum(1 for r in rows if r.get("primitive_type") == "mixed" or not r.get("tags", {}).get("amenity"))
    return f"{len(rows)} clusters, {mixed} of mixed members"


@case("query-api-node-names-are-not-sql-names", layer=4, target="query API", bugs=("QA12",), needs=NEEDS)
def _(ctx):
    """Nodes named '__m' and '__row' (and two long names sharing 63 bytes) find what 'cafe' and 'pharmacy' find."""
    base = ctx.run(cafes_near_pharmacies("200 m"))
    check(ids(base, "cafe") and ids(base, "pharmacy"), "no café near a pharmacy to compare with")
    for a, b in (("__m", "__row"), ("x" * 63 + "cafe", "x" * 63 + "pharmacy")):
        query = cafes_near_pharmacies("200 m")
        query["nodes"][0]["name"], query["nodes"][1]["name"] = a, b
        got = ctx.run(query)
        check(ids(got, a) == ids(base, "cafe") and ids(got, b) == ids(base, "pharmacy"),
              f"nodes named {a[:8]!r}/{b[:8]!r} find {len(ids(got, a))}/{len(ids(got, b))}")


@case("query-api-sql-selects-set-id-once", layer=4, target="query API", bugs=("QA22",), needs=NEEDS)
def _(ctx):
    """The SQL of a one-node query selects set_id once."""
    answer = ctx.query("/get-pg-query", imr([nwr(0, "cafe", leaf("amenity", "cafe"))]))
    check(answer.status == 200 and isinstance(answer.body, str), f"get-pg-query answered {answer.status}")
    check(answer.body.count("AS set_id") == 1, f"set_id selected {answer.body.count('AS set_id')} times")


# -- areas --------------------------------------------------------------------------------------

@case("query-api-projection-fits-the-place", layer=4, target="query API", bugs=("QA15",), needs=NEEDS)
def _(ctx):
    """The SQL projects to the place's zone (60 at 179.9°, 32V in western Norway, UPS at the pole), and the whole width is over the area cap."""
    cafe = [nwr(0, "cafe", leaf("amenity", "cafe"))]
    for bbox, epsg in (([179.90, -40.01, 179.95, -40.0], 32760), ([5.30, 60.39, 5.35, 60.40], 32632),
                       ([10.0, 85.0, 10.1, 85.01], 32661)):
        sql = ctx.query("/get-pg-query", imr(cafe, bbox=bbox)).body
        used = set(re.findall(r"ST_Transform\([^,]+,\s*(\d+)\)", str(sql)))
        check(used == {str(epsg)}, f"box {bbox}: projected to {sorted(used)} (expected {epsg})")
    # the whole width is measured above the cap: with counting first (CAP-c3) a common object is refused
    refused(ctx, "/run-spot-query", imr([nwr(0, "bench", leaf("amenity", "bench"))], bbox=[-180.0, -80.0, 180.0, 80.0]),
            "areaExceedsLimit", status=422)


@case("query-api-box-tests-the-geometry", layer=4, target="query API", bugs=("QA14",), needs=NEEDS)
def _(ctx):
    """A box on the middle of a long road segment (no vertex inside) finds the road; a box inside its bounding box but far from it does not."""
    rows = ctx.sql("SELECT p.primitive_type || '/' || p.node_id AS id, p.tags->>'highway' AS h, "
                   "ST_X(ST_LineInterpolatePoint(s.geom, 0.5)) AS x, ST_Y(ST_LineInterpolatePoint(s.geom, 0.5)) AS y "
                   "FROM planet p, ST_DumpSegments(p.geom) s WHERE p.primitive_type = 'way' AND "
                   "GeometryType(p.geom) = 'LINESTRING' AND p.geom && ST_MakeEnvelope(7.0, 50.65, 7.2, 50.8, 4326) "
                   "AND p.tags ? 'highway' AND ST_Length(s.geom::geography) > 400 ORDER BY 1 LIMIT 1")
    check(rows, "no road segment over 400 m near Bonn")
    r, d = rows[0], 0.0003
    found = ctx.run(imr([nwr(0, "road", leaf("highway", r["h"]))], bbox=[r["x"] - d, r["y"] - d, r["x"] + d, r["y"] + d]))
    check(r["id"] in ids(found), f"{r['id']} is not found by a box on its middle")
    far = ctx.sql("SELECT p.primitive_type || '/' || p.node_id AS id, p.tags->>'highway' AS h, c.x, c.y FROM planet p, "
                  "LATERAL (VALUES (ST_XMin(p.geom), ST_YMin(p.geom)), (ST_XMin(p.geom), ST_YMax(p.geom))) AS c(x, y) "
                  "WHERE p.primitive_type = 'way' AND GeometryType(p.geom) = 'LINESTRING' AND "
                  "p.geom && ST_MakeEnvelope(7.0, 50.65, 7.2, 50.8, 4326) AND p.tags->>'highway' = 'primary' AND "
                  "ST_Distance(ST_SetSRID(ST_MakePoint(c.x, c.y), 4326)::geography, p.geom::geography) > 300 "
                  "ORDER BY 1 LIMIT 1")
    check(far, "no long diagonal road near Bonn")
    f = far[0]
    corner = ctx.run(imr([nwr(0, "road", leaf("highway", f["h"]))], bbox=[f["x"], f["y"], f["x"] + d, f["y"] + d]))
    check(f["id"] not in ids(corner), f"{f['id']} is found by a box 300 m away from it (its bounding box only)")


@case("query-api-wrapped-longitudes", layer=4, target="query API", bugs=("QA10",), needs=NEEDS)
def _(ctx):
    """A map view 360° to the east finds what the view itself finds, and a view across the date line runs (two boxes)."""
    cafe = [nwr(0, "cafe", leaf("amenity", "cafe"))]
    base = ids(ctx.run(imr(cafe)))
    shifted = ids(ctx.run(imr(cafe, bbox=[BONN[0] + 360, BONN[1], BONN[2] + 360, BONN[3]])))
    check(base and shifted == base, f"the view +360° finds {len(shifted)} of {len(base)}")
    ctx.run(imr(cafe, bbox=[179.8, -16.6, -179.8, -16.5]))


@case("query-api-feature-outline", layer=4, target="query API", bugs=("QA17",), needs=NEEDS)
def _(ctx):
    """An outline sent as a GeoJSON Feature or FeatureCollection finds what the bare geometry finds."""
    w, s, e, n = BONN
    polygon = {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}
    cafe = [nwr(0, "cafe", leaf("amenity", "cafe"))]

    def area(geometry):
        return {"type": "area", "value": "Bonn centre", "geometry": geometry}

    base = ids(ctx.run(imr(cafe, area=area(polygon))))
    check(base, "no café in the Bonn outline to compare with")
    feature = {"type": "Feature", "properties": {}, "geometry": polygon}
    for outline in (feature, {"type": "FeatureCollection", "features": [feature]}):
        check(ids(ctx.run(imr(cafe, area=area(outline)))) == base, f"a {outline['type']} finds other objects")
    return f"{len(base)} cafés each way"


@case("query-api-answer-without-the-outline", layer=4, target="query API", bugs=("QA21",), needs=NEEDS)
def _(ctx):
    """With RESPONSE_AREA=summary (the stack's setting) the answer's area has its box and centre, not the outline."""
    w, s, e, n = BONN
    polygon = {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}
    answer = ctx.run(imr([nwr(0, "cafe", leaf("amenity", "cafe"))], area={"type": "area", "value": "x", "geometry": polygon}))
    area = answer.get("area") or {}
    check("geometry" not in area and area.get("bbox"), f"the answer's area: {json.dumps(area)[:120]}")


@case("query-api-flexible-areas", layer=4, target="query API", bugs=("CAP-c3",), needs=NEEDS)
def _(ctx):
    """imr.v2: a circle around a point, a band along a line and several areas find what lies in them; an
    area by name only is a 400 areaNotResolved; a box larger than MAX_AREA with few objects runs (counted
    first), one with many is a 422 areaExceedsLimit with the counts."""
    cafe = nwr(0, "cafe", leaf("amenity", "cafe"))
    centre = [7.1, 50.735]
    circle = {"type": "circle", "value": "Bonn centre", "center": centre, "radius": "300 m"}
    in_circle = ctx.run(imr([cafe], area=circle))
    near = ctx.sql(
        "SELECT count(*) AS n FROM planet WHERE tags->>'amenity' = 'cafe' AND ST_DWithin(geom::geography, "
        f"ST_SetSRID(ST_MakePoint({centre[0]}, {centre[1]}), 4326)::geography, 299)")[0]["n"]
    check(len(ids(in_circle)) >= near > 0, f"the circle found {len(ids(in_circle))} cafes, {near} lie within 299 m")
    line = {"type": "LineString", "coordinates": [[7.09, 50.735], [7.11, 50.735]]}
    band = ctx.run(imr([cafe], area={"type": "along", "value": "a line", "geometry": line, "radius": "100 m"}))
    two = ctx.run(imr([cafe], area={"type": "areas", "areas": [circle, {**circle, "center": [6.958, 50.941]}]}))
    check(ids(in_circle) < ids(two), "the second circle (Köln) added no cafes")
    refused(ctx, "/run-spot-query", imr([cafe], area={"type": "circle", "value": "Bonn Hauptbahnhof", "radius": "1 km"}),
            "areaNotResolved")
    big = [5.8, 50.0, 8.6, 51.9]   # about 41,000 km², above MAX_AREA (5,000)
    rare = ctx.run(imr([nwr(0, "castle", leaf("historic", "castle"))], bbox=big), timeout=30)
    answer = ctx.query("/run-spot-query", imr([nwr(0, "bench", leaf("amenity", "bench"))], bbox=big))
    body = answer.body if isinstance(answer.body, dict) else {}
    check(answer.status == 422 and body.get("message") == "areaExceedsLimit" and body.get("counts", {}).get("bench", 0) > 1,
          f"benches in 41,000 km²: {answer.status} {str(answer.body)[:160]}")
    return (f"circle {len(ids(in_circle))}, band {len(ids(band))}, two circles {len(ids(two))} cafes; "
            f"{len(ids(rare))} castles in 41,000 km²; benches refused with counts")


@case("query-api-intersects", layer=4, target="query API", bugs=("CAP-c6",), needs=NEEDS)
def _(ctx):
    """An 'intersects' edge finds the roads and the rivers that share a point; every road found does cross a river
    found (checked with the database's own ST_Intersects), and the other direction is the same answer."""
    road, river = nwr(0, "road", leaf("highway", "***any***")), nwr(1, "river", leaf("waterway", "river"))
    small = [7.05, 50.70, 7.13, 50.75]      # fewer than the 500 rows a set is cut at, so both runs see the same rows
    cross = ctx.run(imr([road, river], [{"source": 0, "target": 1, "type": "intersects"}], bbox=small))
    back = ctx.run(imr([road, river], [{"source": 1, "target": 0, "type": "intersects"}], bbox=small))
    roads = ids(cross, "road")
    check(roads and roads == ids(back, "road"), f"roads {len(roads)} vs {len(ids(back, 'road'))} in the other direction")
    listed = "ARRAY[" + ", ".join("'" + r + "'" for r in sorted(roads)) + "]"
    bad = ctx.sql("SELECT count(*) AS n FROM planet s WHERE (s.primitive_type || '/' || s.node_id) = ANY(" + listed + ") "
                  "AND NOT EXISTS (SELECT 1 FROM planet r WHERE r.tags->>'waterway' = 'river' AND ST_Intersects(s.geom, r.geom))")[0]["n"]
    check(bad == 0, f"{bad} roads found do not meet a river")
    return f"{len(roads)} roads cross {len(ids(cross, 'river'))} rivers in a part of Bonn"


@case("query-api-finer-terms", layer=4, target="query API", bugs=("CAP-c8", "CAP-c9", "CAP-c10", "CAP-c11", "CAP-c13", "CAP-c14"),
      needs=NEEDS)
def _(ctx):
    """None within, at least so many, a size, the biggest n and a part of an area answer as the database does: every
    cafe found has no pharmacy within 200 m (checked with ST_DWithin), the cafes found are the others' complement, the
    3 biggest parks are the biggest by area, and the north part of a box holds only objects in its northern half."""
    cafe, pharmacy = nwr(0, "cafe", leaf("amenity", "cafe")), nwr(1, "pharmacy", leaf("amenity", "pharmacy"))
    small = [7.05, 50.70, 7.13, 50.75]
    near = ctx.run(imr([cafe, pharmacy], [{"source": 0, "target": 1, "type": "distance", "value": "200 m"}], bbox=small))
    none = ctx.run(imr([cafe, pharmacy], [{"source": 0, "target": 1, "type": "distance", "value": "200 m",
                                           "negate": True}], bbox=small))
    all_cafes = ctx.run(imr([cafe], [], bbox=small))
    with_pharmacy, without = ids(near, "cafe"), ids(none, "cafe")
    check(without and not (without & with_pharmacy), "a cafe is both with and without a pharmacy within 200 m")
    check(without | with_pharmacy == ids(all_cafes, "cafe"), "the cafes with and without do not make all the cafes")
    check(not ids(none, "pharmacy"), "the pharmacies of an absence are results")
    park = nwr(0, "park", leaf("leisure", "park"))
    top = ctx.run(imr([{**park, "top": {"n": 3, "by": "area"}}], [], bbox=small))
    check(len(ids(top, "park")) == 3, f"{len(ids(top, 'park'))} parks for the 3 biggest")
    big = ctx.run(imr([{**park, "size": {"min_area": "5 ha"}}], [], bbox=small))
    listed = "ARRAY[" + ", ".join("'" + r + "'" for r in sorted(ids(big, "park"))) + "]"
    small_ones = ctx.sql("SELECT count(*) AS n FROM planet WHERE (primitive_type || '/' || node_id) = ANY(" + listed + ") "
                         "AND ST_Area(geom::geography) < 49000")[0]["n"]
    check(ids(big, "park") and small_ones == 0, f"{small_ones} parks below 5 ha among the {len(ids(big, 'park'))} found")
    outline = {"type": "Polygon", "coordinates": [[[small[0], small[1]], [small[2], small[1]], [small[2], small[3]],
                                                   [small[0], small[3]], [small[0], small[1]]]]}
    north = ctx.run(imr([cafe], [], area={"type": "area", "value": "a box", "geometry": outline, "part": "north"}))
    inside = "ARRAY[" + ", ".join("'" + r + "'" for r in sorted(ids(north, "cafe"))) + "]"
    south_only = ctx.sql("SELECT count(*) AS n FROM planet WHERE (primitive_type || '/' || node_id) = ANY(" + inside + ") "
                         f"AND NOT ST_Intersects(geom, ST_MakeEnvelope({small[0]}, {(small[1] + small[3]) / 2}, "
                         f"{small[2]}, {small[3]}, 4326))")[0]["n"]
    check(ids(north, "cafe") and south_only == 0, f"{south_only} cafes of the north part lie in the south")
    return (f"{len(without)} cafes without a pharmacy within 200 m of {len(ids(all_cafes, 'cafe'))}, "
            f"{len(ids(big, 'park'))} parks of 5 ha or more, {len(ids(north, 'cafe'))} in the north part")


@case("query-api-opening-hours", layer=4, target="query API", bugs=("CAP-c4",), needs=NEEDS)
def _(ctx):
    """opening_hours = "open now" (the stack's pinned Monday 10:30), "open sunday 10:00" and "open sunday" find the
    objects whose tag says so, read by the database's own spot_open_at; a need the API cannot read is a 400
    invalidOpeningHours; "24/7" stays a plain equality."""
    def pharmacies(value):
        return ctx.run(imr([nwr(0, "pharmacy", leaf("amenity", "pharmacy"), leaf("opening_hours", value))]))
    now, sunday10, sunday = pharmacies("open now"), pharmacies("open sunday 10:00"), pharmacies("open sunday")
    anyhours = ctx.run(imr([nwr(0, "pharmacy", leaf("amenity", "pharmacy"), leaf("opening_hours", "***any***"))]))
    check(len(ids(now)) > 0 and ids(now) <= ids(anyhours), f"open now: {len(ids(now))} of {len(ids(anyhours))} with hours")
    check(ids(sunday10) <= ids(sunday) <= ids(anyhours) and len(ids(sunday10)) < len(ids(now)),
          f"Sunday 10:00 {len(ids(sunday10))}, Sunday {len(ids(sunday))}, Monday 10:30 {len(ids(now))}")
    rows = ctx.sql("SELECT count(*) AS n FROM planet WHERE tags->>'opening_hours' = '24/7'")[0]["n"]
    plain = pharmacies("24/7")
    check(len(ids(plain)) <= rows, "24/7 stayed a plain equality")
    refused(ctx, "/run-spot-query", imr([nwr(0, "pharmacy", leaf("opening_hours", "open sometime"))]), "invalidOpeningHours")
    return f"open now {len(ids(now))}, Sunday 10:00 {len(ids(sunday10))}, Sunday {len(ids(sunday))} pharmacies of {len(ids(anyhours))}"


@case("query-api-answers-in-time", layer=4, target="query API", needs=NEEDS)
def _(ctx):
    """Health answers within 2 s and a small search within 5 s (the frontend's routes stop at 60 s)."""
    health = ctx.query("/health", None, auth=False, method="GET")
    check(health.status == 200 and health.seconds < 2, f"/health {health.status} in {health.seconds:.1f} s")
    started = ctx.query("/run-spot-query", cafes_near_pharmacies("200 m"))
    check(started.status == 200 and started.seconds < 5, f"a small search took {started.seconds:.1f} s")
    return f"health {health.seconds:.2f} s, search {started.seconds:.2f} s"
