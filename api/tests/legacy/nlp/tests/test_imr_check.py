"""The final IMR is checked against the IMR schema imr.v2 before it is sent on."""

import importlib
import os
import sys
from pathlib import Path

import pytest

API = Path(__file__).resolve().parents[4]
APP = API / "spot_api" / "nlp"
COPY = API / "data" / "nlp" / "schemas" / "imr.v2.json"

CAFE = {"id": 0, "type": "nwr", "name": "cafe", "display_name": "cafes",
        "filters": [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"}]}]}
PHARMACY = {"id": 1, "type": "nwr", "name": "pharmacy", "display_name": "pharmacies",
            "filters": [{"or": [{"key": "amenity", "operator": "=", "value": "pharmacy"}]}]}
GOOD = {"area": {"type": "area", "value": "invented town"}, "nodes": [CAFE, PHARMACY],
        "edges": [{"source": 0, "target": 1, "type": "distance", "value": "200 m"}]}
NO_EDGE_VALUE = {**GOOD, "edges": [{"source": 0, "target": 1, "type": "distance"}]}


@pytest.fixture
def check(monkeypatch):
    monkeypatch.syspath_prepend(str(APP))
    sys.modules.pop("imr_check", None)
    yield importlib.import_module("imr_check")
    sys.modules.pop("imr_check", None)


def test_the_copy_is_the_query_apis_schema():
    """Drift check: the copy must equal the query API's file, which owns the schema."""
    source = os.getenv("IMR_SCHEMA_SOURCE")
    source = Path(source) if source else API / "data" / "query" / "schemas" / "imr.v2.json"
    if not source.exists():
        pytest.skip(f"the query API's schema is not checked out at {source} (set IMR_SCHEMA_SOURCE)")
    assert COPY.read_bytes() == source.read_bytes(), f"{COPY} differs from {source}: copy the query API's file"


def test_good_answers_pass(check):
    assert check.imr_problem(GOOD) is None
    assert check.imr_problem({"area": {"type": "bbox"}, "nodes": [CAFE]}) is None


def test_an_answer_with_nothing_to_search_passes(check):
    # the benchmark reads it as a refusal; the query API says why it cannot run it
    assert check.imr_problem({"area": {"type": "bbox"}, "nodes": []}) is None


@pytest.mark.parametrize("imr,where", [
    (NO_EDGE_VALUE, "edges/0"),
    ({**GOOD, "area": "invented town"}, "area"),
    ({**GOOD, "edges": None}, "edges"),
    ({**GOOD, "nodes": [{**CAFE, "filters": [{"or": []}]}]}, "nodes/0"),
], ids=["edge without value", "area as text", "edges null", "empty or-group"])
def test_broken_answers_say_where(check, imr, where):
    problem = check.imr_problem(imr)
    assert problem is not None and problem.startswith(where), problem


# The endpoint: a 422 at once, logged, no retry.

class FakeModel:
    def __init__(self, imr):
        self.imr = imr
        self.calls = 0

    async def generate(self, sentence, environment):
        self.calls += 1

        class Answer:
            status_code = 200
        return Answer()

    def get_raw_output(self, response):
        return "invented model output"

    async def adopt(self, raw_output):
        return {"imr": self.imr, "display": []}


@pytest.fixture
def endpoint(monkeypatch, tmp_path):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("invented prompt")
    for name, value in {"PROMPT_FILE": str(prompt), "LLMHUB_MODEL": "invented-model",
                        "LLMHUB_ENDPOINT": "http://127.0.0.1:9/v1", "LLMHUB_KEY": "invented-key",
                        "MONGO_URI": "mongodb://127.0.0.1:9/?serverSelectionTimeoutMS=100",
                        "MONGO_DB_NAME": "invented", "MONGO_COLLECTION_NAME": "invented",
                        "MAX_RETRIES": "3"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(tmp_path)  # llmhub_inference writes its log file into the working directory
    monkeypatch.syspath_prepend(str(APP))
    for name in ("main", "llmhub_inference", "imr_check"):
        sys.modules.pop(name, None)
    main = importlib.import_module("main")
    logged = []

    async def log(document):
        logged.append(document)

    async def no_wait(seconds):
        return None

    monkeypatch.setattr(main, "log_to_mongodb", log)
    monkeypatch.setattr(main.asyncio, "sleep", no_wait)
    from fastapi.testclient import TestClient

    def call(imr):
        model = FakeModel(imr)
        monkeypatch.setitem(main.MODEL_INFERENCES, "llmhub", model)
        answer = TestClient(main.app).post("/transform-sentence-to-imr", json={
            "sentence": "Cafes near a pharmacy", "model": "llmhub", "username": "test",
            "environment": "test"},
            headers={"X-Spot-Log-Consent": "yes"})  # the record keeps text only with the agreement
        return answer, model, logged

    yield call
    for name in ("main", "llmhub_inference", "imr_check"):
        sys.modules.pop(name, None)


def test_a_valid_imr_is_sent_on(endpoint):
    answer, model, logged = endpoint(GOOD)
    assert answer.status_code == 200
    assert answer.json()["imr"] == GOOD
    assert model.calls == 1 and logged[-1]["status"] == "success"


def test_an_invalid_imr_is_a_422_without_retries(endpoint):
    answer, model, logged = endpoint(NO_EDGE_VALUE)
    assert answer.status_code == 422
    body = answer.json()
    assert body["errorType"] == "imrInvalid"
    assert "urn:spot:imr:v2" in body["message"] and "edges/0" in body["message"]
    assert body["imr"] == NO_EDGE_VALUE and body["rawOutput"] == "invented model output"
    assert model.calls == 1
    assert logged[-1]["status"] == "error" and logged[-1]["error"] == body["message"]
    assert logged[-1]["rawOutput"] == "invented model output"


def test_an_invalid_imr_keeps_the_warnings(endpoint, monkeypatch):
    dropped = [{"type": "objectDropped", "name": "zorblax", "relationsDropped": 0,
                "message": "No OSM tags were found for 'zorblax'."}]

    async def adopt(self, raw_output):
        return {"imr": self.imr, "display": [], "warnings": dropped}

    monkeypatch.setattr(FakeModel, "adopt", adopt)
    answer, model, logged = endpoint(NO_EDGE_VALUE)
    assert answer.status_code == 422
    assert answer.json()["warnings"] == dropped
    assert logged[-1]["warnings"] == dropped
