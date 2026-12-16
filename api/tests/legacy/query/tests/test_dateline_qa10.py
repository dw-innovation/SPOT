"""A map view across the date line.

After panning across the date line the map sends longitudes beyond ±180, which failed
("Longitude out of range"); and a box across the line, written west edge east of the east
edge, was read as the 358° between them. Now longitudes are wrapped and such a box is the two
boxes on either side of the line.
"""

import pytest

from lib.utils import split_box, wrap_longitude
from tests.test_db_queries import found, leaf, node, run


@pytest.mark.parametrize("lon, wrapped", [(190, -170), (-185, 175), (180, 180), (-180, -180), (540, -180), (7, 7)])
def test_wrap(lon, wrapped):
    assert wrap_longitude(lon) == wrapped


@pytest.mark.parametrize("bbox, boxes, centre", [
    ([7.0, 50.0, 7.2, 50.1], [[7.0, 50.0, 7.2, 50.1]], (7.1, 50.05)),
    ([170, 0, 190, 10], [[170, 0, 180, 10], [-180, 0, -170, 10]], (180, 5)),
    ([170, 0, -170, 10], [[170, 0, 180, 10], [-180, 0, -170, 10]], (180, 5)),
    ([-190, 0, -170, 10], [[170, 0, 180, 10], [-180, 0, -170, 10]], (-180, 5)),
    ([365, 0, 367, 1], [[5, 0, 7, 1]], (6, 0.5)),
    ([-200, -10, 200, 10], [[-180, -10, 180, 10]], (0, 0)),
    ([175, 0, 180, 1], [[175, 0, 180, 1]], (177.5, 0.5)),
])
def test_split(bbox, boxes, centre):
    got, lon, lat = split_box(bbox)
    assert got == boxes
    assert (lon, lat) == pytest.approx(centre)


@pytest.mark.parametrize("bbox", [[0, 10, 1, 5], [0, -95, 1, 0], [0, 0, 1, 91]])
def test_bad_latitudes(bbox):
    with pytest.raises(ValueError):
        split_box(bbox)


FERRY = [node(0, "ferry terminal", leaf("amenity", "ferry_terminal"))]


@pytest.mark.parametrize("bbox", [
    [179.99, -16.6, 180.01, -16.4],     # panned east across the line
    [-180.01, -16.6, -179.99, -16.4],   # panned west
    [179.99, -16.6, -179.99, -16.4],    # wrapped, west edge east of the east edge
])
def test_db_a_view_across_the_date_line(db_client, bbox):
    answer = run(db_client, FERRY, area={"type": "bbox", "bbox": bbox})
    assert found(answer) == {"ferry terminal": {"node/921", "node/922"}}


def test_db_a_view_beside_the_date_line_is_unchanged(db_client):
    answer = run(db_client, FERRY, area={"type": "bbox", "bbox": [179.99, -16.6, 180.0, -16.4]})
    assert found(answer) == {"ferry terminal": {"node/921"}}


def test_db_bad_latitudes_are_an_area_error(db_client):
    answer = run(db_client, FERRY, area={"type": "bbox", "bbox": [0, 10, 1, 5]})
    assert answer.status_code == 422 and answer.get_json()["errorType"] == "areaInvalid"
