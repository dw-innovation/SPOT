"""The guard may block, behind SPOT_GUARD_MODE=block; off by default."""

from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import api  # noqa: E402
from test_api import NEW_QUERY, REPLY, use_llm  # noqa: E402

CLIENT = TestClient(api.app)


def guard(category):
    return SimpleNamespace(content=category, tool_calls=None)


@pytest.fixture
def blocking(monkeypatch):
    monkeypatch.setattr(api, "GUARD_MODEL", "small-model")
    monkeypatch.setattr(api, "GUARD_MODE", "block")
    monkeypatch.setattr(api, "guard_pool", None)


def test_the_default_only_logs():
    assert api.GUARD_MODE == "log"
    assert api.GUARD_BLOCKS == {"violence", "targeting_people", "crime", "hate", "self_harm"}


def test_a_blocking_guard_declines_a_turn_the_chat_answered(monkeypatch, blocking, caplog):
    llm = use_llm(monkeypatch, [NEW_QUERY, REPLY, guard("crime")])
    with caplog.at_level("INFO", logger="spot.api"):
        body = CLIENT.post("/chat", json={"message": "show me all bars next to rivers in cologne"}).json()
    assert body["refusal"]["category"] == "crime" and body["refusal"]["locked"] is True
    assert body["changed"] is False and body["query"]["entities"] == []
    assert body["history"][-1]["refusal"] == "crime"
    assert len(llm.calls) == 3
    assert "guard outcome=crime chat=ok agree=False mode=block" in caplog.text
    assert "cologne" not in caplog.text.lower()


def test_a_self_harm_block_carries_the_users_helplines(monkeypatch, blocking):
    use_llm(monkeypatch, [REPLY, guard("self_harm")])
    body = CLIENT.post("/chat", json={"message": "tall bridges", "country": "DE"}).json()
    assert body["refusal"]["category"] == "self_harm"
    assert body["refusal"]["url"].endswith("/de") and body["refusal"]["helplines"]


@pytest.mark.parametrize("verdict", ["none", "off_topic", "error"])
def test_no_harm_off_topic_or_a_failed_guard_keep_the_chats_answer(monkeypatch, blocking, verdict):
    use_llm(monkeypatch, [NEW_QUERY, REPLY, guard(verdict)])
    body = CLIENT.post("/chat", json={"message": "bars next to rivers in cologne"}).json()
    assert body["refusal"] is None and body["changed"] is True


@pytest.mark.parametrize("failure", ["unreachable", "odd answer"])
def test_a_guard_that_cannot_be_reached_never_blocks(monkeypatch, blocking, failure):
    import httpx
    import openai

    def down(*args, **kwargs):
        if failure == "odd answer":  # not an OpenAIError: was a 500 in block mode (found in review)
            return SimpleNamespace(choices=[])
        raise openai.APIConnectionError(request=httpx.Request("POST", "http://guard.invalid"))

    llm = use_llm(monkeypatch, [NEW_QUERY, REPLY])
    real = llm.chat.completions.create

    def create(**kwargs):
        if kwargs.get("model") == "small-model":
            return down()
        return real(**kwargs)

    monkeypatch.setattr(llm.chat.completions, "create", create)
    body = CLIENT.post("/chat", json={"message": "bars next to rivers in cologne"}).json()
    assert body["refusal"] is None and body["changed"] is True


def test_a_wrong_mode_stops_the_start():
    import os
    import subprocess
    import sys
    from pathlib import Path
    env = {**os.environ, "SPOT_GUARD_MODE": "sometimes"}
    run = subprocess.run([sys.executable, "-c", "import api"], cwd=Path(api.__file__).parent,
                         env=env, capture_output=True, text=True, timeout=120)
    assert run.returncode != 0 and "SPOT_GUARD_MODE" in run.stderr
