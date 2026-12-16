"""The NLP as a module of the API (the old service's own suite runs against it: tests/legacy/run.py nlp)."""
import asyncio
import hashlib
import importlib
import sys

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from spot_api.app import create_app
from spot_api.nlp import NlpModule, assets
from spot_api.query import QueryModule

# The prompt the service answers with. A change of the prompt is a deliberate one and changes this line with it.
PROMPT_SHA256 = "0a4b9d3eea482e944783278aaa5aae880a998be4a660c2cfbe7693f4a482289e"
BODY = {"sentence": "Cafes in Bonn", "model": "llmhub", "username": "t", "environment": "test"}
GOOD = "area:\n  type: bbox\nentities:\n  - id: 0\n    type: nwr\n    name: cafe\n"
ENV = {"LLMHUB_MODEL": "m", "LLMHUB_ENDPOINT": "http://127.0.0.1:9/v1", "LLMHUB_KEY": "k",
       "SPOT_MONGO_URI": "mongodb://127.0.0.1:9/?serverSelectionTimeoutMS=100", "SPOT_MONGO_DB": "invented",
       "SPOT_MONGO_COLLECTION": "invented", "LOG_FILE": ""}


@pytest.fixture
def nlp(monkeypatch, tmp_path):
    """The module with the model, the tag search and MongoDB replaced; `records` is what was stored."""
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("SERVICE_AUTH", "off")
    monkeypatch.setenv("PROMPT_FILE", str(tmp_path / "prompt.txt"))
    (tmp_path / "prompt.txt").write_text("invented prompt")
    for name in [n for n in sys.modules if n.startswith("spot_api.nlp.")]:
        del sys.modules[name]
    main = importlib.import_module("spot_api.nlp.main")
    llmhub = importlib.import_module("spot_api.nlp.llmhub_inference")
    adopt = importlib.import_module("spot_api.nlp.adopt_generation")
    records = []

    async def log(document):
        records.append(document)

    async def query(sentence, environment):
        return llmhub.LLMHubResponse(content=GOOD)

    async def search(word):
        return [{"imr": [{"or": [{"key": "amenity", "operator": "=", "value": word}]}]}]

    monkeypatch.setattr(main, "log_to_mongodb", log)
    monkeypatch.setattr(llmhub, "query", query)
    monkeypatch.setattr(adopt, "search_osm_tag", search)
    return TestClient(create_app([NlpModule()]), raise_server_exceptions=False), main, adopt, records


def test_importing_the_module_makes_no_client_reads_no_prompt_and_raises_nothing(monkeypatch, tmp_path):
    for name in [n for n in sys.modules if n.startswith("spot_api.nlp")]:
        del sys.modules[name]
    for name in ("MAX_RETRIES", "REQUEST_BUDGET_SECONDS", "LOG_DISK_LIMIT", "MAX_SENTENCE_CHARS", "LOG_WAIT_SECONDS"):
        monkeypatch.setenv(name, "junk")  # junk settings: nothing raises at import
    monkeypatch.chdir(tmp_path)
    main = importlib.import_module("spot_api.nlp.main")
    llmhub = importlib.import_module("spot_api.nlp.llmhub_inference")
    assert llmhub._lazy == {} and main._state == {"bound": None, "own": None, "collection": None, "pruner": None}
    assert not list(tmp_path.iterdir())          # no debug log file
    assert len(main.startup_problems()) >= 5     # and the start would be refused, with every one named


def test_the_start_names_every_setting_that_cannot_be_read(monkeypatch, nlp):
    client, main, adopt, records = nlp
    problems = main.startup_problems()
    assert problems == []
    importlib.reload(main)
    for name, value in {"MAX_RETRIES": "0", "REQUEST_BUDGET_SECONDS": "soon", "LOG_DISK_LIMIT": "lots"}.items():
        monkeypatch.setenv(name, value)
    importlib.reload(main)
    problems = main.startup_problems()
    assert any("MAX_RETRIES" in p for p in problems) and any("REQUEST_BUDGET_SECONDS" in p for p in problems)
    assert any("LOG_DISK_LIMIT" in p for p in problems)
    for name in ("SPOT_MONGO_URI", "SPOT_MONGO_DB", "SPOT_MONGO_COLLECTION", "LLMHUB_KEY"):
        monkeypatch.delenv(name)
    from spot_api.common import config
    config.reset_settings()
    assert len(main.startup_problems()) >= 7


def test_a_missing_prompt_stops_the_start_as_it_did(monkeypatch, nlp, tmp_path):
    client, main, adopt, records = nlp
    assert main.startup_problems() == []
    monkeypatch.setenv("PROMPT_FILE", str(tmp_path / "gone.txt"))
    assert any("gone.txt" in p for p in main.startup_problems())


def test_a_transformation_is_the_old_answer_and_is_recorded(nlp):
    client, main, adopt, records = nlp
    answer = client.post("/transform-sentence-to-imr", json=BODY, headers={"X-Spot-Log-Consent": "yes"})
    assert answer.status_code == 200
    body = answer.json()
    assert body["status"] == "success" and body["inputSentence"] == "Cafes in Bonn" and body["modelVersion"] == "llmhub"
    assert body["imr"]["nodes"][0]["name"] == "cafe"
    assert records[-1]["promptSha256"] == hashlib.sha256(b"invented prompt").hexdigest()
    assert records[-1]["modelId"] == "m" and records[-1]["username"] == "t"


def test_the_service_token_scope_of_a_monitor_is_kept(monkeypatch, nlp, secret):
    client, main, adopt, records = nlp
    monkeypatch.setenv("SERVICE_AUTH", "on")
    from spot_api.common import service_auth
    token = service_auth.mint(secret, sub="someone", scope="monitor")
    answer = client.post("/transform-sentence-to-imr", json=BODY, headers={"Authorization": f"Bearer {token}"})
    assert answer.status_code == 200 and records[-1]["username"] == "monitor"   # whatever the body says
    assert client.post("/transform-sentence-to-imr", json=BODY).status_code == 401


def test_health_adds_the_checks_up_and_keeps_the_old_bodys_prompt_stores_and_model(monkeypatch, nlp):
    client, main, adopt, records = nlp
    from spot_api.nlp import health

    async def up():
        return "fine"

    monkeypatch.setattr(health, "check_tag_search", up)
    monkeypatch.setattr(health, "check_llm_hub", up)
    monkeypatch.setattr(main, "get_pruner", lambda: type("P", (), {"status": lambda self: {"store": "x", "sizeBytes": 1}})())
    body = client.get("/health").json()
    assert set(body["checks"]) == {"tagSearch", "llmHub", "mongodb"}
    assert body["checks"]["mongodb"]["critical"] is False and body["checks"]["tagSearch"]["critical"] is True
    assert body["stores"] == [{"store": "x", "sizeBytes": 1}] and body["model"] == "m"
    assert body["prompt"]["sha256"] == hashlib.sha256(b"invented prompt").hexdigest()


def test_the_prompt_that_ships_is_the_one_the_hash_names(monkeypatch):
    monkeypatch.delenv("PROMPT_FILE", raising=False)
    monkeypatch.delenv("SPOT_NLP_ASSETS", raising=False)
    text = assets.prompt_file().read_bytes()
    assert hashlib.sha256(text).hexdigest() == PROMPT_SHA256
    assert b'"opening hours" with operator "="' in text and b"open right now" not in text
    for name in [n for n in sys.modules if n.startswith("spot_api.nlp.")]:
        del sys.modules[name]
    llmhub = importlib.import_module("spot_api.nlp.llmhub_inference")
    assert llmhub.PROMPT_SHA256 == PROMPT_SHA256 and llmhub.SYSTEM_PROMPT.encode() == text
    assert llmhub.LLMHubInference().prompt_sha256 == PROMPT_SHA256


# --- the tag search is a call, not a request --------------------------------------------------------------------------

def test_a_lookup_calls_the_tag_search_in_process_and_hands_on_what_the_route_would_have_sent(monkeypatch):
    from spot_api import tagsearch
    from spot_api.nlp import adopt_generation as adopt

    calls = []

    def search(word, limit=1):
        calls.append((word, limit))
        return [{"name": word, "score": 0.5, "imr": (1, 2)}]

    monkeypatch.setattr(tagsearch, "search", search)
    monkeypatch.setattr(tagsearch, "color", lambda word: {"color_values": ("red",)})
    assert asyncio.run(adopt.search_osm_tag("cafe")) == [{"name": "cafe", "score": 0.5, "imr": [1, 2]}]
    assert calls == [("cafe", 1)]
    assert asyncio.run(adopt.fetch_color_bundles("red")) == {"color_values": ["red"]}


def test_a_tag_search_that_fails_or_is_too_slow_is_a_tag_search_error(monkeypatch):
    import time
    from spot_api import tagsearch
    from spot_api.nlp import adopt_generation as adopt

    def broken(word, limit=1):
        raise RuntimeError("index gone")

    monkeypatch.setattr(tagsearch, "search", broken)
    with pytest.raises(adopt.TagSearchError):
        asyncio.run(adopt.search_osm_tag("cafe"))
    monkeypatch.setattr(tagsearch, "search", lambda word, limit=1: time.sleep(0.5) or [])
    monkeypatch.setattr(adopt, "TAG_SEARCH_TIMEOUT_SECONDS", 0.05)
    with pytest.raises(adopt.TagSearchError, match="did not answer"):
        asyncio.run(adopt.search_osm_tag("cafe"))
    with pytest.raises(adopt.TagSearchError, match="too long"):
        asyncio.run(adopt.search_osm_tag("x" * 201))


def test_a_failed_tag_search_is_a_503_tag_search_unavailable(monkeypatch, nlp):
    client, main, adopt, records = nlp

    async def down(word):
        raise adopt.TagSearchError("the tag search failed")

    monkeypatch.setattr(adopt, "search_osm_tag", down)
    answer = client.post("/transform-sentence-to-imr", json=BODY)
    assert answer.status_code == 503 and answer.json()["errorType"] == "tagSearchUnavailable"


# --- the one error handler, path by path -----------------------------------------------------------------------------

def test_the_two_modules_error_handlers_both_stay(monkeypatch, nlp):
    client, main, adopt, records = nlp
    app = create_app([NlpModule(), QueryModule()])
    client = TestClient(app, raise_server_exceptions=False)

    async def refuse(body, request=None):
        raise HTTPException(status_code=403, detail="invented")

    monkeypatch.setattr(main, "transform_sentence_to_imr", refuse)
    own = client.post("/transform-sentence-to-imr", json=BODY)
    assert own.status_code == 403 and own.json() == {"message": "invented", "status": "error"}

    query = client.get("/run-spot-query")             # the query's own path: its JSON error, as before
    assert query.status_code == 405 and query.json()["status"] == "error" and "detail" not in query.json()

    other = client.get("/nowhere")                    # any other path: the framework's own
    assert other.status_code == 404 and other.json() == {"detail": "Not Found"}

    @app.get("/boom")
    def boom():
        raise HTTPException(status_code=418, detail="teapot")
    assert client.get("/boom").json() == {"detail": "teapot"}   # not the NLP's body: it is not the NLP's path
