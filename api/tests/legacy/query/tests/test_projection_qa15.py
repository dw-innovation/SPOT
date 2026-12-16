"""The projection fits the place, and the area's size is measured on the spheroid.

`get_utm` returned zone "61" for longitude 180 (EPSG 32661 is the polar UPS north), ignored the
Norway and Svalbard zones, and refused areas beyond 84° N and 80° S; the area cap measured the
area in the UTM zone of its centre.
"""

import pytest

from lib.utils import get_utm
from tests.test_db_queries import leaf, node, run


@pytest.mark.parametrize("lon, lat, epsg", [
    (7.1, 50.7, 32632),         # Bonn
    (180, 10, 32660),           # was 32661
    (179.99, -10, 32760),
    (-180, 10, 32601),
    (5.3, 60.4, 32632),         # Bergen: Norway's zone 32, not 31
    (2.0, 60.4, 32631),         # west of it
    (15.6, 78.2, 32633),        # Longyearbyen, Svalbard
    (25.0, 79.0, 32635),
    (40.0, 80.0, 32637),
    (10.0, 86.0, 32661),        # UPS north
    (0.0, -85.0, 32761),        # UPS south
    (-58.0, -34.6, 32721),
])
def test_zones(lon, lat, epsg):
    assert get_utm(lon, lat) == epsg


@pytest.mark.parametrize("lon, lat", [(181, 0), (-180.5, 0), (0, 91), (0, -90.5)])
def test_out_of_range(lon, lat):
    with pytest.raises(ValueError):
        get_utm(lon, lat)


def test_db_a_polar_area_runs(db_client):
    box = {"type": "bbox", "bbox": [10.0, 86.0, 10.1, 86.02]}
    answer = run(db_client, [node(0, "cafe", leaf("amenity", "cafe"))], area=box)
    assert answer.status_code == 200, answer.get_json()


def test_db_the_cap_measures_on_the_spheroid(db_client, monkeypatch):
    # 0.8 x 0.6 degrees at 60° N: 2,957.1 km² on the spheroid, 2,955.1 km² in UTM zone 32
    box = {"type": "bbox", "bbox": [10.0, 60.0, 10.8, 60.6]}
    cafe = [node(0, "cafe", leaf("amenity", "cafe"))]
    monkeypatch.setenv("AREA_COUNT", "off")   # the cap itself; counting first is tested elsewhere
    monkeypatch.setenv("MAX_AREA", "2958")
    assert run(db_client, cafe, area=box).status_code == 200
    monkeypatch.setenv("MAX_AREA", "2956")
    answer = run(db_client, cafe, area=box)
    assert answer.status_code == 422 and answer.get_json()["message"] == "areaExceedsLimit"


@pytest.mark.parametrize("bbox", [
    [-180.0, -80.0, 180.0, 80.0],   # the whole width: a polygon whose edges meet, 0 km² as geography
    [-200.0, 10.0, 200.0, 11.0],    # a zoomed-out view, 400° wide
    [-179.0, 0.0, 179.0, 0.04],     # 358° wide: its long edges as great circles took the short way
    [-90.0, 0.0, 90.0, 1.0],        # exactly 180° wide: "Antipodal edge detected", a 500
])
def test_db_the_cap_holds_for_wide_boxes(db_client, bbox, monkeypatch):
    monkeypatch.setenv("AREA_COUNT", "off")
    answer = run(db_client, [node(0, "cafe", leaf("amenity", "cafe"))], area={"type": "bbox", "bbox": bbox})
    assert answer.status_code == 422 and answer.get_json()["message"] == "areaExceedsLimit", answer.get_json()
