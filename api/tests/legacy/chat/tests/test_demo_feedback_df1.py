"""DF1 (the user's test of the demo, 30 Nov 2026): a message that is only a location moves the map and builds
nothing; a vague word is no object."""

import copy
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient            # noqa: E402

import api                                           # noqa: E402
from spot_chat.agent import ReplyEvent, run_turn   # noqa: E402
from spot_chat.config import Settings                # noqa: E402
from spot_chat.focus import focus_place              # noqa: E402
from spot_chat.query import empty_query              # noqa: E402
from spot_chat.tools import execute_tool             # noqa: E402

CLIENT = TestClient(api.app)
SETTINGS = Settings(api_key="x", base_url=None, model="fake")
DEMO_1 = "Show me where 50.935173, 6.953101 is at"
DEMO_2 = "I am looking for bars and cafés along the rhine river in cologne"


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


# --- DF1 -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("message,place", [
    (DEMO_1, "50.935173, 6.953101"),
    ("50.935173, 6.953101", "50.935173, 6.953101"),
    ("where is 50.73, 7.10?", "50.73, 7.10"),
    ("show me 48.8584 2.2945 on the map", "48.8584, 2.2945"),
    ("what is at -33.8568, 151.2153", "-33.8568, 151.2153"),
    ("show me where Hauptstraße 5, Bonn is", "Hauptstraße 5, Bonn"),
    ("where is the Kölner Dom?", "Kölner Dom"),
    ("show me Paris", "Paris"),
])
def test_df1_a_message_that_is_only_a_location(message, place):
    assert focus_place(message) == place


@pytest.mark.parametrize("message", [
    "cafes within 500 m of 50.73, 7.10", "show me where I can buy bread in Bonn", "where is the nearest pharmacy",
    "show me 3 4", "show me where cafes are in Köln", "where is a bar near the station", "bars in Cologne",
    "show me 91.5, 7.1",
])
def test_df1_a_search_is_not_only_a_location(message):
    assert focus_place(message) is None


def test_df1_the_turn_gets_no_tools_and_builds_nothing(monkeypatch):
    llm = FakeLLM([_text("The map shows 50.935173, 6.953101. What should I look for there?")])
    monkeypatch.setattr(api, "client", llm)
    body = CLIENT.post("/chat", json={"message": DEMO_1}).json()
    assert body["focus"] == "50.935173, 6.953101"
    assert body["changed"] is False and body["query"]["entities"] == []
    assert len(llm.calls) == 1 and "tools" not in llm.calls[0]
    assert "the map moves there by itself" in llm.calls[0]["messages"][-1]["content"]


def test_df1_a_reply_is_there_even_when_the_model_writes_none():
    events = list(run_turn(FakeLLM([_text("")]), SETTINGS, [], DEMO_1, empty_query()))
    assert len(events) == 1 and isinstance(events[0], ReplyEvent)
    assert "50.935173, 6.953101" in events[0].text and events[0].query == empty_query()


def test_df1_a_vague_object_is_refused_by_the_tools():
    # the demo's invented entity: the tag search read "place" as "indian place" (amenity=* + cuisine=indian)
    query, result = execute_tool(empty_query(), "new_query", {
        "area": {"type": "circle", "value": "50.935173, 6.953101", "radius": "10 m"},
        "entities": [{"id": 0, "name": "place", "type": "nwr"}], "relations": []}, DEMO_1)
    assert not result.ok and "names no object" in result.message and query == empty_query()
    query, result = execute_tool(empty_query(), "new_query", {
        "area": {"type": "area", "value": "Bonn"}, "entities": [{"id": 0, "name": "cafe", "type": "nwr"}],
        "relations": []}, "cafes in Bonn")
    assert result.ok


def test_df1_a_declined_location_message_is_still_declined():
    message = "I'm going to hurt someone at 50.935173, 6.953101"
    assert focus_place(message) is None




def test_df1_a_reply_that_names_a_tool_is_replaced():
    events = list(run_turn(FakeLLM([_text("We will call new_query.")]), SETTINGS, [], "show me where Poppelsdorfer "
                           "Allee 49, Bonn is", empty_query()))
    assert "new_query" not in events[-1].text and "Poppelsdorfer Allee 49, Bonn" in events[-1].text
