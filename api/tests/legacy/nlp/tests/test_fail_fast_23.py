"""Fail fast. The model is asked a bounded number of times and only until it has
answered; a conversion error is final at once; the tag search's faults are 503s; the whole
request has a budget that fits the frontend's 50 s abort. The model and MongoDB are replaced."""

import asyncio
import importlib
import sys
import time
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "app"
GOOD = "area:\n  type: bbox\nentities:\n  - id: 0\n    type: nwr\n    name: cafe\n"


@pytest.fixture
def service(monkeypatch, tmp_path):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("invented prompt")
    for name, value in {"PROMPT_FILE": str(prompt), "LLMHUB_MODEL": "m", "LLMHUB_ENDPOINT": "http://127.0.0.1:9/v1",
                        "LLMHUB_KEY": "k", "MONGO_URI": "mongodb://127.0.0.1:9/?serverSelectionTimeoutMS=100",
                        "MONGO_DB_NAME": "invented", "MONGO_COLLECTION_NAME": "invented", "LOG_FILE": "",
                        "MAX_RETRIES": "3", "REQUEST_BUDGET_SECONDS": "45"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(APP))
    for name in ("main", "llmhub_inference", "imr_check", "adopt_generation"):
        sys.modules.pop(name, None)
    main = importlib.import_module("main")
    llmhub = importlib.import_module("llmhub_inference")
    adopt = importlib.import_module("adopt_generation")
    logged, sleeps, asked = [], [], []

    async def log(document):
        logged.append(document)

    real_sleep = asyncio.sleep

    async def sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(main, "log_to_mongodb", log)
    monkeypatch.setattr(main.asyncio, "sleep", sleep)
    from fastapi.testclient import TestClient

    def call(answers=(GOOD,), search=None):
        """answers: what each model call returns (an Exception is raised)."""
        queue = list(answers)

        async def query(sentence, environment):
            asked.append(sentence)
            item = queue.pop(0) if len(queue) > 1 else queue[0]
            if isinstance(item, BaseException):
                raise item
            if callable(item):
                return await item()
            return llmhub.LLMHubResponse(content=item)

        monkeypatch.setattr(llmhub, "query", query)
        if search is not None:
            monkeypatch.setattr(adopt, "search_osm_tag", search)
        else:
            async def ok(word):
                return [{"imr": [{"or": [{"key": "amenity", "operator": "=", "value": word}]}]}]
            monkeypatch.setattr(adopt, "search_osm_tag", ok)
        return TestClient(main.app).post("/transform-sentence-to-imr", json={
            "sentence": "Cafes in Bonn", "model": "llmhub", "username": "t", "environment": "test"},
            headers={"X-Spot-Log-Consent": "yes"})

    yield call, main, adopt, llmhub, monkeypatch, asked, sleeps, logged
    for name in ("main", "llmhub_inference", "imr_check", "adopt_generation"):
        sys.modules.pop(name, None)


def test_a_conversion_error_is_answered_at_once_not_after_ten_tries(service):
    call, main, adopt, llmhub, mp, asked, sleeps, logged = service
    response = call(answers=("I cannot help with that.",))
    assert response.status_code == 502 and response.json()["errorType"] == "modelOutputInvalid"
    assert len(asked) == 1 and sleeps == []                      # one model call, no waiting
    assert logged[-1]["attempts"] == 1


def test_a_bug_in_the_conversion_is_not_retried_either(service):
    call, main, adopt, llmhub, mp, asked, sleeps, logged = service

    async def broken(parsed):
        raise RuntimeError("invented bug")

    mp.setattr(main.MODEL_INFERENCES["llmhub"], "adopt", broken)
    response = call()
    assert response.status_code == 500 and len(asked) == 1 and sleeps == []


def test_a_model_that_fails_is_asked_three_times_with_short_waits(service):
    call, main, adopt, llmhub, mp, asked, sleeps, logged = service
    response = call(answers=(ConnectionError("hub down"),))
    assert response.status_code == 503 and response.json()["errorType"] == "modelUnavailable"
    assert len(asked) == 3 and sleeps == [1, 2]
    assert "failed after 3 attempts" in response.json()["message"]


def test_a_model_that_recovers_on_the_second_try_succeeds(service):
    call, main, adopt, llmhub, mp, asked, sleeps, logged = service
    response = call(answers=(ConnectionError("blip"), GOOD))
    assert response.status_code == 200 and len(asked) == 2 and logged[-1]["attempts"] == 2


def test_the_request_stops_at_its_budget(service):
    call, main, adopt, llmhub, mp, asked, sleeps, logged = service
    mp.setattr(main, "REQUEST_BUDGET_SECONDS", 0.3)

    async def hang():
        await asyncio.Event().wait()

    started = time.monotonic()
    response = call(answers=(hang,))
    assert time.monotonic() - started < 3
    assert response.status_code == 503 and response.json()["errorType"] == "modelUnavailable"
    assert "budget" in response.json()["message"] and len(asked) == 1


def test_the_defaults_fit_the_frontends_abort(service):
    call, main, adopt, llmhub, mp, asked, sleeps, logged = service
    assert main.MAX_RETRIES == 3 and main.REQUEST_BUDGET_SECONDS < 50
    assert llmhub.llm.request_timeout == 40 and llmhub.llm.max_retries == 0
    assert adopt.TAG_SEARCH_TIMEOUT_SECONDS == 10


def test_a_tag_search_answer_that_is_not_json_is_a_503_not_a_502(service):
    call, main, adopt, llmhub, mp, asked, sleeps, logged = service

    class NotJson:
        def raise_for_status(self):
            pass

        def json(self):
            raise ValueError("Expecting value")

    class Client:
        async def get(self, **kw):
            return NotJson()

    mp.setattr(adopt, "tag_search_client", lambda: Client())
    mp.setattr(adopt, "SEARCH_ENDPOINT", "http://tag-search.invalid/api/search")
    response = call(search=adopt.search_osm_tag)
    assert response.status_code == 503 and response.json()["errorType"] == "tagSearchUnavailable"
    assert len(asked) == 1


def test_an_unset_search_endpoint_is_a_503(service):
    call, main, adopt, llmhub, mp, asked, sleeps, logged = service
    mp.setattr(adopt, "SEARCH_ENDPOINT", None)
    response = call(search=adopt.search_osm_tag)
    assert response.status_code == 503 and response.json()["errorType"] == "tagSearchUnavailable"
    assert "SEARCH_ENDPOINT" in response.json()["message"]


def test_a_tag_search_that_times_out_is_a_503(service):
    call, main, adopt, llmhub, mp, asked, sleeps, logged = service
    import httpx

    async def slow(word):
        raise httpx.ReadTimeout("no answer")

    response = call(search=slow)
    assert response.status_code == 503 and response.json()["errorType"] == "tagSearchUnavailable" and len(asked) == 1


def test_live_answers_without_asking_a_dependency(service):
    call, main, *_ = service
    from fastapi.testclient import TestClient

    assert TestClient(main.app).get("/live").status_code == 200
