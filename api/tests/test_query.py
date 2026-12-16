"""The query as a module of the API (the old service's own suite runs against it: tests/legacy/run.py query)."""
import json
import threading

import pytest
from fastapi.testclient import TestClient

from spot_api.app import create_app
from spot_api.query import QueryModule
from spot_api.query import request_state
from spot_api.query.answers import jsonify

DATABASE = {"DATABASE_NAME": "x", "DATABASE_USER": "x", "DATABASE_PASSWORD": "x", "DATABASE_HOST": "127.0.0.1",
            "DATABASE_PORT": "9", "TABLE_VIEW": "planet", "TIMEOUT": "1000"}
BODY = {"area": {"type": "bbox", "bbox": [7.0, 50.0, 7.02, 50.01]},
        "nodes": [{"id": 0, "type": "nwr", "name": "cafe",
                   "filters": [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"}]}]}], "edges": []}


@pytest.fixture
def client(monkeypatch):
    from spot_api.query import main
    for name, value in DATABASE.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("SERVICE_AUTH", "off")
    monkeypatch.setattr(main, "_pool_ready", False)
    monkeypatch.setattr(main, "initialize_connection_pool", lambda config: None)
    return TestClient(create_app([QueryModule()]), raise_server_exceptions=False)


def test_the_old_paths_are_kept():
    from spot_api.main import app
    paths = {route.path for route in app.routes}
    assert {"/validate-spot-query", "/get-pg-query", "/run-spot-query", "/health", "/live"} <= paths
    methods = {route.path: route.methods for route in app.routes if hasattr(route, "methods")}
    assert methods["/run-spot-query"] == {"POST"}


def test_answers_are_what_flask_made_of_them():
    answer = jsonify({"b": 1, "a": ["é", {"z": None, "y": 1.5}]}, 422)
    assert answer.status_code == 422 and answer.media_type == "application/json"
    assert answer.body == b'{"a":["\\u00e9",{"y":1.5,"z":null}],"b":1}\n'


def test_a_valid_query_is_a_success_and_a_bad_one_a_400_in_the_old_body(client):
    ok = client.post("/validate-spot-query", json=BODY)
    assert ok.status_code == 200 and ok.content == b'{"status":"success"}\n'
    bad = client.post("/validate-spot-query", json={"area": 3})
    assert bad.status_code == 400
    assert bad.json()["errorType"] == "spot_queryInvalid" and bad.json()["status"] == "error"


@pytest.mark.parametrize("kwargs, status, error_type", [
    ({"content": b"{not json", "headers": {"content-type": "application/json"}}, 400, "badRequest"),
    ({"content": b"x", "headers": {"content-type": "text/plain"}}, 415, "unsupportedMediaType"),
])
def test_a_body_that_is_not_json_is_the_old_json_error(client, kwargs, status, error_type):
    answer = client.post("/validate-spot-query", **kwargs)
    assert answer.status_code == status and answer.json()["errorType"] == error_type
    assert "Failed to decode" not in answer.text   # the reason is not sent, as with the old service


def test_the_wrong_method_on_its_own_path_is_a_json_405_and_other_paths_keep_the_api_default(client):
    answer = client.get("/run-spot-query")
    assert answer.status_code == 405 and answer.json()["errorType"] == "methodNotAllowed"
    assert client.get("/no-such-route").json() == {"detail": "Not Found"}


def test_a_failure_nobody_expected_is_a_json_500_without_internals(client, monkeypatch):
    from spot_api.query import main

    def broken(spot_query):
        raise KeyError("some internal detail")

    monkeypatch.setattr(main.constructor, "construct_query_from_graph", broken)
    monkeypatch.setattr(main, "get_db", lambda: type("Db", (), {"cursor": lambda self, **k: object()})())
    answer = client.post("/get-pg-query", json=BODY)
    assert answer.status_code == 500 and answer.json()["errorType"] == "internalError"
    assert "some internal detail" not in answer.text


def test_a_start_without_the_database_settings_is_refused_and_all_are_named(monkeypatch):
    for name in DATABASE:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SERVICE_AUTH", "off")
    with pytest.raises(RuntimeError, match="DATABASE_NAME.*TIMEOUT"):
        with TestClient(create_app([QueryModule()])):
            pass


def test_the_names_before_the_service_token_are_still_read(monkeypatch):
    from spot_api.query import main
    monkeypatch.delenv("SERVICE_TOKEN_SECRET", raising=False)
    monkeypatch.delenv("SERVICE_AUTH", raising=False)
    monkeypatch.setenv("JWT_SECRET", "an-old-secret-of-16-or-more")
    monkeypatch.setenv("AUTH_ENABLED", "false")
    main.old_setting_names()
    import os
    assert os.environ["SERVICE_TOKEN_SECRET"] == "an-old-secret-of-16-or-more" and os.environ["SERVICE_AUTH"] == "off"
    monkeypatch.delenv("SERVICE_TOKEN_SECRET")
    monkeypatch.delenv("SERVICE_AUTH")


def test_health_adds_the_database_and_names_a_pool_that_cannot_start(client, monkeypatch):
    from spot_api.query import main

    def down(config):
        raise RuntimeError("database not up yet")

    monkeypatch.setattr(main, "initialize_connection_pool", down)
    answer = client.get("/health")
    assert answer.status_code == 503
    body = answer.json()
    assert body["status"] == "degraded" and "database not up yet" in body["checks"]["database"]["detail"]
    assert body["modules"]["query"]["status"] == "degraded"


def test_the_pool_is_opened_once_and_a_failed_start_is_tried_again(client, monkeypatch):
    from spot_api.query import main
    attempts = []

    def flaky(config):
        attempts.append(config["name"])
        if len(attempts) == 1:
            raise RuntimeError("not yet")

    monkeypatch.setattr(main, "initialize_connection_pool", flaky)
    assert client.post("/validate-spot-query", json=BODY).status_code == 500
    assert client.post("/validate-spot-query", json=BODY).status_code == 200
    assert client.post("/validate-spot-query", json=BODY).status_code == 200
    assert attempts == ["x", "x"]


def test_a_caller_without_a_token_never_opens_the_pool(client, monkeypatch, secret):
    from spot_api.query import main
    monkeypatch.setenv("SERVICE_AUTH", "on")
    attempts = []
    monkeypatch.setattr(main, "initialize_connection_pool", lambda config: attempts.append(1))
    assert client.post("/validate-spot-query", json=BODY).status_code == 401 and attempts == []


def test_each_request_has_its_own_state():
    seen = []

    def work(n):
        with request_state.scope() as state:
            request_state.g.area = {"n": n}
            seen.append((n, request_state.g.area["n"], "db" in request_state.g))

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(seen) == [(n, n, False) for n in range(8)]
    with pytest.raises(RuntimeError):
        request_state.g.area
    with request_state.scope():
        assert getattr(request_state.g, "area", None) is None and not hasattr(request_state.g, "area")
        assert request_state.g.pop("db", None) is None


def test_the_sql_answer_is_text_and_the_json_ones_are_sorted(client, monkeypatch):
    from spot_api.query import main

    class Composed:
        def as_string(self, cursor):
            return "SELECT 1"

    monkeypatch.setattr(main, "get_db", lambda: type("Db", (), {"cursor": lambda self, **k: object()})())
    monkeypatch.setattr(main, "check_area_surface", lambda db, q: None)
    monkeypatch.setattr(main, "ensure_opening_hours", lambda db, q: None)
    monkeypatch.setattr(main.constructor, "construct_query_from_graph", lambda q: Composed())
    answer = client.post("/get-pg-query", json=BODY)
    assert answer.status_code == 200 and answer.text == "SELECT 1"
    assert answer.headers["content-type"] == "text/html; charset=utf-8"


def test_the_query_paths_answer_compressed_when_asked_and_no_other_path_does():
    """The old service's Flask-Compress: gzip from 500 bytes for a client that accepts it, on the query's paths only."""
    import asyncio
    import gzip

    from spot_api.query.module import GzipOnPaths

    async def big(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": b"[" + b"1," * 600 + b"1]"})

    def call(path, accept="gzip"):
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "method": "POST", "path": path, "headers": [(b"accept-encoding", accept.encode())]}
        asyncio.run(GzipOnPaths(big)(scope, receive, send))
        headers = dict(sent[0]["headers"])
        return headers.get(b"content-encoding"), b"".join(m.get("body", b"") for m in sent[1:])

    encoding, body = call("/run-spot-query")
    assert encoding == b"gzip" and gzip.decompress(body) == b"[" + b"1," * 600 + b"1]"
    assert call("/run-spot-query", accept="identity")[0] is None
    assert call("/search_osm_tag_v2")[0] is None and call("/chat")[0] is None


def test_the_pool_maximum_comes_from_the_setting_default_20_and_a_junk_value_stops_the_start(monkeypatch):
    from spot_api.query.lib import database
    monkeypatch.delenv("DATABASE_POOL_MAX", raising=False)
    assert database.pool_maximum() == 20
    monkeypatch.setenv("DATABASE_POOL_MAX", " 32 ")
    assert database.pool_maximum() == 32
    seen = {}

    def fake(**kwargs):
        seen.update(kwargs)
        return object()

    for config in ({"user": "u", "password": "p", "host": "h", "port": "1", "name": "n"},):
        monkeypatch.setattr(database.psycopg2.pool, "ThreadedConnectionPool", fake)
        monkeypatch.setattr(database, "db_pool", None)
        database.initialize_connection_pool(config)
    assert seen["maxconn"] == 32
    for junk in ("many", "0", "-3", "2.5"):
        monkeypatch.setenv("DATABASE_POOL_MAX", junk)
        with pytest.raises(ValueError):
            database.pool_maximum()
        for name, value in DATABASE.items():
            monkeypatch.setenv(name, value)
        assert any("DATABASE_POOL_MAX" in problem for problem in QueryModule().startup_problems(None))
