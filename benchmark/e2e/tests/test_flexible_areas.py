"""CAP-c3: the harness looks up a circle, a band along a line and several areas as the frontend's
resolveFlexibleArea (src/lib/areaResolve.ts) does, the gold reads them with its own SQL, and the scorer
compares them. Invented Nominatim answers in a temporary cache."""

import pytest

from e2e import gold
from e2e.geocode import GeocodeCache, GeocodeCacheMiss, first_line, first_point, parse_coordinates
from e2e.score import same_flexible_area

LINE = {"type": "MultiLineString", "coordinates": [[[7.0, 50.8], [7.1, 50.82]], [[7.1, 50.82], [7.2, 50.85]]]}
OUTLINE = {"type": "Polygon", "coordinates": [[[7.0, 50.7], [7.2, 50.7], [7.2, 50.8], [7.0, 50.7]]]}
ANSWERS = {
    "Sieg": [{"lat": "50.79", "lon": "7.67", "class": "place", "type": "hamlet",
              "geojson": {"type": "Point", "coordinates": [7.67, 50.79]}},
             {"lat": "50.8", "lon": "7.2", "class": "waterway", "type": "river", "geojson": LINE}],
    "Musterweg 1, Bonn": [{"lat": "50.73", "lon": "7.09", "class": "place", "type": "house",
                           "geojson": {"type": "Point", "coordinates": [7.09, 50.73]}}],
    "Bonn": [{"lat": "50.73", "lon": "7.1", "class": "boundary", "type": "administrative", "osm_type": "relation",
              "osm_id": 1, "display_name": "Bonn, Germany", "geojson": OUTLINE}],
    "Siegburg": [{"lat": "50.79", "lon": "7.2", "class": "boundary", "type": "administrative", "osm_type": "relation",
                  "osm_id": 2, "display_name": "Siegburg, Germany", "geojson": OUTLINE}],
}


@pytest.fixture
def cache(tmp_path):
    found = GeocodeCache(tmp_path)
    for name, results in ANSWERS.items():
        found.store(name, results)
    return found


def test_coordinates_points_and_lines():
    assert parse_coordinates("50.7374, 7.0982") == [7.0982, 50.7374]
    assert parse_coordinates("Musterweg 1, Bonn") is None
    assert first_point(ANSWERS["Musterweg 1, Bonn"]) == [7.09, 50.73]
    assert first_line(ANSWERS["Sieg"]) == LINE      # the river, not the hamlet Nominatim ranks first


def test_the_harness_resolves_each_kind(cache):
    circle, info = cache.resolve({"type": "circle", "value": "50.7374, 7.0982", "radius": "500 m"})
    assert circle["center"] == [7.0982, 50.7374] and info["source"] == "coordinates"
    circle, _ = cache.resolve({"type": "circle", "value": "Musterweg 1, Bonn", "radius": "1 km"})
    assert circle["center"] == [7.09, 50.73]
    band, _ = cache.resolve({"type": "along", "value": "Sieg", "radius": "300 m"})
    assert band["geometry"] == LINE
    several, info = cache.resolve({"type": "areas", "areas": [{"type": "area", "value": "Bonn"},
                                                              {"type": "area", "value": "Siegburg"}]})
    assert [p["value"] for p in several["areas"]] == ["Bonn, Germany", "Siegburg, Germany"]
    assert [p["osm"] for p in info["parts"]] == ["relation/1", "relation/2"]
    with pytest.raises(GeocodeCacheMiss):
        cache.resolve({"type": "along", "value": "Invented River", "radius": "1 km"})


def test_the_gold_reads_them_with_its_own_sql(cache):
    assert gold.imr_area_of({"type": "areas", "values": ["Bonn", "Siegburg"]}) == {
        "type": "areas", "areas": [{"type": "area", "value": "Bonn"}, {"type": "area", "value": "Siegburg"}]}
    case = {"query": {"area": {"type": "circle", "value": "50.7374, 7.0982", "radius": "2 km"}}}
    text, utm = gold.area_sql(case, cache)
    assert "ST_MakePoint(7.0982, 50.7374)" in text and "2000.0" in text and "quad_segs=64" in text and utm == 32632
    case = {"query": {"area": {"type": "areas", "values": ["Bonn", "Siegburg"]}}}
    text, _ = gold.area_sql(case, cache)
    assert text.startswith("ST_Union(ARRAY[") and text.count("ST_GeomFromGeoJSON") == 2


def test_the_scorer_compares_place_and_radius():
    class Ctx:
        def osm(self, name):
            return None
    circle = {"type": "circle", "value": "Siegburg", "radius": "2 km"}
    assert same_flexible_area({**circle, "radius": "2000 m"}, circle, Ctx())
    assert not same_flexible_area({**circle, "radius": "3 km"}, circle, Ctx())
    several = {"type": "areas", "areas": [{"type": "area", "value": "Bonn"}, {"type": "area", "value": "Siegburg"}]}
    assert same_flexible_area({"type": "areas", "areas": several["areas"][::-1]}, several, Ctx())
