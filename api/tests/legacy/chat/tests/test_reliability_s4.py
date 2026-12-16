"""The conversation state (invented sentences only).

Focus           more wordings of "only show me this place" (coordinates, addresses, other languages and scripts), and
                a bare name or German "zeig mir <Name>" left to the model through show_on_map
Result-note     the note about the last search says whose numbers they are; an edit after it is pushed once when no
                tool ran; a reply to a change loses the old counts and examples
Topic           a message that only names another object is read as a new search
Unlinked        removing a relation tells the model which object it leaves linked to nothing
"""

import copy
import json
import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import api
from spot_chat.agent import EDIT_NUDGE, ReplyEvent, run_turn
from spot_chat.config import Settings
from spot_chat.focus import focus_hint, focus_place, focus_reply, place_candidate
from spot_chat.prompts import topic_hint, user_turn
from spot_chat.query import empty_query
from spot_chat.results import CHANGE_RULE, Example, SearchResult, SetCount, result_hint, without_old_results
from spot_chat.tools import execute_tool

CLIENT = TestClient(api.app)
SETTINGS = Settings(api_key="x", base_url=None, model="fake")


class FakeLLM:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.calls.append(copy.deepcopy(kwargs))
        return SimpleNamespace(choices=[SimpleNamespace(message=self.responses.pop(0))])


def _call(name, args):
    return SimpleNamespace(content=None, tool_calls=[
        SimpleNamespace(id="call_0", function=SimpleNamespace(name=name, arguments=json.dumps(args)))])


def _text(text):
    return SimpleNamespace(content=text, tool_calls=None)


def _query(*names, area="Lindenfeld", relations=()):
    return {"area": {"type": "area", "value": area},
            "entities": [{"id": i, "name": n, "type": "nwr"} for i, n in enumerate(names)],
            "relations": [dict(r) for r in relations]}


# --- Focus -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("message,place", [
    ("Gartenweg 12, Lindenfeld", "Gartenweg 12, Lindenfeld"),
    ("Obere Allee 3 Lindenfeld", "Obere Allee 3 Lindenfeld"),
    ("could you tell me what's at Brunnenstraße 8, Lindenfeld", "Brunnenstraße 8, Lindenfeld"),
    ("what is on Am Markt 4, Lindenfeld", "Am Markt 4, Lindenfeld"),
    ("wo liegt 49.512, 8.104?", "49.512, 8.104"),
    ("und wo liegt Lindenfeld", "Lindenfeld"),
    ("now just show me Lindenfeld on the map, please", "Lindenfeld"),
    ("montre-moi Valmont sur la carte", "Valmont"),
    ("où se trouve Valmont ?", "Valmont"),
    ("покажи Липово на карте", "Липово"),
    ("show me Липово", "Липово"),
    ("and where is Hafenstraße 2, Lindenfeld?", "Hafenstraße 2, Lindenfeld"),
    ("7 Mill Road, Ashby", "7 Mill Road, Ashby"),
])
def test_focus_more_wordings_of_a_location(message, place):
    assert focus_place(message) == place


@pytest.mark.parametrize("message", [
    "покажи кафе", "où sont les toilettes", "wo ist die Apotheke", "Bars in Gartenweg 12", "2 Spielplätze am Ring",
    "what is at the station", "pharmacies near Gartenweg 12, Lindenfeld", "Go to Lindenfeld, Valmont fnd a big old mill",
    "e-bike chargers in Lindenfeld", "Lindenfeld",
])
def test_focus_a_search_or_a_bare_name_is_not_a_sure_move(message):
    assert focus_place(message) is None


@pytest.mark.parametrize("message,empty,place", [
    ("Lindenfeld", True, "Lindenfeld"), ("Bad Lindenfeld", True, "Bad Lindenfeld"),
    ("Lindenfeld", False, None), ("toilets", True, None), ("Hello", True, None), ("Danke!", True, None),
    ("zeig mir Lindenfeld", False, "Lindenfeld"), ("zeig mir alle Bäckereien", True, None),
    ("صيدليات في Lindenfeld", True, None), ("show me Lindenfeld", True, None),
])
def test_focus_a_name_the_code_cannot_tell_is_left_to_the_model(message, empty, place):
    assert place_candidate(message, empty) == place


def test_focus_coordinates_say_which_number_is_the_latitude():
    assert "latitude 8.104, longitude 49.512" in focus_hint("8.104, 49.512")
    assert "(latitude 8.104, longitude 49.512)" in focus_reply("8.104, 49.512")
    assert "latitude" not in focus_reply("Lindenfeld")


def test_focus_a_bare_name_gets_the_tool_and_the_response_its_place(monkeypatch):
    llm = FakeLLM([_call("show_on_map", {"place": "Lindenfeld"}), _text("The map shows Lindenfeld. What should I find?")])
    monkeypatch.setattr(api, "client", llm)
    body = CLIENT.post("/chat", json={"message": "Lindenfeld"}).json()
    assert body["focus"] == "Lindenfeld" and body["changed"] is False
    assert "show_on_map" in [t["function"]["name"] for t in llm.calls[0]["tools"]]
    assert "may only name a place" in llm.calls[0]["messages"][-1]["content"]


def test_focus_an_object_typed_alone_is_built_as_usual(monkeypatch):
    llm = FakeLLM([_call("new_query", {"area": {"type": "bbox"}, "entities": [{"id": 0, "name": "pharmacy",
                                                                               "type": "nwr"}], "relations": []}),
                   _text("I set up pharmacies in the map view.")])
    monkeypatch.setattr(api, "client", llm)
    body = CLIENT.post("/chat", json={"message": "Apotheken"}).json()
    assert body["focus"] is None and body["changed"] is True


def test_focus_other_turns_do_not_get_the_tool():
    llm = FakeLLM([_text("ok")])
    list(run_turn(llm, SETTINGS, [], "cafes in Lindenfeld", empty_query()))
    assert "show_on_map" not in [t["function"]["name"] for t in llm.calls[0]["tools"]]


def test_focus_the_reply_is_there_when_the_model_writes_none():
    llm = FakeLLM([_call("show_on_map", {"place": "Lindenfeld"}), _text("")])
    events = list(run_turn(llm, SETTINGS, [], "Lindenfeld", empty_query()))
    assert isinstance(events[-1], ReplyEvent) and events[-1].focus == "Lindenfeld"
    assert "Lindenfeld" in events[-1].text and events[-1].query == empty_query()


# --- Result-note -------------------------------------------------------------------------------------------------

FOUND = SearchResult(status="found", total=371, sets=[SetCount(name="bar", count=148), SetCount(name="tram stop",
                                                                                                count=223)],
                     examples=[Example(label="Zum Anker, Hafenstraße 2, Lindenfeld"), Example(label="Kornboden, X")])
BARS = _query("bar", "tram stop", relations=[{"source": 0, "target": 1, "type": "distance", "value": "100 m"}])


def test_result_note_says_whose_numbers_they_are():
    for result in (FOUND, SearchResult(status="refused"), SearchResult(status="error")):
        assert CHANGE_RULE in result_hint(result)
    assert "before this message" in result_hint(SearchResult(status="empty"))
    assert "do not talk about the empty result" in result_hint(SearchResult(status="empty"))


def test_result_note_a_reply_to_a_change_loses_the_old_counts():
    reply = ("The distance is now 40 m. The search lists 371 matches (148 bars and 223 tram stops). Examples are Zum "
             "Anker and Kornboden. Open the map for the rest.")
    assert without_old_results(reply, FOUND) == "The distance is now 40 m. Open the map for the rest."
    assert without_old_results("I set it to 148 m.", FOUND) == "I set it to 148 m."
    assert without_old_results("The search returned no results. I set 100 m.",
                               SearchResult(status="empty")) == "I set 100 m."
    assert without_old_results("anything", None) == "anything"


def test_result_note_the_turn_drops_them_after_an_edit():
    llm = FakeLLM([_call("update_relation", {"source": 0, "target": 1, "value": "40 m"}),
                   _text("The distance is now 40 m. The search lists 371 matches.")])
    events = list(run_turn(llm, SETTINGS, [], "even closer, 40 m", BARS, search_result=FOUND))
    assert events[-1].text == "The distance is now 40 m."
    assert events[-1].query["relations"][0]["value"] == "40 m"


@pytest.mark.parametrize("message", ["even closer, 40 m", "search in Valmont instead", "I mean the ones for walkers",
                                     "the other one needs 4 floors"])
def test_result_note_an_edit_answered_without_a_tool_goes_back_once(message):
    llm = FakeLLM([_text("The current search lists 371 matches."),
                   _call("update_relation", {"source": 0, "target": 1, "value": "40 m"}), _text("Now 40 m.")])
    list(run_turn(llm, SETTINGS, [], message, BARS, search_result=FOUND))
    assert llm.calls[1]["messages"][-1]["content"] == EDIT_NUDGE


@pytest.mark.parametrize("message", ["how many are there?", "why did it find nothing?", "thanks!", "great, thank you"])
def test_result_note_a_question_or_thanks_is_not_pushed(message):
    llm = FakeLLM([_text("There are 371.")])
    list(run_turn(llm, SETTINGS, [], message, BARS, search_result=FOUND))
    assert len(llm.calls) == 1


def test_result_note_without_a_result_nothing_is_pushed():
    llm = FakeLLM([_text("Sure.")])
    list(run_turn(llm, SETTINGS, [], "even closer, 40 m", BARS))
    assert len(llm.calls) == 1


# --- Topic -------------------------------------------------------------------------------------------------------

def test_topic_only_another_object_is_a_new_search():
    query = _query("cafe", "river")
    assert "new_query" in topic_hint("toilets", query) and "'toilets'" in topic_hint("toilets", query)
    assert topic_hint("ok, museums?", query)
    assert "new_query" in user_turn("toilets", query)
    for message in ("and toilets", "toilets nearby", "make that 100 m", "cafes", "only those near a toilet"):
        assert topic_hint(message, query) == "", message
    assert topic_hint("toilets", empty_query()) == ""


# --- Unlinked ----------------------------------------------------------------------------------------------------

def test_unlinked_dropping_the_only_relation_keeps_the_objects_and_says_so():
    two = _query("bar", "park", relations=[{"source": 0, "target": 1, "type": "distance", "value": "100 m"}])
    query, result = execute_tool(two, "remove_relations", {"relations": [{"source": 0, "target": 1}]})
    assert "bar (id 0), park (id 1) is now linked to no other object" in result.message
    assert len(query["entities"]) == 2


def test_unlinked_the_turn_removes_the_object_of_a_removed_condition():
    query = _query("bakery", "school", "bus stop", relations=[
        {"source": 0, "target": 1, "type": "distance", "value": "100 m"},
        {"source": 0, "target": 2, "type": "distance", "value": "200 m"}])
    llm = FakeLLM([_call("remove_relations", {"relations": [{"source": 0, "target": 2}]}), _text("Done.")])
    events = list(run_turn(llm, SETTINGS, [], "take the second condition out", query))
    assert [e["name"] for e in events[-1].query["entities"]] == ["bakery", "school"]
    assert events[-1].query["relations"] == [{"source": 0, "target": 1, "type": "distance", "value": "100 m"}]
    assert "was removed too" in llm.calls[1]["messages"][-1]["content"]


def test_unlinked_ids_the_model_used_in_the_same_round_stay_valid():
    query = _query("bakery", "school", "bus stop", relations=[
        {"source": 0, "target": 1, "type": "distance", "value": "100 m"},
        {"source": 0, "target": 2, "type": "distance", "value": "200 m"}])
    calls = SimpleNamespace(content=None, tool_calls=[
        SimpleNamespace(id="a", function=SimpleNamespace(name="remove_relations", arguments=json.dumps(
            {"relations": [{"source": 0, "target": 1}]}))),
        SimpleNamespace(id="b", function=SimpleNamespace(name="remove_entities", arguments=json.dumps(
            {"entity_ids": [1]})))])
    events = list(run_turn(FakeLLM([calls, _text("Done.")]), SETTINGS, [], "drop the school", query))
    assert [e["name"] for e in events[-1].query["entities"]] == ["bakery", "bus stop"]


def test_unlinked_removing_a_partner_object_alone_removes_nothing_more():
    query = _query("a", "b", "c", "d", relations=[
        {"source": 0, "target": 1, "type": "distance", "value": "1 m"},
        {"source": 2, "target": 1, "type": "distance", "value": "1 m"},
        {"source": 0, "target": 3, "type": "distance", "value": "1 m"}])
    llm = FakeLLM([_call("remove_entities", {"entity_ids": [1]}), _text("Done.")])
    events = list(run_turn(llm, SETTINGS, [], "forget b", query))
    assert [e["name"] for e in events[-1].query["entities"]] == ["a", "c", "d"]


def _without_examples(build):
    """build_messages with the retrieved worked examples cut off the last note: an example may itself
    be a circle around coordinates, and these tests are about the focus note only."""
    def built(*args, **kwargs):
        messages = build(*args, **kwargs)
        content = re.sub(r"\n\nWorked examples[^\n]*(?:\n(?:- |  )[^\n]*)*", "", messages[-1]["content"])
        messages[-1] = {**messages[-1], "content": content}
        return messages
    return built


def test_focus_a_radius_after_a_shown_place_is_around_it():
    from spot_chat.agent import build_messages
    build_messages = _without_examples(build_messages)
    history = [{"role": "user", "content": "wo liegt 49.512, 8.104?"}, {"role": "assistant", "content": "Hier."}]
    note = build_messages(history, "Bäckereien im Umkreis von 200 m", empty_query(), 5)[-1]["content"]
    assert 'type circle, value "49.512, 8.104"' in note
    assert "circle, value" not in build_messages(history, "Bäckereien im Umkreis von 200 m", _query("cafe"), 5)[-1]["content"]
    assert "circle, value" not in build_messages([], "Bäckereien im Umkreis von 200 m", empty_query(), 5)[-1]["content"]


def test_focus_a_new_search_with_its_own_place_after_a_shown_place_gets_no_circle_note():
    from spot_chat.agent import build_messages
    build_messages = _without_examples(build_messages)
    history = [{"role": "user", "content": "where is 49.512, 8.104?"}, {"role": "assistant", "content": "Here."}]
    for message in ("hotels close to a tram stop in Lindenfeld", "museums near Valmont", "cafes"):
        assert "circle, value" not in build_messages(history, message, empty_query(), 5)[-1]["content"], message
    assert "circle, value" in build_messages(history, "any cafes nearby?", empty_query(), 5)[-1]["content"]


def test_focus_a_distance_to_an_object_after_a_shown_place_is_no_radius():
    from spot_chat.agent import build_messages
    build_messages = _without_examples(build_messages)
    for shown in ("show me Lindenfeld", "49.512, 8.104"):
        history = [{"role": "user", "content": shown}, {"role": "assistant", "content": "Here."}]
        note = build_messages(history, "bakeries within 150 m of a bus stop", empty_query(), 5)[-1]["content"]
        assert "circle, value" not in note, shown
    history = [{"role": "user", "content": "show me Lindenfeld"}, {"role": "assistant", "content": "Here."}]
    assert "circle, value" not in build_messages(history, "cafes within 150 m", empty_query(), 5)[-1]["content"]
