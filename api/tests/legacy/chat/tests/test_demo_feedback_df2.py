"""DF2 (the user's test of the demo, 30 Nov 2026): a new request after a search that found nothing replaces the
search; a real follow-up still edits it."""

import copy
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient            # noqa: E402

import api                                           # noqa: E402
from spot_chat.agent import ReplyEvent, run_turn   # noqa: E402
from spot_chat.config import Settings                # noqa: E402
from spot_chat.results import SearchResult, result_hint   # noqa: E402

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


# --- DF2 -----------------------------------------------------------------------------------------------------------

_DEMO_QUERY = {"area": {"type": "circle", "value": "50.935173, 6.953101", "radius": "10 m"},
               "entities": [{"id": 0, "name": "place", "type": "nwr"}], "relations": []}
_COLOGNE = {"area": {"type": "area", "value": "Cologne"},
            "entities": [{"id": 0, "name": "bar", "type": "nwr"}, {"id": 1, "name": "cafe", "type": "nwr"},
                         {"id": 2, "name": "river", "type": "nwr",
                          "properties": [{"name": "name", "operator": "~", "value": "Rhine"}]}],
            "relations": [{"source": 0, "target": 2, "type": "distance", "value": "200 m"},
                          {"source": 1, "target": 2, "type": "distance", "value": "200 m"}]}


def test_df2_an_empty_query_sent_back_is_no_error(monkeypatch):
    monkeypatch.setattr(api, "client", FakeLLM([_call("new_query", _COLOGNE), _text("Bars and cafes by the Rhine.")]))
    body = CLIENT.post("/chat", json={"message": DEMO_2, "query": {"area": {"type": "bbox"}, "entities": []}})
    assert body.status_code == 200
    assert [e["name"] for e in body.json()["query"]["entities"]] == ["bar", "cafe", "river"]


def test_df2_the_empty_result_note_lets_a_new_search_through():
    note = result_hint(SearchResult(status="empty"))
    assert "If the message describes a new search or a change instead, build it" in note


def test_df2_a_new_request_answered_without_a_tool_goes_back_once():
    llm = FakeLLM([
        _text("The search found nothing: the circle is only 10 m wide."),
        _call("new_query", _COLOGNE),
        _text("I set up bars and cafes within 200 m of the Rhine in Cologne."),
    ])
    events = list(run_turn(llm, SETTINGS, [], DEMO_2 + "!", _DEMO_QUERY,
                           search_result=SearchResult(status="empty")))
    assert "'bars', 'cafés'" in llm.calls[1]["messages"][-1]["content"]
    reply = events[-1]
    assert isinstance(reply, ReplyEvent)
    assert [e["name"] for e in reply.query["entities"]] == ["bar", "cafe", "river"]
    assert reply.query["area"] == {"type": "area", "value": "Cologne"}


def test_df2_a_real_follow_up_and_a_question_are_not_pushed_as_new_searches():
    # Result note: a follow-up answered without a tool after a result goes back once, as an edit (not with
    # the new-search check); a question about the results does not.
    llm = FakeLLM([_text("ok"), _text("ok")])
    list(run_turn(llm, SETTINGS, [], "only the ones with outdoor seating", _COLOGNE,
                  search_result=SearchResult(status="empty")))
    assert len(llm.calls) == 2 and "make that change with the edit tools" in llm.calls[1]["messages"][-1]["content"]
    llm = FakeLLM([_text("ok")])
    list(run_turn(llm, SETTINGS, [], "why did it find nothing?", _COLOGNE, search_result=SearchResult(status="empty")))
    assert len(llm.calls) == 1


