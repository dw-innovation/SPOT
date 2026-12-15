"""RM pkg5: a property SPOT's table does not have is refused by the tools, with the closest
properties, because the frontend would look it up in the tag search and filter by the wrong
tags (or fail after the chat has answered)."""

from __future__ import annotations

import pytest

from spot_chat.descriptors import get_descriptors
from spot_chat.query import build_query
from spot_chat.tools import execute_tool

pytestmark = pytest.mark.skipif(get_descriptors() is None, reason="descriptor table not present")


def _query(properties=None):
    entity = {"name": "hotel", "type": "nwr", **({"properties": properties} if properties else {})}
    return build_query({"type": "area", "value": "Bonn"}, [entity], [])


def test_a_property_spot_lacks_is_refused_with_the_closest_ones():
    query = _query()
    after, result = execute_tool(query, "add_properties", {"entity_id": 0, "properties": [{"name": "wheelchair ramp"}]})
    assert not result.ok and after is query
    assert "is not a property SPOT can search" in result.message and "report_limitations" in result.message


def test_an_object_given_as_a_property_is_pointed_to_an_entity():
    _, result = execute_tool(_query(), "add_properties", {"entity_id": 0, "properties": [{"name": "bicycle parking"}]})
    assert not result.ok and "add it as an entity" in result.message


def test_known_properties_and_old_ones_pass():
    _, result = execute_tool(_query(), "add_properties", {"entity_id": 0, "properties": [
        {"name": "outdoor seating"}, {"name": "building colour", "operator": "=", "value": "red"}]})
    assert result.ok
    # a query the client sent with such a property is not refused for it when something else changes
    old = _query([{"name": "wheelchair ramp"}])
    _, result = execute_tool(old, "set_area", {"type": "area", "value": "Köln"})
    assert result.ok


def test_new_query_with_an_unknown_property_is_refused():
    _, result = execute_tool(build_query({"type": "bbox"}, [{"name": "cafe", "type": "nwr"}], []), "new_query", {
        "area": {"type": "area", "value": "Bonn"}, "relations": [],
        "entities": [{"id": 0, "name": "cafe", "type": "nwr", "properties": [{"name": "free parking"}]}]})
    assert not result.ok
