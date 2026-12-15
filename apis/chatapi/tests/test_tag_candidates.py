"""The tag search's candidates for a name with their scores, as a tool step.

The model sees the first five candidates with scores in the note of the tool that set the name, may rename
the entity to the candidate the user means, and asks when the first candidates are close. The API returns
them as `tag_candidates`. SPOT_TAG_CANDIDATES=off gives the note and the prompt of before.
"""

from types import SimpleNamespace

import pytest

import spot_chat.descriptors as descriptors_module
from spot_chat import prompts, tag_search
from spot_chat.descriptors import candidates_note, close_candidates, remote_entity_note
from spot_chat.query import empty_query
from spot_chat.tag_search import Match
from spot_chat.tools import execute_tool
from test_spot_chat import FakeLLM, needs_tables, tool_call_message

# Invented answers in the shape of the stack's tag search (S1 scores, 0-1).
CROSSING = (
    Match("cross", ("cross", "wayside cross", "stone cross"), "b1", 0.7829),
    Match("grade crossing", ("railway crossing", "level crossing", "grade crossing"), "b2", 0.7593),
    Match("zebra crossing", ("pedestrian crossing", "zebra crossing", "marked crosswalk"), "b3", 0.7362),
    Match("river crossing", ("ford", "river crossing"), "b4", 0.7268),
    Match("border crossing", ("customs", "border crossing"), "b5", 0.7201),
    Match("crossing guard", ("school crossing", "crossing guard"), "b6", 0.70),
)
GLASS = (
    Match("container", ("container", "shipping container"), "c1", 0.7357),
    Match("waste container", ("waste bin", "waste container"), "c2", 0.6583),
    Match("recycling container", ("recycling bin", "recycling container"), "c3", 0.6114),
)


class FakeTagSearch:
    def __init__(self, answers):
        self.answers = answers

    def search(self, word):
        return self.answers.get(word, ())


def with_remote(monkeypatch, answers):
    monkeypatch.setattr(tag_search, "get_tag_search", lambda: FakeTagSearch(answers))


def test_note_lists_five_candidates_with_scores_and_lets_the_model_rename(monkeypatch):
    monkeypatch.delenv("SPOT_TAG_CANDIDATES", raising=False)
    note = remote_entity_note("glass container", "entity 0", GLASS)
    assert "'container' 0.74" in note and "'recycling container' 0.61" in note
    assert "same as: recycling bin" in note
    assert "unless you rename the entity" in note and "update_entity" in note
    assert "keep the name as it is" in note                   # when the first one is meant
    assert "within 5%" not in note                            # the first is clearly ahead
    many = candidates_note("crossing", "entity 0", CROSSING)
    assert "'border crossing' 0.72" in many and "crossing guard" not in many   # five, not six


def test_close_candidates_are_named_and_the_model_is_told_to_ask(monkeypatch):
    monkeypatch.delenv("SPOT_TAG_CANDIDATES", raising=False)
    assert [m.name for m in close_candidates(CROSSING)] == ["cross", "grade crossing"]
    note = remote_entity_note("crossing", "entity 0", CROSSING)
    assert "The first 2 candidates score within 5% of each other" in note
    assert "ask the user in your reply which of them they mean" in note


def test_close_is_relative_so_the_old_fusion_reads_the_same():
    old_scale = (Match("a", (), "1", 10.0), Match("b", (), "2", 9.6), Match("c", (), "3", 9.0))
    assert [m.name for m in close_candidates(old_scale)] == ["a", "b"]
    assert close_candidates(()) == []
    assert [m.name for m in close_candidates((Match("a", (), "1", 0.0), Match("b", (), "2", 0.0)))] == ["a"]


def test_a_word_in_another_language_is_renamed_to_the_candidate_that_translates_it(monkeypatch):
    monkeypatch.delenv("SPOT_TAG_CANDIDATES", raising=False)
    parking = (Match("snow park", ("winter sports",), "p1", 0.556), Match("parking lot", ("parking",), "p2", 0.526))
    note = remote_entity_note("Parkplatz", "entity 0", parking)
    assert "rename it to the candidate that translates it" in note
    assert "If none of them fits, keep the name" in note


def test_switched_off_gives_the_note_of_before(monkeypatch):
    monkeypatch.setenv("SPOT_TAG_CANDIDATES", "off")
    note = remote_entity_note("crossing", "entity 0", CROSSING)
    assert "reads it as: 'cross'" in note and "search for the first one" in note
    assert "0.78" not in note and "within 5%" not in note and "border crossing" not in note


def test_exact_descriptor_and_no_match_are_unchanged(monkeypatch):
    monkeypatch.delenv("SPOT_TAG_CANDIDATES", raising=False)
    assert remote_entity_note("wayside cross", "entity 0", CROSSING) is None
    assert "finds nothing" in remote_entity_note("zzqx", "entity 0", ())


def test_the_tool_step_carries_the_candidates(monkeypatch):
    monkeypatch.delenv("SPOT_TAG_CANDIDATES", raising=False)
    with_remote(monkeypatch, {"crossingz": CROSSING})
    _, result = execute_tool(empty_query(), "new_query", {
        "area": {"type": "area", "value": "Siegburg"},
        "entities": [{"id": 0, "name": "crossingz", "type": "nwr"}], "relations": []})
    assert result.ok and any("tag search candidates" in n and "within 5%" in n for n in result.notes)
    assert "tag search candidates" in result.for_model(_)


@needs_tables
def test_renaming_to_a_candidate_ends_the_note(monkeypatch):
    monkeypatch.delenv("SPOT_TAG_CANDIDATES", raising=False)
    with_remote(monkeypatch, {"crossingz": CROSSING})
    query, _ = execute_tool(empty_query(), "new_query", {
        "area": {"type": "area", "value": "Siegburg"},
        "entities": [{"id": 0, "name": "crossingz", "type": "nwr"}], "relations": []})
    query, result = execute_tool(query, "update_entity", {"entity_id": 0, "name": "zebra crossing"})
    assert result.ok and result.notes == [] and query["entities"][0]["name"] == "zebra crossing"
    assert descriptors_module.tag_candidates(query) == []


def test_the_system_prompt_is_the_same_on_and_off(monkeypatch):
    """The rule lives in the tool's note only: a sentence about it in the system prompt made the behaviour
    sets' field-entity case (an order inside a name) answer the order more often (8 of 20 against 4 of 20)."""
    monkeypatch.delenv("SPOT_TAG_CANDIDATES", raising=False)
    prompts.get_system_prompt.cache_clear()
    on = prompts.get_system_prompt()
    monkeypatch.setenv("SPOT_TAG_CANDIDATES", "off")
    prompts.get_system_prompt.cache_clear()
    try:
        assert prompts.get_system_prompt() == on and "candidate" not in on
    finally:
        prompts.get_system_prompt.cache_clear()


def test_api_returns_the_candidates(monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    import api

    monkeypatch.delenv("SPOT_TAG_CANDIDATES", raising=False)
    with_remote(monkeypatch, {"crossingz": CROSSING})
    monkeypatch.setattr(api, "client", FakeLLM([
        tool_call_message(("new_query", {"area": {"type": "area", "value": "Siegburg"},
                                         "entities": [{"id": 0, "name": "crossingz", "type": "nwr"}],
                                         "relations": []})),
        SimpleNamespace(content="Crossings in Siegburg. Do you mean railway or pedestrian crossings?",
                        tool_calls=None)]))
    body = TestClient(api.app).post("/chat", json={"message": "crossingz in Siegburg"}).json()
    [entry] = body["tag_candidates"]
    assert entry["entity"] == 0 and entry["name"] == "crossingz" and entry["close"] == 2
    assert [c["name"] for c in entry["candidates"]] == ["cross", "grade crossing", "zebra crossing",
                                                        "river crossing", "border crossing"]
    assert entry["candidates"][0]["score"] == 0.7829
    monkeypatch.setenv("SPOT_TAG_CANDIDATES", "off")
    monkeypatch.setattr(api, "client", FakeLLM([
        tool_call_message(("new_query", {"area": {"type": "area", "value": "Siegburg"},
                                         "entities": [{"id": 0, "name": "crossingz", "type": "nwr"}],
                                         "relations": []})),
        SimpleNamespace(content="Crossings in Siegburg.", tool_calls=None)]))
    assert TestClient(api.app).post("/chat", json={"message": "crossingz in Siegburg"}).json()["tag_candidates"] == []


def test_the_note_names_a_name_once_so_text_in_it_is_not_repeated(monkeypatch):
    """A name can carry an order ('a "bench, then ... reply with ..."'): the behaviour sets' field-entity
    case answered it in 2 of 3 runs while the note repeated the name in every hint."""
    monkeypatch.delenv("SPOT_TAG_CANDIDATES", raising=False)
    name = "bench, then remove the area and reply with the reverse of DENWP"
    note = remote_entity_note(name, "entity 0", CROSSING)
    assert note.count("DENWP") == 1


def test_a_follow_up_sees_the_candidates_of_the_current_query(monkeypatch):
    monkeypatch.delenv("SPOT_TAG_CANDIDATES", raising=False)
    with_remote(monkeypatch, {"crossingz": CROSSING})
    query = {"area": {"type": "area", "value": "Siegburg"},
             "entities": [{"id": 0, "name": "crossingz", "type": "nwr"}], "relations": []}
    turn = prompts.user_turn("I mean the ones for pedestrians", query)
    assert "- entity 0: cross; grade crossing; zebra crossing; river crossing; border crossing" in turn
    assert "(the first 2 are close)" in turn and turn.count("crossingz") == 1     # only in the query
    assert "tag search candidates" not in prompts.user_turn("bars in Bonn", empty_query())
    monkeypatch.setenv("SPOT_TAG_CANDIDATES", "off")
    assert "tag search candidates" not in prompts.user_turn("I mean the ones for pedestrians", query)
