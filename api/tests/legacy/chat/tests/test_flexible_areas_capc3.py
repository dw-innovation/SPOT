"""Flexible areas in the chat.

Besides a named place and the visible map, the chat's query can say: everything within a radius of
an address, coordinates or a town (`circle`), everything within a radius along a named road or river
(`along`), and several places at once (`areas`). The frontend turns them into imr.v2's areas of the
same names and looks the places up.
"""

import pytest

from spot_chat.compare import canon_area
from spot_chat.query import QueryError, area_names, build_query, describe_area, empty_query, normalize_area
from spot_chat.tools import AREA_SCHEMA, execute_tool, tool_specs

CAFE = {"id": 0, "name": "cafe"}


def test_a_circle_around_a_point():
    area = normalize_area({"type": "circle", "value": "Hauptstraße 5, Bonn", "radius": "2 kilometers"})
    assert area == {"type": "circle", "value": "Hauptstraße 5, Bonn", "radius": "2 km"}
    assert describe_area(area) == "within 2 km of Hauptstraße 5, Bonn"


def test_a_band_along_a_line():
    area = normalize_area({"type": "along", "value": "Ahr", "radius": "300 meters"})
    assert area == {"type": "along", "value": "Ahr", "radius": "300 m"}


def test_several_places():
    area = normalize_area({"type": "areas", "values": ["Bonn", "Siegburg", "Bonn"]})
    assert area == {"type": "areas", "values": ["Bonn", "Siegburg"]}
    assert area_names(area) == ["Bonn", "Siegburg"]
    assert describe_area(area) == "Bonn and Siegburg"
    # one place is a plain named area
    assert normalize_area({"type": "areas", "values": ["Bonn"]}) == {"type": "area", "value": "Bonn"}


@pytest.mark.parametrize("raw, words", [
    ({"type": "circle", "value": "Bonn"}, "needs a radius"),
    ({"type": "circle", "radius": "2 km"}, "needs a value"),
    ({"type": "along", "value": "Rhein", "radius": "5 minutes"}, "the area radius"),
    ({"type": "circle", "value": "Bonn", "radius": "0 m"}, "more than 0"),
    ({"type": "areas", "values": "Bonn, Siegburg"}, "list of place names"),
    ({"type": "areas", "values": [f"Town {i}" for i in range(11)]}, "at most 10"),
    ({"type": "polygon", "value": "x"}, "unknown area type"),
])
def test_what_the_tools_refuse(raw, words):
    with pytest.raises(QueryError, match=words):
        normalize_area(raw)


def test_today_areas_are_unchanged():
    assert normalize_area({"type": "area", "value": "Bonn"}) == {"type": "area", "value": "Bonn"}
    assert normalize_area({"type": "bbox"}) == {"type": "bbox"}
    assert normalize_area({"type": "bbox", "value": "Bonn"}) == {"type": "area", "value": "Bonn"}


def test_the_tools_take_the_new_kinds():
    query, result = execute_tool(empty_query(), "new_query", {
        "area": {"type": "circle", "value": "50.7374, 7.0982", "radius": "500 m"},
        "entities": [CAFE], "relations": []})
    assert result.ok, result.message
    assert query["area"] == {"type": "circle", "value": "50.7374, 7.0982", "radius": "500 m"}
    query, result = execute_tool(query, "set_area", {"type": "areas", "values": ["Bonn", "Siegburg"]})
    assert result.ok and result.message == "Area set to Bonn and Siegburg."
    assert query["area"] == {"type": "areas", "values": ["Bonn", "Siegburg"]}
    query, result = execute_tool(query, "set_area", {"type": "along", "value": "Sieg", "radius": "200 m"})
    assert result.ok and result.message == "Area set to within 200 m of Sieg."


def test_the_area_schema_names_the_kinds_and_keeps_landmarks_entities():
    kinds = AREA_SCHEMA["properties"]["type"]["enum"]
    assert kinds == ["bbox", "area", "circle", "along", "areas"]
    note = AREA_SCHEMA["properties"]["type"]["description"]
    assert "stays an entity with a distance relation" in note and "each other" in note
    set_area = next(s for s in tool_specs() if s["function"]["name"] == "set_area")
    assert {"radius", "values"} <= set(set_area["function"]["parameters"]["properties"])


def test_a_query_sent_back_by_a_client_keeps_its_area():
    query = build_query({"type": "along", "value": "Ahr", "radius": "300 m"}, [CAFE], [])
    assert query["area"]["type"] == "along"


def test_the_comparison_reads_the_new_kinds():
    assert canon_area({"type": "areas", "values": ["Siegburg", "Bonn"]}) == \
        canon_area({"type": "areas", "values": ["bonn", "siegburg"]})
    assert canon_area({"type": "circle", "value": "Bonn", "radius": "2 km"}) != \
        canon_area({"type": "circle", "value": "Bonn", "radius": "3 km"})
    assert canon_area({"type": "circle", "value": "Bonn", "radius": "2 km"}) != canon_area({"type": "area", "value": "Bonn"})
