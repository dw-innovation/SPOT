"""Check and repair (invented sentences only).

Repair        the coverage check's repair round is recorded: the notes it showed the model and those still true of
              the final query, on the reply event, in evaluate.py's rows and in the API's log line (counts only)
"""

import copy
import json
import logging
from types import SimpleNamespace

from fastapi.testclient import TestClient

import api
import evaluate
from spot_chat.agent import ReplyEvent, run_turn
from spot_chat.config import Settings
from spot_chat.query import empty_query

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


def _new_query(*names, relations=()):
    return _call("new_query", {"area": {"type": "area", "value": "Lindenfeld"},
                               "entities": [{"id": i, "name": n} for i, n in enumerate(names)],
                               "relations": list(relations)})


# --- Repair ------------------------------------------------------------------------------------------------------

MESSAGE = "bakeries within 300 m of a tram stop in Lindenfeld"
LOST = _new_query("bakery", "tram stop", relations=[{"source": 0, "target": 1, "type": "distance", "value": "50 m"}])
FIX = _call("update_relation", {"source": 0, "target": 1, "value": "300 m"})


def _reply(llm, message=MESSAGE):
    return [e for e in run_turn(llm, SETTINGS, [], message, empty_query()) if isinstance(e, ReplyEvent)][-1]


def test_repair_a_repair_round_that_fixes_records_its_notes_and_none_left():
    reply = _reply(FakeLLM([LOST, _text("Done."), FIX, _text("Searching within 300 m.")]))
    assert any("300 m" in note for note in reply.repair_notes)
    assert reply.repair_left == []


def test_repair_a_repair_round_that_does_not_fix_records_what_is_left():
    reply = _reply(FakeLLM([LOST, _text("Done."), _text("Kept as it is.")]))
    assert reply.repair_notes and reply.repair_left == reply.repair_notes


def test_repair_no_round_no_record():
    right = _new_query("bakery", "tram stop", relations=[{"source": 0, "target": 1, "type": "distance",
                                                          "value": "300 m"}])
    reply = _reply(FakeLLM([right, _text("Searching.")]))
    assert reply.repair_notes == [] and reply.repair_left == []


def test_repair_evaluate_keeps_the_round(monkeypatch):
    llm = FakeLLM([LOST, _text("Done."), _text("Kept as it is.")])
    run = evaluate.run_sentence(llm, SETTINGS, MESSAGE, None, False, retries=0)
    assert run["repair_notes"] and run["repair_left"]


def test_repair_the_api_logs_the_round_as_counts(monkeypatch, caplog):
    llm = FakeLLM([LOST, _text("Done."), FIX, _text("Searching within 300 m.")])
    monkeypatch.setattr(api, "client", llm)
    with caplog.at_level(logging.INFO, logger="spot.api"):
        response = CLIENT.post("/chat", json={"message": MESSAGE, "history": []})
    assert response.status_code == 200
    line = next(r.getMessage() for r in caplog.records if "chat outcome=" in r.getMessage())
    assert line.endswith("repair=1/0") and "Lindenfeld" not in line


# --- Coverage ----------------------------------------------------------------------------------------------------
