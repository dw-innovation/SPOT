"""Replay finding: "X at Y" built as "Y contains X". 'at' is SPOT's spatial term (100 m)."""

from __future__ import annotations

from spot_chat.coverage import wrong_contains
from spot_chat.query import build_query


def _query(relation):
    return build_query({"type": "area", "value": "Bonn"},
                       [{"name": "parking space", "type": "nwr"}, {"name": "gas station", "type": "nwr"}], [relation])


def test_at_built_as_contains_is_named():
    notes = wrong_contains("parking spaces at a gas station in Bonn",
                           _query({"source": 1, "target": 0, "type": "contains"}))
    assert len(notes) == 1 and "'at'" in notes[0]


def test_at_as_a_distance_and_a_real_contains_are_left_alone():
    assert wrong_contains("parking spaces at a gas station in Bonn",
                          _query({"source": 0, "target": 1, "type": "distance", "spatial_term": "at"})) == []
    assert wrong_contains("parking spaces inside a gas station in Bonn",
                          _query({"source": 1, "target": 0, "type": "contains"})) == []
