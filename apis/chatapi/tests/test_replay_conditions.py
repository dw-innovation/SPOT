"""Replay findings: conditions lost from the message, an object another object "has", and a
brand whose object type got lost. Two bounds of one number stay two conditions, and a new
search is checked against the message once (spot_chat.coverage)."""

from __future__ import annotations

import copy
import json
from types import SimpleNamespace

from spot_chat.agent import ReplyEvent, run_turn
from spot_chat.config import Settings
from spot_chat.coverage import lost_counts, lost_lengths, lost_objects, missing_parts
from spot_chat.query import build_query, empty_query, merge_properties, normalize_property
from spot_chat.tools import execute_tool


def _query(entities, relations=(), area="Bonn"):
    return build_query({"type": "area", "value": area}, list(entities), list(relations))


# --- two bounds of one number ------------------------------------------------------------------

def test_a_range_keeps_both_bounds():
    props = merge_properties([], [normalize_property({"name": "height", "operator": ">", "value": "20 m"}),
                                  normalize_property({"name": "height", "operator": "<", "value": "30 m"})])
    assert [(p["operator"], p["value"]) for p in props] == [(">", "20 m"), ("<", "30 m")]


def test_a_plain_value_replaces_both_bounds_and_a_bound_replaces_a_plain_value():
    both = merge_properties([], [{"name": "height", "operator": ">", "value": "20 m"},
                                 {"name": "height", "operator": "<", "value": "30 m"}])
    assert merge_properties(both, [{"name": "height", "operator": "=", "value": "25 m"}]) == [
        {"name": "height", "operator": "=", "value": "25 m"}]
    assert merge_properties([{"name": "height", "operator": "=", "value": "25 m"}],
                            [{"name": "height", "operator": ">", "value": "20 m"}]) == [
        {"name": "height", "operator": ">", "value": "20 m"}]
    # the same bound again replaces the old one
    assert merge_properties(both, [{"name": "height", "operator": "<", "value": "40 m"}])[1]["value"] == "40 m"


def test_update_property_picks_a_bound_by_its_operator():
    query = _query([{"name": "tower", "type": "nwr", "properties": [
        {"name": "height", "operator": ">", "value": "20 m"}, {"name": "height", "operator": "<", "value": "30 m"}]}])
    _, unclear = execute_tool(query, "update_property", {"entity_id": 0, "property_name": "height", "value": "35 m"})
    assert not unclear.ok and "give the operator" in unclear.message
    after, result = execute_tool(query, "update_property",
                                 {"entity_id": 0, "property_name": "height", "operator": "<", "value": "35 m"})
    assert result.ok
    assert [(p["operator"], p["value"]) for p in after["entities"][0]["properties"]] == [(">", "20 m"), ("<", "35 m")]


# --- what the check finds ------------------------------------------------------------------------

def test_a_lost_bound_and_a_lost_distance_are_named():
    query = _query([{"name": "tower", "type": "nwr", "properties": [{"name": "height", "operator": "<", "value": "30 m"}]},
                    {"name": "park", "type": "nwr"}])
    notes = lost_lengths("towers between 20 and 30 m high, 500 m from a park, in Bonn", query)
    assert len(notes) == 2 and any("'20 m'" in n for n in notes) and any("'500 m'" in n for n in notes)


def test_a_distance_in_another_unit_or_a_reported_limit_is_not_lost():
    query = _query([{"name": "cafe", "type": "nwr"}, {"name": "park", "type": "nwr"}],
                   [{"source": 0, "target": 1, "type": "distance", "value": "500 m"}])
    assert lost_lengths("cafes 0.5 km from a park", query) == []
    assert lost_lengths("cafes at least 2 km from a school and 0.5 km from a park", query,
                        [{"category": "min_distance", "detail": "at least 2 km from a school"}]) == []


def test_a_lost_number_of_floors_is_named():
    query = _query([{"name": "office", "type": "nwr"}])
    assert "'10 floors'" in lost_counts("an office building with 10 floors", query)[0]
    kept = _query([{"name": "office", "type": "nwr", "properties": [{"name": "floors", "operator": "=", "value": "10"}]}])
    assert lost_counts("an office building with 10 floors", kept) == []


def test_an_object_another_one_has_is_named_and_a_kept_one_is_not():
    query = _query([{"name": "embassy", "type": "nwr"}])
    notes = lost_objects("an embassy with a fire hydrant in Bonn", query)
    assert len(notes) == 1 and "'fire hydrant'" in notes[0]
    whole = _query([{"name": "embassy", "type": "nwr"}, {"name": "fire hydrant", "type": "nwr"}],
                   [{"source": 0, "target": 1, "type": "contains"}])
    assert lost_objects("an embassy with a fire hydrant in Bonn", whole) == []


def test_a_brand_without_its_object_type_is_named():
    query = _query([{"name": "brand:Master Farma", "type": "nwr"}])
    notes = lost_objects("a Master Farma pharmacy in Bonn", query)
    assert len(notes) == 1 and "'pharmacy'" in notes[0]


def test_words_that_are_no_object_here_are_left_alone():
    query = _query([{"name": "cafe", "type": "nwr"}])
    # "area" and "place" are descriptors, a typo reading ("contained") and a name in quotes too
    assert lost_objects("a place in this area: a cafe contained in the old town", query) == []
    assert lost_objects('a cafe called "The Bakery"', query) == []
    assert missing_parts("a cafe", empty_query()) == []


# --- the chat loop ---------------------------------------------------------------------------------

class FakeLLM:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.calls.append(copy.deepcopy(kwargs))
        return SimpleNamespace(choices=[SimpleNamespace(message=self.responses.pop(0))])


def _call(name, args, i=0):
    return SimpleNamespace(content=None, tool_calls=[
        SimpleNamespace(id=f"call_{i}", function=SimpleNamespace(name=name, arguments=json.dumps(args)))])


def _text(text):
    return SimpleNamespace(content=text, tool_calls=None)


def test_a_new_search_that_lost_a_part_goes_back_to_the_model_once():
    message = "towers between 20 and 30 m high in Bonn"
    llm = FakeLLM([
        _call("new_query", {"area": {"type": "area", "value": "Bonn"}, "entities": [
            {"id": 0, "name": "tower", "type": "nwr",
             "properties": [{"name": "height", "operator": "<", "value": "30 m"}]}], "relations": []}),
        _text("Towers lower than 30 m in Bonn."),
        _call("add_properties", {"entity_id": 0, "properties": [{"name": "height", "operator": ">", "value": "20 m"}]}, 1),
        _text("Towers between 20 and 30 m high in Bonn."),
    ])
    events = list(run_turn(llm, Settings(api_key="x", base_url=None, model="fake"), [], message, empty_query()))
    reply = events[-1]
    assert isinstance(reply, ReplyEvent) and reply.text == "Towers between 20 and 30 m high in Bonn."
    assert [(p["operator"], p["value"]) for p in reply.query["entities"][0]["properties"]] == [("<", "30 m"), (">", "20 m")]
    nudge = llm.calls[2]["messages"][-1]
    assert nudge["role"] == "user" and "Automatic check" in nudge["content"] and "'20 m'" in nudge["content"]
    assert len(llm.calls) == 4                     # checked once, not again after the fix


def test_a_complete_search_and_an_edit_are_not_checked():
    settings = Settings(api_key="x", base_url=None, model="fake")
    complete = FakeLLM([
        _call("new_query", {"area": {"type": "area", "value": "Bonn"},
                            "entities": [{"id": 0, "name": "cafe", "type": "nwr"}], "relations": []}),
        _text("Cafes in Bonn."),
    ])
    assert list(run_turn(complete, settings, [], "cafes in Bonn", empty_query()))[-1].text == "Cafes in Bonn."
    edit = FakeLLM([_call("set_area", {"type": "area", "value": "Bonn"}), _text("Now in Bonn.")])
    query = _query([{"name": "cafe", "type": "nwr"}], area="Köln")
    events = list(run_turn(edit, settings, [], "in Bonn instead, and no pharmacy 200 m away", query))
    assert events[-1].text == "Now in Bonn." and len(edit.calls) == 2


def test_a_number_inside_another_number_of_a_limit_does_not_hide_a_lost_distance():
    # found in review: "5" was found inside a limitation's "250 m", so the lost "5 km" had no note
    query = _query([{"name": "cafe", "type": "nwr"}, {"name": "river", "type": "nwr"}])
    notes = lost_lengths("cafes 5 km from the river", query, [{"category": "other", "detail": "within 250 m of me"}])
    assert len(notes) == 1 and "'5 km'" in notes[0]
    assert lost_lengths("cafes 5 km from the river", query, [{"category": "other", "detail": "5 km from a river"}]) == []
