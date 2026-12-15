"""A part of an area, a compass direction, a size, counts, the biggest or nearest n, absence and a
minimum distance.

The fields are in the tools' schemas, and the rules in a note of the user turn, only for a message that has such wording
(what only some sentences need must not sit in what every call carries).
"""

import json

import pytest

from spot_chat.compare import compare
from spot_chat.policy import limit_hints
from spot_chat.prompts import get_system_prompt, terms_hint, terms_wanted, user_turn
from spot_chat.query import QueryError, build_query, empty_query, from_yaml, renumber, to_yaml
from spot_chat.tools import execute_tool, tool_specs

HOTEL_CLUB = [{"name": "hotel", "type": "nwr"}, {"name": "nightclub", "type": "nwr"}]


def relation(**extra):
    return {"source": 0, "target": 1, "type": "distance", "value": "300 m", **extra}


def test_a_compass_term_becomes_a_direction():
    query = build_query({"type": "bbox"}, HOTEL_CLUB, [{"source": 0, "target": 1, "type": "distance",
                                                         "spatial_term": "north-east of"}])
    assert query["relations"] == [{"source": 0, "target": 1, "type": "distance", "value": "1500 m",
                                   "direction": "northeast", "spatial_term": "north-east of"}]
    assert from_yaml(to_yaml(query))["relations"][0]["direction"] == "northeast"


def test_behind_is_still_only_a_distance():
    query = build_query({"type": "bbox"}, HOTEL_CLUB, [{"source": 0, "target": 1, "type": "distance",
                                                         "spatial_term": "behind"}])
    assert "direction" not in query["relations"][0]


def test_none_within_and_counts():
    query = build_query({"type": "bbox"}, HOTEL_CLUB, [relation(negate=True)])
    assert query["relations"][0]["negate"] is True
    query = build_query({"type": "bbox"}, HOTEL_CLUB, [relation(min_count="3", max_count=5, min_value="100 meters")])
    assert query["relations"][0] == {"source": 0, "target": 1, "type": "distance", "value": "300 m",
                                     "min_value": "100 m", "min_count": 3, "max_count": 5}
    assert from_yaml(to_yaml(query)) == query


@pytest.mark.parametrize("bad", [
    {"negate": True, "min_count": 2}, {"min_count": 4, "max_count": 2}, {"min_count": -1}, {"min_count": "many"},
    {"direction": "up"}, {"negate": True, "direction": "north"},
])
def test_contradicting_options_are_refused(bad):
    with pytest.raises(QueryError):
        build_query({"type": "bbox"}, HOTEL_CLUB, [relation(**bad)])


def test_a_direction_or_a_minimum_belongs_on_a_distance():
    with pytest.raises(QueryError, match="distance"):
        build_query({"type": "bbox"}, HOTEL_CLUB, [{"source": 0, "target": 1, "type": "contains", "direction": "north"}])
    assert build_query({"type": "bbox"}, HOTEL_CLUB, [{"source": 0, "target": 1, "type": "contains",
                                                       "negate": True}])["relations"][0]["negate"] is True


def test_a_part_of_an_area():
    query = build_query({"type": "area", "value": "Hamburg", "part": "Northern"}, [{"name": "hotel"}], [])
    assert query["area"] == {"type": "area", "value": "Hamburg", "part": "north"}
    assert build_query({"type": "area", "value": "Lyon", "part": "centre"}, [{"name": "bar"}], [])["area"]["part"] == "center"
    assert build_query({"type": "area", "value": "Lyon", "part": "south-west"}, [{"name": "bar"}], [])["area"]["part"] == "southwest"
    assert from_yaml(to_yaml(query))["area"] == query["area"]
    with pytest.raises(QueryError):
        build_query({"type": "area", "value": "Lyon", "part": "up"}, [{"name": "bar"}], [])
    with pytest.raises(QueryError, match="named place"):
        build_query({"type": "bbox", "part": "north"}, [{"name": "bar"}], [])


def test_a_size_in_its_units():
    query = build_query({"type": "bbox"}, [{"name": "park", "size": {"min_area": "1,5 Hectares", "max_area": 5000,
                                                                      "min_length": ""}}], [])
    assert query["entities"][0]["size"] == {"min_area": "1.5 ha", "max_area": "5000 m2"}
    longer = build_query({"type": "bbox"}, [{"name": "street", "size": {"min_length": "2 kilometres"}}], [])
    assert longer["entities"][0]["size"] == {"min_length": "2 km"}
    for bad in ({"min_area": "big"}, {"width": "3 m"}, {"min_length": "far"}):
        with pytest.raises(QueryError):
            build_query({"type": "bbox"}, [{"name": "park", "size": bad}], [])
    with pytest.raises(QueryError, match="cluster"):
        build_query({"type": "bbox"}, [{"name": "bench", "type": "cluster", "minPoints": 3, "size": {"min_area": "1 ha"}}], [])


def test_the_biggest_and_the_nearest():
    query = build_query({"type": "bbox"}, [{"name": "park", "top": {"n": "3", "by": "area"}}], [])
    assert query["entities"][0]["top"] == {"n": 3, "by": "area"}
    query = build_query({"type": "bbox"}, [{"name": "pharmacy", "top": {"n": 1, "by": "distance", "to": 1}},
                                           {"name": "station"}], [])
    assert query["entities"][0]["top"] == {"n": 1, "by": "distance", "to": 1}
    assert from_yaml(to_yaml(query)) == query
    for bad in ({"n": 0, "by": "area"}, {"n": 500, "by": "area"}, {"n": 1, "by": "colour"}, {"n": 1, "by": "distance"},
                {"n": 1, "by": "distance", "to": 7}, {"n": 1, "by": "distance", "to": 0}):
        with pytest.raises(QueryError):
            build_query({"type": "bbox"}, [{"name": "pharmacy", "top": bad}, {"name": "station"}], [])


def test_the_nearest_follows_its_entity_when_ids_change():
    query = build_query({"type": "bbox"}, [{"name": "bank"}, {"name": "pharmacy", "top": {"n": 1, "by": "distance", "to": 2}},
                                           {"name": "station"}], [])
    query, result = execute_tool(query, "remove_entities", json.dumps({"entity_ids": [0]}))
    assert result.ok and query["entities"][0]["top"]["to"] == 1
    query, result = execute_tool(query, "remove_entities", json.dumps({"entity_ids": [1]}))
    assert result.ok and "top" not in query["entities"][0]       # what it was nearest to is gone


def test_the_fields_are_in_the_schemas_only_when_wanted():
    plain, extended = json.dumps(tool_specs()), json.dumps(tool_specs(True))
    for field in ("min_count", "max_count", "negate", "min_value", "min_area", "\"top\"", "\"part\""):
        assert field not in plain and field in extended
    assert tool_specs() == tool_specs(False)
    names = [spec["function"]["name"] for spec in tool_specs(True)]
    assert names == [spec["function"]["name"] for spec in tool_specs()]
    new_query = next(s for s in tool_specs(True) if s["function"]["name"] == "new_query")["function"]["parameters"]["properties"]
    assert "part" in new_query["area"]["properties"]
    assert {"size", "top"} <= new_query["entities"]["items"]["properties"].keys()
    assert {"negate", "min_count", "direction"} <= new_query["relations"]["items"]["properties"].keys()


def test_the_tools_take_the_new_fields():
    query, result = execute_tool(empty_query(), "new_query", json.dumps({
        "area": {"type": "area", "value": "Ibiza", "part": "north"},
        "entities": [{"id": 0, "name": "hotel", "type": "nwr", "size": {"min_area": "1 ha"}},
                     {"id": 1, "name": "nightclub", "type": "nwr"}],
        "relations": [{"source": 0, "target": 1, "type": "distance", "spatial_term": "nearby", "negate": True}]}))
    assert result.ok, result.message
    assert query["relations"][0]["negate"] and query["area"]["part"] == "north"
    query, result = execute_tool(query, "update_relation", json.dumps({"source": 0, "target": 1, "negate": False,
                                                                       "min_count": 2}))
    assert result.ok and "negate" not in query["relations"][0] and query["relations"][0]["min_count"] == 2
    query, result = execute_tool(query, "update_entity", json.dumps({"entity_id": 0, "top": {"n": 2, "by": "area"}}))
    assert result.ok and query["entities"][0]["top"]["n"] == 2 and query["entities"][0]["size"]
    query, result = execute_tool(query, "set_area", json.dumps({"type": "area", "value": "Ibiza", "part": "south"}))
    assert result.ok and query["area"]["part"] == "south"


@pytest.mark.parametrize("message", [
    "hotels in the north of Hamburg", "a hotel with no nightclub nearby in Ibiza", "parks bigger than 1 ha in Bonn",
    "restaurants with at least 3 cafes within 200 m in Graz", "the nearest pharmacy to the station in Bologna",
    "a campsite at least 2 km from a motorway in Tyrol", "pubs between 200 and 500 m from a church",
    "the 3 biggest parks in Madrid",
])
def test_the_note_shows_for_such_wording(message):
    assert terms_wanted(message) and "Finer terms" in user_turn(message, empty_query())


@pytest.mark.parametrize("message", [
    "cafes in Bonn", "3 cafes near a park in Bonn", "a bakery near a tram stop in Basel", "hotels near the center of Bonn",
    "towers between 20 and 30 m high in Bonn", "a pharmacy north of a church in Graz",
])
def test_no_note_for_other_sentences(message):
    assert not terms_wanted(message) and terms_hint(message) == "" and "Finer terms" not in user_turn(message, empty_query())


def test_the_limits_that_are_built_now_are_not_flagged():
    for message in ("a hotel with no nightclub nearby", "at least 2 km from a motorway", "the biggest park in Madrid",
                    "the nearest pharmacy to the station", "hotels in the north of Hamburg"):
        assert limit_hints(message) == []
    assert {limit.name for limit, _ in limit_hints("the tallest tower")} == {"superlative"}
    assert {limit.name for limit, _ in limit_hints("supermarkets on the outskirts of Lyon")} == {"area_position"}
    assert "north, south, east, west" in get_system_prompt()


def test_the_comparison_reads_the_new_fields():
    gold = {"area": {"type": "area", "value": "Ibiza", "part": "north"},
            "entities": [{"id": 0, "name": "hotel", "type": "nwr"}, {"id": 1, "name": "nightclub", "type": "nwr"}],
            "relations": [{"source": 0, "target": 1, "type": "distance", "value": "250 m", "negate": True}]}
    assert compare(gold, gold).exact
    without_part = {**gold, "area": {"type": "area", "value": "Ibiza"}}
    assert not compare(without_part, gold).area
    plain = {**gold, "relations": [{"source": 0, "target": 1, "type": "distance", "value": "250 m"}]}
    assert not compare(plain, gold).relations
    reversed_ = {**gold, "relations": [{"source": 1, "target": 0, "type": "distance", "value": "250 m", "negate": True}]}
    assert not compare(reversed_, gold).relations                    # who is absent matters
    top = {"area": {"type": "bbox"}, "entities": [{"id": 0, "name": "park", "type": "nwr", "top": {"n": 3, "by": "area"}}]}
    same = {"area": {"type": "bbox"}, "entities": [{"id": 5, "name": "park", "type": "nwr",
                                                    "top": {"n": 3, "by": "area", "order": "desc"}}]}
    assert compare(same, top).exact
    smaller = {"area": {"type": "bbox"}, "entities": [{"id": 0, "name": "park", "type": "nwr",
                                                       "size": {"min_area": "10000 m2"}}]}
    larger = {"area": {"type": "bbox"}, "entities": [{"id": 0, "name": "park", "type": "nwr", "size": {"min_area": "1 ha"}}]}
    assert compare(smaller, larger).exact


def test_renumbering_keeps_the_nearest_pointing_right():
    query = build_query({"type": "bbox"}, [{"name": "pharmacy", "top": {"n": 1, "by": "distance", "to": 1}},
                                           {"name": "station"}], [])
    query["entities"].reverse()
    renumber(query)
    assert query["entities"][1]["top"]["to"] == 0


def test_the_official_scorer_does_not_get_the_dicts_of_size_and_top():
    from evaluate import benchmark_yaml
    query = build_query({"type": "bbox"}, [{"name": "park", "size": {"min_area": "1 ha"}, "top": {"n": 2, "by": "area"}}], [])
    text = benchmark_yaml(query)
    assert "top" not in text and "size" not in text and "park" in text
    assert "to_export" and "size" in to_yaml(query)             # the chat's own export keeps them
