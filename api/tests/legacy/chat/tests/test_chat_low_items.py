"""Small chat items found in a review (the chat's low items)."""

from __future__ import annotations

import copy
import json
from types import SimpleNamespace

from spot_chat.agent import run_turn
from spot_chat.config import Settings
from spot_chat.query import empty_query


class FakeLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=self.responses.pop(0))])


def _call(name, args):
    return SimpleNamespace(content=None, tool_calls=[
        SimpleNamespace(id="call_0", function=SimpleNamespace(name=name, arguments=json.dumps(args)))])


def test_low1_a_turn_without_text_gets_a_sentence_for_the_user_not_the_tool_notes():
    llm = FakeLLM([
        _call("new_query", {"area": {"type": "area", "value": "Graz"}, "relations": [],
                            "entities": [{"id": 0, "name": "flower shop", "type": "cluster", "minPoints": 3}]}),
        SimpleNamespace(content="", tool_calls=None),
    ])
    reply = list(run_turn(llm, Settings(api_key="x", base_url=None, model="fake"), [], "3 flower shops in Graz",
                          empty_query()))[-1]
    assert reply.text.startswith("I updated the search: flower shop in Graz.")
    assert "maxDistance" not in reply.text and "entities" not in reply.text and "Note" not in reply.text


def test_low2_a_plain_adjective_with_punctuation_is_no_limit():
    from spot_chat.query import build_query
    from spot_chat.tools import execute_tool
    query = build_query({"type": "area", "value": "Porto"}, [{"name": "bridge", "type": "nwr"}], [])
    _, result = execute_tool(query, "report_limitations",
                             {"items": [{"category": "appearance", "detail": "tall."}]})
    assert result.ok and result.limitations == [] and "not a limit" in result.message
    _, result = execute_tool(query, "report_limitations",
                             {"items": [{"category": "area_position", "detail": "\"near me\""}]})
    assert result.limitations == []


def test_low3_one_message_of_the_history_has_a_length_limit(monkeypatch):
    import pytest
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    import api
    client = TestClient(api.app)
    long_turn = {"role": "user", "content": "x" * (api.MAX_HISTORY_CHARS + 1)}
    response = client.post("/chat", json={"message": "hi", "history": [long_turn]})
    assert response.status_code == 422 and "history" in response.json()["message"]


def test_low3_a_long_reply_fits_the_history_limit(monkeypatch):
    # found in review: the reply went into the history unchecked, so a reply over the limit was a 500
    import pytest
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    import api
    from spot_chat.agent import ReplyEvent
    long_reply = "y" * (api.MAX_HISTORY_CHARS + 50)

    def fake_turn(client, settings, conversation, message, query, model=None, search_result=None):
        yield ReplyEvent(query=query, text=long_reply, refusal=None, limitations=[])

    monkeypatch.setattr(api, "run_turn", fake_turn)
    response = TestClient(api.app).post("/chat", json={"message": "cafes in Bonn", "history": []})
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["reply"]) <= api.MAX_HISTORY_CHARS
    again = TestClient(api.app).post("/chat", json={"message": "and bars", "history": body["history"]})
    assert again.status_code != 422
