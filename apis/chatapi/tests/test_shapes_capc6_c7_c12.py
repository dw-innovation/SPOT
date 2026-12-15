"""Two things that meet or cross ('intersects'), 'between', 'along', and 'A or B' as one entity.

The rules are a note of the user turn that shows only when the message has such wording (a rule
that only some sentences need must not sit in the tools or the system prompt that every call carries).
"""

import pytest

from spot_chat.compare import compare
from spot_chat.policy import LIMITS, limit_hints
from spot_chat.prompts import get_system_prompt, shape_hint, user_turn
from spot_chat.query import QueryError, build_query, empty_query, from_yaml, normalize_entity, to_yaml
from spot_chat.tools import TOOLS, execute_tool

STREETS = [{"name": "street", "type": "nwr"}, {"name": "river", "type": "nwr"}]


def test_a_relation_of_type_intersects():
    query = build_query({"type": "bbox"}, STREETS, [{"source": 0, "target": 1, "type": "intersects", "value": "50 m"}])
    assert query["relations"] == [{"source": 0, "target": 1, "type": "intersects"}]      # no value is kept
    assert from_yaml(to_yaml(query)) == query


def test_an_unknown_relation_names_the_three_kinds():
    with pytest.raises(QueryError, match="intersects"):
        build_query({"type": "bbox"}, STREETS, [{"source": 0, "target": 1, "type": "crosses"}])


def test_alternatives_of_one_entity():
    entity = normalize_entity({"name": "cafe", "alternatives": ["Bar", "cafe", "bar", "pub"]}, 0)
    assert entity["alternatives"] == ["Bar", "pub"]                         # no repeat, not the entity's own name
    query = build_query({"type": "bbox"}, [{"name": "cafe", "alternatives": ["bar"]}], [])
    assert "alternatives:\n  - bar" in to_yaml(query)
    assert from_yaml(to_yaml(query))["entities"][0]["alternatives"] == ["bar"]
    assert "alternatives" not in normalize_entity({"name": "cafe"}, 0)


@pytest.mark.parametrize("bad", ["bar", ["amenity=bar"], ["a", "b", "c", "d", "e"]])
def test_bad_alternatives_are_refused(bad):
    with pytest.raises(QueryError):
        normalize_entity({"name": "cafe", "alternatives": bad}, 0)


def test_the_tools_take_them():
    schema = {name: tool.parameters for name, tool in TOOLS.items()}
    entity = schema["new_query"]["properties"]["entities"]["items"]["properties"]
    assert "alternatives" in entity
    assert "intersects" in schema["new_query"]["properties"]["relations"]["items"]["properties"]["type"]["enum"]
    query, _ = execute_tool(empty_query(), "add_entities", {"entities": [
        {"name": "hostel", "type": "nwr", "alternatives": ["campsite"]}]})
    assert query["entities"][0]["alternatives"] == ["campsite"]


def test_the_comparison_counts_alternatives():
    one = {"area": {"type": "bbox"}, "entities": [{"id": 0, "name": "hostel", "type": "nwr", "alternatives": ["campsite"]}],
           "relations": []}
    plain = {"area": {"type": "bbox"}, "entities": [{"id": 0, "name": "hostel", "type": "nwr"}], "relations": []}
    assert compare(one, one).exact
    assert not compare(plain, one).exact and "alternatives" in compare(plain, one).notes
    meet = lambda kind: {"area": {"type": "bbox"}, "entities": [{"id": 0, "name": "street"}, {"id": 1, "name": "river"}],
                         "relations": [{"source": 0, "target": 1, "type": kind, **({"value": "50 m"} if kind == "distance" else {})}]}
    assert compare(meet("intersects"), meet("intersects")).relations
    assert not compare(meet("distance"), meet("intersects")).relations


@pytest.mark.parametrize("message, expected", [
    ("streets that cross a river in Ghent", "'intersects'"),
    ("the corner of Hauptstrasse and Bahnhofstrasse in Freiburg", "'intersects'"),
    ("bridges over a railway in Leeds", "'intersects'"),
    ("a fountain between a church and a museum", "two distance relations"),
    ("cafes along the Ahr", "'along'"),
    ("a cafe or a bar in Vienna", "ONE entity"),
    ("either a hostel or a campsite", "ONE entity"),
])
def test_the_note_shows_for_such_wording(message, expected):
    assert expected in shape_hint(message)
    assert expected in user_turn(message, empty_query())


@pytest.mark.parametrize("message", [
    "cafes in Bonn", "a pharmacy next to a cafe in Graz", "tall buildings with between 5 and 10 floors",
    "a bench across the street from a school", "pedestrian crossings in Siegburg",
])
def test_no_note_for_other_sentences(message):
    assert shape_hint(message) == "" and "Shapes and alternatives" not in user_turn(message, empty_query())


def test_the_system_prompt_and_the_limits_do_not_carry_the_rules():
    prompt = get_system_prompt()
    assert "alternatives" not in prompt and "ONE entity" not in prompt
    assert "arrangement" in prompt and "alternatives (" not in prompt
    # the old limits fire no more for the wording that is built now
    assert not limit_hints("a bakery at the intersection of Main Street and Oak Avenue")
    assert not limit_hints("a cafe or a bar in Vienna")
    assert {l.name for l, _ in limit_hints("a cafe and a book shop on the same street")} == {"arrangement"}
    assert "alternatives" not in LIMITS                  # "A or B" is built now; nothing reports it any more
