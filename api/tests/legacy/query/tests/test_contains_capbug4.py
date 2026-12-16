"""Edge "contains" has a direction, and the inside is the inside.

"contains" was a symmetric ST_Intersects, and `clean_spot_query` swapped every edge to
source < target: a playground that only overlapped the park counted as in it, and "a
playground containing a park" found the same as "a park containing a playground". Now the
source covers the target (ST_Covers, its boundary included) and the edge keeps its direction.
"""

from lib.utils import clean_spot_query
from tests.test_db_queries import found, leaf, node, run

PARK = node(0, "park", leaf("leisure", "park"))
PLAYGROUND = node(1, "playground", leaf("leisure", "playground"))


def test_clean_keeps_the_direction_of_contains_only():
    query = {"nodes": [PLAYGROUND, PARK], "edges": [
        {"source": 1, "target": 0, "type": "contains"},
        {"source": 3, "target": 2, "type": "distance", "value": "50 m"}]}
    edges = clean_spot_query(query)["edges"]
    assert [(e["source"], e["target"], e["type"]) for e in edges] == [(1, 0, "contains"), (2, 3, "distance")]
    assert [n["id"] for n in query["nodes"]] == [0, 1]


def test_db_a_park_contains_the_playground_inside_it_only(db_client):
    edges = [{"source": 0, "target": 1, "type": "contains"}]
    # way 603 overlaps the park's edge: not inside
    assert found(run(db_client, [PARK, PLAYGROUND], edges)) == {"park": {"way/501"}, "playground": {"node/601"}}


def test_db_the_direction_counts(db_client):
    # a playground containing a park: none here, whichever id the container has
    edges = [{"source": 1, "target": 0, "type": "contains"}]
    assert found(run(db_client, [PARK, PLAYGROUND], edges)) == {}
    park, playground = dict(PARK, id=1), dict(PLAYGROUND, id=0)
    edges = [{"source": 1, "target": 0, "type": "contains"}]
    assert found(run(db_client, [playground, park], edges)) == {"park": {"way/501"}, "playground": {"node/601"}}


def test_db_an_object_on_the_boundary_is_contained(db_client):
    # ST_Covers, not ST_Within: a waste basket on the park's outline is in the park
    basket = node(1, "waste basket", leaf("amenity", "waste_basket"))
    edges = [{"source": 0, "target": 1, "type": "contains"}]
    assert found(run(db_client, [PARK, basket], edges)) == {"park": {"way/501"}, "waste basket": {"node/604"}}
