"""An "intersects" edge: two objects that meet or cross (a street that crosses a river, two streets at a
corner, a bridge over a river), without direction.

The schema tests need no database; the `db_` tests run on the invented features of `tests/pg_fixture.py`:
street 711 crosses river 705, street 712 is far from every river.
"""

import copy

import pytest
from jsonschema.exceptions import ValidationError

from lib import imr_schema
from lib.utils import clean_spot_query
from tests.conftest import CAFE
from tests.pg_fixture import BOX
from tests.test_db_queries import found, leaf, node, run

STREET = node(0, "street", leaf("highway", "residential"))
RIVER = node(1, "river", leaf("waterway", "river"))
EDGE = {"source": 0, "target": 1, "type": "intersects"}


def doc(edges):
    return {"area": {"type": "bbox", "bbox": BOX}, "nodes": [copy.deepcopy(CAFE), dict(copy.deepcopy(CAFE), id=1, name="b")],
            "edges": edges}


def test_the_schema_takes_an_intersects_edge():
    imr_schema.check_resolved(doc([{"source": 0, "target": 1, "type": "intersects", "spatial_term": "crossing"}]))


def test_the_schema_still_refuses_an_unknown_edge():
    with pytest.raises(ValidationError):
        imr_schema.check_resolved(doc([{"source": 0, "target": 1, "type": "crosses"}]))


def test_an_intersects_edge_has_no_direction():
    query = {"nodes": [STREET, RIVER], "edges": [{"source": 1, "target": 0, "type": "intersects"}]}
    edge = clean_spot_query(query)["edges"][0]
    assert (edge["source"], edge["target"]) == (0, 1)


def test_db_a_street_that_crosses_the_river(db_client):
    # 711 crosses river 705; 712 is nowhere near; the river 706 is not crossed
    assert found(run(db_client, [STREET, RIVER], [EDGE])) == {"street": {"way/711"}, "river": {"way/705"}}


def test_db_the_same_in_the_other_direction(db_client):
    edge = {"source": 1, "target": 0, "type": "intersects"}
    assert found(run(db_client, [STREET, RIVER], [edge])) == {"street": {"way/711"}, "river": {"way/705"}}


def test_db_a_distance_is_not_a_crossing(db_client):
    # within 5 km both streets are near a river: a distance edge finds what a crossing does not
    near = [{"source": 0, "target": 1, "type": "distance", "value": "5 km"}]
    assert found(run(db_client, [STREET, RIVER], near))["street"] == {"way/711", "way/712"}
