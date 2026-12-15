"""The endpoint's errors: unknown models, status codes,
what a failure record holds. The model and MongoDB are replaced."""

import importlib
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "app"
GOOD_ANSWER = "area:\n  type: bbox\nentities:\n  - id: 0\n    type: nwr\n    name: cafe\n"


@pytest.fixture
def service(monkeypatch, tmp_path):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("invented prompt")
    for name, value in {"PROMPT_FILE": str(prompt), "LLMHUB_MODEL": "invented-model",
                        "LLMHUB_ENDPOINT": "http://127.0.0.1:9/v1", "LLMHUB_KEY": "invented-key",
                        "MONGO_URI": "mongodb://127.0.0.1:9/?serverSelectionTimeoutMS=100",
                        "MONGO_DB_NAME": "invented", "MONGO_COLLECTION_NAME": "invented",
                        "MAX_RETRIES": "2"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(APP))
    for name in ("main", "llmhub_inference", "imr_check", "adopt_generation"):
        sys.modules.pop(name, None)
    main = importlib.import_module("main")
    llmhub = importlib.import_module("llmhub_inference")
    adopt = importlib.import_module("adopt_generation")
    logged, sent = [], []

    async def log(document):
        logged.append(document)

    async def no_wait(seconds):
        return None

    async def search(word):
        return [{"imr": [{"or": [{"key": "amenity", "operator": "=", "value": word}]}]}]

    monkeypatch.setattr(main, "log_to_mongodb", log)
    monkeypatch.setattr(main.asyncio, "sleep", no_wait)
    monkeypatch.setattr(adopt, "search_osm_tag", search)
    from fastapi.testclient import TestClient

    def call(answer=GOOD_ANSWER, model="llmhub", error=None, headers=None):
        async def query(sentence, environment):
            sent.append(sentence)
            if error is not None:
                raise error
            return llmhub.LLMHubResponse(content=answer)

        monkeypatch.setattr(llmhub, "query", query)
        # These tests read the text of the records: the user agreed to it (log consent).
        response = TestClient(main.app).post("/transform-sentence-to-imr", json={
            "sentence": "Cafes in Bonn", "model": model, "username": "test", "environment": "test"},
            headers={"X-Spot-Log-Consent": "yes"} if headers is None else headers)
        return response, sent, logged

    yield call, main, adopt, monkeypatch
    for name in ("main", "llmhub_inference", "imr_check", "adopt_generation"):
        sys.modules.pop(name, None)


# the T5, Llama and SageMaker paths are gone; an unknown model is answered at once.

@pytest.mark.parametrize("model", ["t5", "llama", "sagemaker", "invented"])
def test_an_unknown_model_is_a_400_without_retries(service, model):
    call, *_ = service
    response, sent, logged = call(model=model)
    assert response.status_code == 400
    assert response.json()["errorType"] == "unknownModel"
    assert sent == []


def test_the_hub_model_still_answers(service):
    call, *_ = service
    response, sent, logged = call()
    assert response.status_code == 200 and response.json()["imr"]["nodes"][0]["name"] == "cafe"


# every error was a 400, and the frontend records only 5xx, so outages were invisible.

class HubDown(Exception):
    pass


def test_a_hub_outage_is_a_503(service):
    call, *_ = service
    response, sent, logged = call(error=HubDown("connection refused"))
    assert response.status_code == 503
    assert response.json()["errorType"] == "modelUnavailable"
    assert response.json()["message"].startswith("modelUnavailable: failed after 2 attempts")
    assert len(sent) == 2 and logged[-1]["errorType"] == "modelUnavailable"


def test_an_unreadable_answer_is_a_502(service):
    call, *_ = service
    response, sent, logged = call(answer="I cannot help with that.")
    assert response.status_code == 502
    assert response.json()["errorType"] == "modelOutputInvalid"


def test_a_tag_search_outage_is_a_503(service):
    call, main, adopt, monkeypatch = service
    import httpx

    async def search(word):
        raise httpx.ConnectError("tag search down")

    monkeypatch.setattr(adopt, "search_osm_tag", search)
    response, sent, logged = call()
    assert response.status_code == 503 and response.json()["errorType"] == "tagSearchUnavailable"


def test_a_bug_of_the_service_is_a_500(service):
    call, main, adopt, monkeypatch = service

    async def broken(parsed):
        raise RuntimeError("invented bug")

    monkeypatch.setattr(main.MODEL_INFERENCES["llmhub"], "adopt", broken)
    response, sent, logged = call()
    assert response.status_code == 500 and response.json()["errorType"] == "conversionFailed"


def test_http_exceptions_keep_their_status(service):
    call, main, *_ = service
    from fastapi import HTTPException
    from fastapi.testclient import TestClient

    @main.app.get("/invented-forbidden")
    async def forbidden():
        raise HTTPException(status_code=403, detail="invented")

    response = TestClient(main.app).get("/invented-forbidden")
    assert response.status_code == 403 and response.json() == {"message": "invented", "status": "error"}


# failure records lacked the model output, the prompt, the real model and a date.

def test_a_failure_record_can_be_read_again(service):
    call, *_ = service
    import hashlib
    from datetime import datetime, timezone
    response, sent, logged = call(answer="I cannot help with that.")
    record = logged[-1]
    assert record["status"] == "error" and record["errorType"] == "modelOutputInvalid"
    assert record["rawOutput"] == "I cannot help with that."
    assert record["modelId"] == "invented-model" and record["modelVersion"] == "llmhub"
    assert record["promptSha256"] == hashlib.sha256(b"invented prompt").hexdigest()
    assert isinstance(record["createdAt"], datetime) and record["createdAt"].tzinfo == timezone.utc
    assert record["attempts"] == 1  # the conversion failed after the model answered: not retried
    assert isinstance(record["timestamp"], str)  # the analytics export reads the text


def test_a_success_record_says_which_model_and_prompt(service):
    call, *_ = service
    response, sent, logged = call()
    record = logged[-1]
    assert record["status"] == "success" and record["modelId"] == "invented-model"
    assert len(record["promptSha256"]) == 64 and record["createdAt"].tzinfo is not None
    assert "createdAt" not in response.json()  # the answer itself is unchanged


# the prompt is part of the image; /health says which one answers.

def test_health_names_the_prompt(service):
    call, main, adopt, monkeypatch = service
    import hashlib
    from fastapi.testclient import TestClient

    async def checks(client):
        return {"status": "ok"}, True

    monkeypatch.setattr(main, "run_health_checks", checks)
    body = TestClient(main.app).get("/health").json()
    assert body["prompt"]["sha256"] == hashlib.sha256(b"invented prompt").hexdigest()
    assert body["prompt"]["file"].endswith("prompt.txt")


# every request leaves a record, and the record carries the caller's request id.

def test_an_unknown_model_is_logged_too(service):
    call, *_ = service
    response, sent, logged = call(model="t5")
    assert response.status_code == 400
    assert len(logged) == 1
    record = logged[0]
    assert record["status"] == "error" and record["errorType"] == "unknownModel"
    assert record["inputSentence"] == "Cafes in Bonn" and record["modelVersion"] == "t5"
    assert record["username"] == "test" and record["createdAt"] is not None


def test_records_carry_the_callers_request_id(service):
    call, main, *_ = service
    from fastapi.testclient import TestClient

    logged = call()[2]  # installs the model stand-in
    logged.clear()
    client = TestClient(main.app)
    body = {"sentence": "Cafes in Bonn", "model": "llmhub", "username": "test", "environment": "test"}
    client.post("/transform-sentence-to-imr", json=body, headers={"X-Request-ID": "req-12345678"})
    client.post("/transform-sentence-to-imr", json={**body, "model": "t5"},
                headers={"X-Request-ID": "req-87654321"})
    client.post("/transform-sentence-to-imr", json=body, headers={"X-Request-ID": "bad id!"})
    assert [record["requestId"] for record in logged] == ["req-12345678", "req-87654321", None]


def test_an_empty_name_is_a_502(service):
    # `name:` left empty was an AttributeError, a 500 that blamed the service
    call, *_ = service
    response, sent, logged = call(answer=GOOD_ANSWER.replace("name: cafe", "name:"))
    assert response.status_code == 502 and response.json()["errorType"] == "modelOutputInvalid"
    assert "empty name" in response.json()["message"]
