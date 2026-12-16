"""Fail fast: the API ends a turn after 45 s by default (below the frontend's 50 s abort), and the
library does not retry a failed model call past it."""

import importlib
import sys


def load_api(monkeypatch, turn_timeout=None):
    if turn_timeout is None:
        monkeypatch.delenv("LLM_TURN_TIMEOUT", raising=False)
    else:
        monkeypatch.setenv("LLM_TURN_TIMEOUT", turn_timeout)
    monkeypatch.setenv("SERVICE_AUTH", "off")
    sys.modules.pop("api", None)
    module = importlib.import_module("api")
    return module


def test_the_api_has_a_turn_limit_below_the_frontends_abort_by_default(monkeypatch):
    api = load_api(monkeypatch)
    assert api.settings.turn_timeout == 45.0 < 50
    assert api.client.max_retries == 0  # a retry would run past the limit
    sys.modules.pop("api", None)


def test_the_limit_can_be_set_or_switched_off(monkeypatch):
    assert load_api(monkeypatch, "30").settings.turn_timeout == 30.0
    off = load_api(monkeypatch, "0")
    assert off.settings.turn_timeout == 0.0 and off.client.max_retries == 2
    sys.modules.pop("api", None)
