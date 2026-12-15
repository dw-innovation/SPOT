"""The NLP needs the service token on every route but /health, and refuses
a request that is too big."""

import importlib
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

APP = Path(__file__).resolve().parents[1] / "app"
SECRET = "invented-secret-0123456789"
BODY = {"sentence": "Cafes in Bonn", "model": "llmhub", "username": "test", "environment": "test"}


@pytest.fixture
def main(monkeypatch, tmp_path):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("invented prompt")
    for name, value in {"PROMPT_FILE": str(prompt), "LLMHUB_MODEL": "invented-model",
                        "LLMHUB_ENDPOINT": "http://127.0.0.1:9/v1", "LLMHUB_KEY": "invented-key",
                        "MONGO_URI": "mongodb://127.0.0.1:9/?serverSelectionTimeoutMS=100",
                        "MONGO_DB_NAME": "invented", "MONGO_COLLECTION_NAME": "invented",
                        "SERVICE_AUTH": "on", "SERVICE_TOKEN_SECRET": SECRET}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(APP))
    for name in ("main", "llmhub_inference", "imr_check", "adopt_generation", "service_auth"):
        sys.modules.pop(name, None)
    return importlib.import_module("main")


def token(main, **kw):
    return {"Authorization": "Bearer " + sys.modules["service_auth"].mint(SECRET, **kw)}


def test_no_token_is_refused(main):
    answer = TestClient(main.app).post("/transform-sentence-to-imr", json=BODY)
    assert answer.status_code == 401 and answer.json()["errorType"] == "unauthenticated"


def test_a_wrong_token_is_refused(main):
    bad = {"Authorization": "Bearer " + sys.modules["service_auth"].mint("another-secret-0123456789")}
    assert TestClient(main.app).post("/transform-sentence-to-imr", json=BODY, headers=bad).status_code == 401


def test_a_valid_token_reaches_the_route(main):
    answer = TestClient(main.app).post("/transform-sentence-to-imr", json={**BODY, "model": "t5"}, headers=token(main))
    assert answer.status_code == 400 and answer.json()["errorType"] == "unknownModel"


def test_health_needs_no_token(main):
    assert TestClient(main.app).get("/health").status_code in (200, 503)


def test_the_service_does_not_start_without_a_secret(main, monkeypatch):
    import asyncio

    monkeypatch.setenv("SERVICE_TOKEN_SECRET", "")
    with pytest.raises(RuntimeError):
        asyncio.run(main.check_secret_and_build_index())


def test_a_too_long_sentence_is_refused_before_the_model(main):
    answer = TestClient(main.app).post("/transform-sentence-to-imr", headers=token(main),
                                       json={**BODY, "sentence": "a" * (main.MAX_SENTENCE_CHARS + 1)})
    assert answer.status_code == 400 and answer.json()["errorType"] == "invalidInput"


def test_a_long_username_or_environment_is_refused(main):
    for field in ("username", "environment", "model"):
        answer = TestClient(main.app).post("/transform-sentence-to-imr", headers=token(main),
                                           json={**BODY, field: "x" * 129})
        assert answer.status_code == 400 and answer.json()["errorType"] == "invalidInput", field


def test_a_monitor_call_is_recorded_as_monitor_whatever_the_body_says(main):
    """The analytics leave out username == "monitor", so the NLP sets it from the token."""
    from types import SimpleNamespace
    body = main.RequestBody(**BODY)
    monitor = SimpleNamespace(state=SimpleNamespace(caller="monitor"))
    frontend = SimpleNamespace(state=SimpleNamespace(caller="frontend"))
    assert main.username_of(monitor, body) == "monitor"
    assert main.username_of(frontend, body) == "test"
    assert main.username_of(None, body) == "test"


def test_a_token_with_the_monitor_scope_is_the_monitors_whatever_its_subject(main):
    """The label followed the token's subject only, so a monitor token minted
    with another subject was recorded under the name in the body."""
    from types import SimpleNamespace
    body = main.RequestBody(**BODY)
    assert main.username_of(SimpleNamespace(state=SimpleNamespace(caller="canary", scope="monitor")), body) == "monitor"
    assert main.username_of(SimpleNamespace(state=SimpleNamespace(caller="frontend", scope="service")), body) == "test"
    seen = []
    original = main.username_of
    main.username_of = lambda request, b: seen.append(original(request, b)) or seen[-1]
    TestClient(main.app).post("/transform-sentence-to-imr", json={**BODY, "model": "llmhub"},
                              headers=token(main, sub="canary", scope="monitor"))
    assert seen == ["monitor"]   # through the middleware, from a real token
