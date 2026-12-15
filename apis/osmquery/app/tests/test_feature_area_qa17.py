"""A GeoJSON Feature as the area's outline.

Geocoders and map tools hand out Features; the API takes a geometry. A Feature reached
PostGIS and failed there (a 500 "invalid GeoJson representation"), a FeatureCollection failed
in shapely; since the schema both are a 400. Now the geometry is taken out of the
Feature, and a collection of polygons becomes one MultiPolygon.
"""

import copy

import pytest

from lib.utils import unwrap_area_feature
from tests.pg_fixture import WEST
from tests.test_db_queries import found, leaf, node, run

CAFE = [node(0, "cafe", leaf("amenity", "cafe"))]
EAST = {"type": "Polygon", "coordinates": [[[7.010, 50.000], [7.020, 50.000], [7.020, 50.010],
                                            [7.010, 50.010], [7.010, 50.000]]]}


def feature(geometry):
    return {"type": "Feature", "properties": {"name": "Invented"}, "geometry": copy.deepcopy(geometry)}


def area(geometry):
    return {"type": "area", "value": "Invented", "geometry": geometry}


def test_unwrap_shapes():
    assert unwrap_area_feature({"area": area(feature(WEST))})["area"]["geometry"] == WEST
    one = {"type": "FeatureCollection", "features": [feature(WEST)]}
    assert unwrap_area_feature({"area": area(one)})["area"]["geometry"] == WEST
    two = {"type": "FeatureCollection", "features": [feature(WEST), feature(EAST)]}
    merged = unwrap_area_feature({"area": area(two)})["area"]["geometry"]
    assert merged == {"type": "MultiPolygon", "coordinates": [WEST["coordinates"], EAST["coordinates"]]}


@pytest.mark.parametrize("query", [
    {"area": area(WEST)}, {"area": {"type": "bbox", "bbox": [0, 0, 1, 1]}}, {"area": area(None)},
    {"area": area({"type": "Feature", "geometry": None})}, {}, [], None,
])
def test_anything_else_is_left_alone(query):
    before = copy.deepcopy(query)
    assert unwrap_area_feature(query) == before


def test_db_a_feature_runs_like_its_geometry(db_client):
    assert found(run(db_client, CAFE, area=area(feature(WEST)))) == {"cafe": {"node/101"}}


def test_db_a_feature_collection(db_client):
    one = {"type": "FeatureCollection", "features": [feature(WEST)]}
    assert found(run(db_client, CAFE, area=area(one))) == {"cafe": {"node/101"}}
    two = {"type": "FeatureCollection", "features": [feature(WEST), feature(EAST)]}
    assert found(run(db_client, CAFE, area=area(two))) == {"cafe": {"node/101", "node/102", "node/103"}}


def test_validate_takes_a_feature(client):
    body = {"area": area(feature(WEST)), "nodes": copy.deepcopy(CAFE), "edges": []}
    assert client.post("/validate-spot-query", json=body).status_code == 200
