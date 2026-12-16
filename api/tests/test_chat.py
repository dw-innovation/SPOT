"""The chat as a module of the API (the old service's own suite runs against it: tests/legacy/run.py chat)."""
import hashlib
import importlib
import json
import sys
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from spot_api.app import create_app
from spot_api.chat import ChatModule
from spot_api.nlp import NlpModule
from spot_api.query import QueryModule

SECRET = "a-shared-secret-of-16+chars"
SETTINGS = ("SPOT_API_KEY", "SPOT_HISTORY_SECRET", "SPOT_GUARD_MODE", "SPOT_GUARD_MODEL", "SPOT_RATE_LIMIT", "SPOT_DEBUG",
            "SPOT_CHAT_ENABLED", "SPOT_TAG_SEARCH_URL", "LLM_TURN_TIMEOUT", "LLM_MAX_TOOL_ROUNDS", "SPOT_GUARD_TIMEOUT",
            "SPOT_IMAGE_UPLOAD", "SPOT_IMAGE_MODEL", "SPOT_IMAGE_WIDE_KM", "SPOT_IMAGE_LIMIT_USER_DAY", "SPOT_IMAGE_COUNTS")


@pytest.fixture
def chat(monkeypatch):
    """The chat's module configured with a clean environment (no key, no service token, no tag search)."""
    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SERVICE_AUTH", "off")
    monkeypatch.setenv("SPOT_TAG_SEARCH_URL", "")
    monkeypatch.setenv("LLM_API_KEY", "k")
    from spot_api.chat import main
    main.configure()
    yield main
    main._configured = False


def test_importing_the_package_loads_nothing():
    import subprocess
    code = ("import sys; sys.path.insert(0, %r); import spot_api.main, spot_api.chat; "
            "print([m for m in ('openai', 'yaml', 'dotenv', 'spot_api.chat.main', 'spot_api.chat.descriptors') if m in sys.modules])"
            % str(__import__('pathlib').Path(__file__).resolve().parents[1]))
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd="/")
    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == "[]"


def test_the_old_paths_are_kept():
    from spot_api.main import app
    paths = {route.path for route in app.routes}
    assert {"/chat", "/validate", "/transform-sentence-to-imr", "/validate-spot-query", "/health", "/live"} <= paths
    assert {r.path: r.methods for r in app.routes if hasattr(r, "methods")}["/chat"] == {"POST"}


def test_a_bad_setting_is_named_at_start_and_not_at_import(monkeypatch, chat):
    monkeypatch.setenv("SPOT_GUARD_MODE", "sometimes")
    assert any("SPOT_GUARD_MODE" in problem for problem in chat.startup_problems())
    monkeypatch.setenv("SPOT_GUARD_MODE", "log")
    monkeypatch.setenv("SPOT_RATE_LIMIT", "many")
    assert any("SPOT_RATE_LIMIT" in problem for problem in chat.startup_problems())
    monkeypatch.setenv("SPOT_RATE_LIMIT", "30")
    assert chat.startup_problems() == []
    with pytest.raises(RuntimeError, match="the API does not start.*SPOT_GUARD_MODE"):
        monkeypatch.setenv("SPOT_GUARD_MODE", "sometimes")
        with TestClient(create_app([ChatModule()])):
            pass


def test_the_chat_is_behind_its_own_key_not_the_shared_token(monkeypatch, chat):
    """With the service token on and a chat key set, /chat answers to the key (or a token), with the chat's 401 body; the
    other modules' routes still ask for the token with theirs."""
    monkeypatch.setenv("SERVICE_AUTH", "on")
    monkeypatch.setenv("SERVICE_TOKEN_SECRET", SECRET)
    monkeypatch.setenv("SPOT_API_KEY", "the-key")
    chat.configure()
    client = TestClient(create_app([ChatModule(), QueryModule()]), raise_server_exceptions=False)
    refused = client.post("/validate", json={"query": {}})
    assert refused.status_code == 401 and set(refused.json()) == {"status", "message", "detail"}   # the chat's body
    assert client.post("/validate", json={"query": {}}, headers={"X-API-Key": "the-key"}).status_code == 200
    from spot_api.common import service_auth
    token = service_auth.mint(SECRET, sub="frontend")
    assert client.post("/validate", json={"query": {}}, headers={"Authorization": f"Bearer {token}"}).status_code == 200
    other = client.post("/validate-spot-query", json={})
    assert other.status_code == 401 and other.json()["errorType"] == "unauthenticated"   # the middleware's body


def test_each_modules_errors_stay_on_its_own_paths(monkeypatch, chat):
    """One application with the query, the NLP and the chat: the chat's 422 and 404 bodies are for its two paths, the
    others keep theirs (the framework's, or the module's own)."""
    monkeypatch.setenv("SERVICE_AUTH", "off")
    from spot_api.query import main as query_main
    monkeypatch.setattr(query_main, "setup", lambda: None)
    client = TestClient(create_app([QueryModule(), NlpModule(), ChatModule()]), raise_server_exceptions=False)
    bad = client.post("/chat", json={"message": 3})
    assert bad.status_code == 422 and set(bad.json()) == {"status", "message", "detail"}
    framework = client.post("/transform-sentence-to-imr", json={"sentence": 3})
    assert framework.status_code == 422 and set(framework.json()) == {"detail"}      # FastAPI's own, not the chat's
    nowhere = client.get("/nowhere")
    assert nowhere.status_code == 404 and nowhere.json() == {"detail": "Not Found"}
    assert client.post("/live").status_code == 405 and client.post("/live").json() == {"detail": "Method Not Allowed"}
    query = client.post("/validate-spot-query", content=b"{", headers={"content-type": "application/json"})
    assert query.json()["errorType"] == "badRequest"                                    # the query's own


def test_the_body_limit_is_for_the_chats_paths_only(chat):
    client = TestClient(create_app([ChatModule(), QueryModule()]), raise_server_exceptions=False)
    big = client.post("/chat", content=b"x" * (chat.MAX_BODY_BYTES + 1), headers={"content-type": "application/json"})
    assert big.status_code == 413
    other = client.post("/validate-spot-query", content=b"x" * (chat.MAX_BODY_BYTES + 1),
                        headers={"content-type": "application/json"})
    assert other.status_code != 413


def test_health_has_the_chats_keys_beside_the_others(monkeypatch, chat):
    monkeypatch.setenv("SERVICE_AUTH", "off")
    body = TestClient(create_app([ChatModule(), NlpModule()])).get("/health").json()
    assert body["chat"] == "on" and body["chatModel"] == chat.settings.model and "chatDebug" not in body
    assert body["model"] == chat.settings.model and "nlpModel" in body   # the website reads `model` as the chat's
    for modules in ([NlpModule(), ChatModule()], [ChatModule(), NlpModule()]):
        assert TestClient(create_app(modules)).get("/health").json()["model"] == chat.settings.model
    monkeypatch.setenv("SPOT_DEBUG", "1")
    chat.configure()
    debug = TestClient(create_app([ChatModule()])).get("/health").json()
    assert debug["chatDebug"]["tag_search_url"] is None and debug["chatDebug"]["descriptors_loaded"] > 0
    monkeypatch.setenv("SPOT_CHAT_ENABLED", "off")
    chat.configure()
    assert TestClient(create_app([ChatModule()])).get("/health").json()["chat"] == "off"


def test_configuring_again_ends_the_previous_guard_pool(monkeypatch, chat):
    monkeypatch.setenv("SPOT_GUARD_MODEL", "a-guard")
    chat.configure()
    first = chat.guard_pool
    chat.configure()
    assert chat.guard_pool is not first and first._shutdown
    monkeypatch.delenv("SPOT_GUARD_MODEL")
    second = chat.guard_pool
    chat.configure()
    assert chat.guard_pool is None and second._shutdown


def test_the_log_lines_keep_their_logger_and_format(monkeypatch, chat, tmp_path):
    import logging
    monkeypatch.setenv("SPOT_LOG_FILE", str(tmp_path / "log.txt"))
    from spot_api.common import config
    config.reset_settings()
    chat_log = logging.getLogger("spot.api")
    try:
        with TestClient(create_app([ChatModule()])) as client:
            chat_log.info("chat outcome=ok locked=False")
        text = (tmp_path / "log.txt").read_text()
        assert "INFO spot.api: chat outcome=ok locked=False" in text
    finally:
        for handler in list(chat_log.handlers):
            chat_log.removeHandler(handler)
            handler.close()
        logging.getLogger("spot_api").handlers.clear()


def test_the_rate_limit_is_counted_in_this_process(chat):
    """30 a minute and user by default, in memory: a second process would count for itself (the class says so)."""
    limiter = chat.RateLimiter()
    assert [limiter.wait_time("a", 2), limiter.wait_time("a", 2)] == [0, 0]
    assert limiter.wait_time("a", 2) > 0 and limiter.wait_time("b", 2) == 0
    assert "this process only" in chat.RateLimiter.__doc__ and "one process" in chat.RateLimiter.__doc__


# --- the tag search is a Python call ----------------------------------------------------------------------------------

def _tag_search(call, **kwargs):
    from spot_api.chat.tag_search import TagSearch
    return TagSearch(call=call, **kwargs)


HIT = [{"name": "pub", "descriptors": ["pub", "bar"], "cluster_id": "7", "score": 0.9},
       {"name": "pub", "descriptors": ["pub"], "cluster_id": "7", "score": 0.8}]


def test_the_tag_search_reads_what_the_route_answers_and_caches_it():
    calls = []

    def call(word, limit):
        calls.append((word, limit))
        return HIT

    search = _tag_search(call)
    first = search.search("  Boozer  ")
    assert [(m.name, m.bundle_id, m.score) for m in first] == [("pub", "7", 0.9)] and first[0].descriptors == ("pub", "bar")
    assert search.search("boozer") is first and calls == [("boozer", 5)]


def test_a_failed_search_is_none_and_waits_before_the_next_try(monkeypatch):
    calls = []

    def call(word, limit):
        calls.append(word)
        raise ConnectionError("no index")

    search = _tag_search(call)
    assert search.search("a") is None and search.search("b") is None and calls == ["a"]
    search._down_until = 0
    assert search.search("b") is None and calls == ["a", "b"]


def test_a_slow_search_is_none_after_its_limit_and_the_first_call_may_take_longer():
    def slow(word, limit):
        time.sleep(0.4)
        return HIT

    search = _tag_search(slow, timeout=0.05, cold_timeout=2.0)
    assert search.search("a") is not None            # the first call (the model loads) has the longer limit
    assert search.search("b") is None                # a warm one has the short limit
    assert search._down_until > time.time()


def test_the_empty_address_switches_the_tag_search_off_and_nothing_else_does(monkeypatch):
    from spot_api.chat import tag_search
    monkeypatch.setenv("SPOT_TAG_SEARCH_URL", "")
    tag_search.get_tag_search.cache_clear()
    assert tag_search.get_tag_search() is None
    monkeypatch.setenv("SPOT_TAG_SEARCH_URL", "https://tags.example.org/api/search")   # ignored: it is in the process now
    tag_search.get_tag_search.cache_clear()
    assert tag_search.get_tag_search().url == "in-process"
    monkeypatch.delenv("SPOT_TAG_SEARCH_URL")
    tag_search.get_tag_search.cache_clear()
    assert tag_search.get_tag_search() is not None
    tag_search.get_tag_search.cache_clear()


def test_the_default_call_is_the_tag_search_modules(monkeypatch):
    seen = []
    from spot_api import tagsearch
    monkeypatch.setattr(tagsearch, "search", lambda word, limit=1: seen.append((word, limit)) or HIT)
    from spot_api.chat.tag_search import TagSearch
    assert TagSearch().search("pub")[0].name == "pub" and seen == [("pub", 5)]


# --- the query is a Python call ---------------------------------------------------------------------------------------

def test_the_query_can_be_called_without_http(monkeypatch):
    from spot_api import query
    from spot_api.query import main
    monkeypatch.setattr(main, "setup", lambda: None)
    body = {"area": {"type": "bbox", "bbox": [7.0, 50.0, 7.02, 50.01]},
            "nodes": [{"id": 0, "type": "nwr", "name": "cafe",
                       "filters": [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"}]}]}], "edges": []}
    ok = query.run("/validate-spot-query", body)
    assert ok.ok and ok.status == 200 and ok.body == b'{"status":"success"}\n' and ok.json() == {"status": "success"}
    bad = query.run("/validate-spot-query", {"area": 3})
    assert bad.status == 400 and bad.json()["errorType"] == "spot_queryInvalid" and not bad.ok
    with pytest.raises(ValueError, match="no such route"):
        query.run("/nowhere", {})


def test_the_chat_hands_the_query_interface_to_the_other_modules(chat):
    app = create_app([QueryModule(), ChatModule()])
    from spot_api import query
    assert app.state.ctx.services["query"] is query


# --- the prompt does not move ----------------------------------------------------------------------------------------

# sha256 of the files the chat's prompt is built from, as they were in the old service (the copy moved in byte for byte at
# step 97 and this test was a comparison with the old folder until that folder went). A change to one of them is a change to
# the prompt or the tools: it must be made on purpose, and these lines with it.
PROMPT_FILES = {
    "prompts.py": "6e4c6c24805a5085fb1406c88cf87b0347ecaf7a53d4ad75782c5ae60baed1f4",
    "tools.py": "c35de5b48339178893e826e13fd4fc4f253725c68bedb1b8f2488f80547b2c83",
    "examples.py": "84d7461c88649643a489e02c2993ddee0de5e9801e1d2d86e8bc9cf0e171c987",
    "example_bank.yaml": "482a95c87a1f8ee86f6646030f045dd2686edf171b75040ac8142bf4fd8521cf",
    "policy.py": "de6c33c090830e48340a8d1599041ae22e1354bc8b3504da87dc6efe1a77a339",
    "schema.py": "78752fecb9ddb7b8249e62f919bcd52b05f7457a761710eec1aa18b4e4d80c64",
}


def test_the_system_prompt_is_the_old_one_byte_for_byte():
    """The chat's prompt is built in code (prompts.py, tools.py, examples.py); the files are byte-identical to the old
    service's, and the examples' bank file with them."""
    import hashlib
    from pathlib import Path
    import spot_api.chat as package
    folder = Path(package.__file__).parent
    for name, digest in PROMPT_FILES.items():
        assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == digest, name


# --- the photo path (SPOT_IMAGE_UPLOAD): off by default, its settings read at start ------------------------------------------

def test_the_photo_path_is_off_by_default_and_refuses_a_photo(chat):
    assert chat.IMAGE_UPLOAD is False and chat.image_limits is None
    assert "image_upload" not in chat.health()
    app = create_app([ChatModule()])
    with TestClient(app) as client:
        refused = client.post("/chat", json={"message": "from Cologne", "image": "aGVsbG8="})
        assert refused.status_code == 400
        assert refused.json()["message"] == "Photo search is switched off on this server."
        # the body cap is the text turn's, photo or not
        big = client.post("/chat", json={"message": "x", "image": "A" * 300_000})
        assert big.status_code == 413 and big.json()["message"] == "The request is larger than 256000 bytes."


def test_the_photo_path_settings_are_read_at_start(monkeypatch, chat):
    from spot_api.chat import images
    monkeypatch.setenv("SPOT_IMAGE_UPLOAD", "on")
    monkeypatch.setenv("SPOT_IMAGE_MODEL", "some-model")
    monkeypatch.setenv("SPOT_IMAGE_WIDE_KM", "4")
    monkeypatch.setenv("SPOT_IMAGE_LIMIT_USER_DAY", "2")
    chat.configure()
    try:
        assert chat.IMAGE_UPLOAD is True and chat.health()["image_upload"] == "on"
        assert images.IMAGE_MODEL == "some-model" and images.WIDE_KM == 4.0 and images.COUNTS_SOURCE == "query"
        assert chat.image_limits.limits == {"user_day": 2, "user_month": 50, "global_day": 500, "global_day_eur": 5.0}
        monkeypatch.setenv("SPOT_IMAGE_WIDE_KM", "wide")
        assert any("SPOT_IMAGE_WIDE_KM" in problem for problem in chat.startup_problems())
    finally:
        monkeypatch.delenv("SPOT_IMAGE_UPLOAD")
        monkeypatch.delenv("SPOT_IMAGE_WIDE_KM")
        chat.configure()
    assert chat.IMAGE_UPLOAD is False and chat.image_limits is None


def test_importing_the_photo_path_reads_no_setting(monkeypatch):
    import subprocess
    env = {"SPOT_IMAGE_MODEL": "other", "SPOT_IMAGE_WIDE_KM": "junk", "PATH": ""}
    code = ("import sys; sys.path.insert(0, %r); from spot_api.chat import images, main; "
            "print(images.IMAGE_MODEL, images.WIDE_KM, main.IMAGE_UPLOAD)"
            % str(__import__('pathlib').Path(__file__).resolve().parents[1]))
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd="/", env=env)
    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == "GPT-5-nano 10.0 False"
