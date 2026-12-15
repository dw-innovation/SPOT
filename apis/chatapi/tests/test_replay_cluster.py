"""Replay finding: "a water taxi and two war memorials, each 0.25 mi apart" got the distance
only as the cluster's spacing, and no relation to the other object."""

from __future__ import annotations

from spot_chat.coverage import unrelated_to_cluster
from spot_chat.query import build_query

ENTITIES = [{"name": "ferry terminal", "type": "nwr"},
            {"name": "bench", "type": "cluster", "minPoints": 3, "maxDistance": "80 m"}]


def test_an_object_left_out_of_the_clusters_distance_is_named():
    query = build_query({"type": "bbox"}, ENTITIES, [])
    notes = unrelated_to_cluster("a ferry terminal and three benches, each 80 m apart", query)
    assert len(notes) == 1 and "entity 0 (ferry terminal)" in notes[0] and "cluster 1" in notes[0]


def test_a_related_object_or_a_plain_list_is_left_alone():
    related = build_query({"type": "bbox"}, ENTITIES, [{"source": 0, "target": 1, "type": "distance", "value": "80 m"}])
    assert unrelated_to_cluster("a ferry terminal and three benches, each 80 m apart", related) == []
    plain = build_query({"type": "bbox"}, ENTITIES, [])
    # no "each" / "all" / "apart": the distance is the benches' own
    assert unrelated_to_cluster("a ferry terminal, and three benches within 80 m", plain) == []
