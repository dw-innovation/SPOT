"""A map-view search finds what is in the view, not what has its bounding box there.

A box was tested with `geom && box`, which compares bounding boxes, so a long road or river
whose bounding box reached into the view came back although it never entered it.
"""

from tests.pg_fixture import BOX
from tests.test_db_queries import found, leaf, node, run

CANAL = [node(0, "canal", leaf("waterway", "canal"))]


def test_db_a_line_outside_the_box_is_not_found(db_client):
    # canal 704 bends around the box's north-east corner
    assert found(run(db_client, CANAL)) == {}


def test_db_a_line_in_the_box_is_found(db_client):
    box = {"type": "bbox", "bbox": [BOX[0], BOX[1], 7.030, 50.012]}
    assert found(run(db_client, CANAL, area=box)) == {"canal": {"way/704"}}


def test_db_points_in_the_box_are_unchanged(db_client):
    assert found(run(db_client, [node(0, "cafe", leaf("amenity", "cafe"))])) == {
        "cafe": {"node/101", "node/102", "node/103"}}
