"""Points 5 and 6 of a review (the chat's part): the tools' time counts towards the
turn limit, the blocking guard shares the turn's budget, and a junk or negative number setting stops
the start with a message that names it."""

import importlib
import sys
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import api  # noqa: E402
from spot_chat import agent  # noqa: E402
from spot_chat.query import empty_query  # noqa: E402
from spot_chat.config import load_settings, number_setting  # noqa: E402
from test_api import NEW_QUERY, REPLY, use_llm  # noqa: E402

CLIENT = TestClient(api.app)


class Clock:
    """A monotonic clock the test moves: each tool call takes `step` seconds."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_the_tools_time_counts_towards_the_turn_limit(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(agent.time, "monotonic", clock)
    real = agent.execute_tool

    def slow(query, name, arguments, message=None):
        clock.now += 30          # one tag lookup that waits for a slow service
        return real(query, name, arguments, message)

    monkeypatch.setattr(agent, "execute_tool", slow)
    two_tools = SimpleNamespace(content=None, tool_calls=[
        SimpleNamespace(id="a", function=SimpleNamespace(name="new_query", arguments=NEW_QUERY.tool_calls[0].function.arguments)),
        SimpleNamespace(id="b", function=SimpleNamespace(name="new_query", arguments=NEW_QUERY.tool_calls[0].function.arguments)),
        SimpleNamespace(id="c", function=SimpleNamespace(name="new_query", arguments=NEW_QUERY.tool_calls[0].function.arguments))])
    llm = use_llm(monkeypatch, [two_tools, REPLY])
    settings = api.settings.__class__(**{**api.settings.__dict__, "turn_timeout": 45.0})
    events = list(agent.run_turn(llm, settings, [], "bars next to rivers in cologne", empty_query()))
    assert isinstance(events[-1], agent.ErrorEvent) and events[-1].timed_out
    tool_events = [e for e in events if isinstance(e, agent.ToolEvent)]
    assert len(tool_events) == 2           # the third call is not made: 60 s of the 45 are used, and the next round is not asked
    assert len(llm.calls) == 1             # and the model is not asked again


def test_the_blocking_guard_shares_the_turn_budget(monkeypatch):
    monkeypatch.setattr(api, "GUARD_MODEL", "small-model")
    monkeypatch.setattr(api, "GUARD_MODE", "block")
    monkeypatch.setattr(api, "guard_pool", None)
    seen = []
    monkeypatch.setattr(api, "classify", lambda client, model, conversation, message, query, timeout=30.0:
                        seen.append(timeout) or "none")
    clock = Clock()
    real = agent.run_turn

    def slow_turn(*args, **kwargs):
        for event in real(*args, **kwargs):
            yield event
        clock.now += 44          # the turn used 44 of its 45 s
    monkeypatch.setattr(api.time, "monotonic", clock)
    monkeypatch.setattr(api, "run_turn", slow_turn)
    use_llm(monkeypatch, [NEW_QUERY, REPLY])
    assert CLIENT.post("/chat", json={"message": "show me all bars next to rivers in cologne"}).status_code == 200
    assert seen == [pytest.approx(5.0)]           # 49 - 44, not the 10 s of SPOT_GUARD_TIMEOUT
    # with nothing left the guard is skipped (it fails open, as a guard that errors does)
    seen.clear()
    clock.now = 1000.0
    monkeypatch.setattr(api, "run_turn", lambda *a, **k: (e for e in _after(real, clock, 48.8, *a, **k)))
    use_llm(monkeypatch, [NEW_QUERY, REPLY])
    assert CLIENT.post("/chat", json={"message": "show me all bars next to rivers in cologne"}).status_code == 200
    assert seen == []


def _after(real, clock, seconds, *args, **kwargs):
    for event in real(*args, **kwargs):
        yield event
    clock.now += seconds


@pytest.mark.parametrize("name,value", [("LLM_TURN_TIMEOUT", "-1"), ("LLM_TURN_TIMEOUT", "soon"), ("LLM_TURN_TIMEOUT", "nan"),
                                        ("LLM_TIMEOUT", "0"), ("LLM_TIMEOUT", "-5"), ("LLM_TIMEOUT", "x"),
                                        ("LLM_MAX_TOOL_ROUNDS", "0"), ("LLM_MAX_TOOL_ROUNDS", "2.5")])
def test_a_junk_number_stops_the_start_with_its_name(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        load_settings()


def test_good_values_and_the_off_switch_load(monkeypatch):
    monkeypatch.setenv("LLM_TURN_TIMEOUT", "0")
    assert load_settings().turn_timeout == 0
    monkeypatch.setenv("LLM_TURN_TIMEOUT", "30")
    monkeypatch.setenv("LLM_TIMEOUT", "60")
    monkeypatch.setenv("LLM_MAX_TOOL_ROUNDS", "4")
    settings = load_settings()
    assert (settings.turn_timeout, settings.timeout, settings.max_tool_rounds) == (30.0, 60.0, 4)


def test_the_api_does_not_start_with_a_junk_setting(monkeypatch):
    monkeypatch.setenv("SERVICE_AUTH", "off")
    for name, value in (("LLM_TURN_TIMEOUT", "-1"), ("SPOT_GUARD_TIMEOUT", "-3"), ("SPOT_RATE_LIMIT", "many")):
        monkeypatch.setenv(name, value)
        sys.modules.pop("api", None)
        with pytest.raises(ValueError, match=name):
            importlib.import_module("api")
        monkeypatch.delenv(name)
    sys.modules["api"] = api


def test_number_setting_reads_unset_and_empty_as_the_default(monkeypatch):
    monkeypatch.delenv("X_SETTING", raising=False)
    assert number_setting("X_SETTING", "7", int, 1) == 7
    monkeypatch.setenv("X_SETTING", "  ")
    assert number_setting("X_SETTING", "7", int, 1) == 7
