"""Every route but /health needs the service token."""

import time

import pytest
from fastapi.testclient import TestClient

import service_auth
import main

SECRET = "invented-secret-0123456789"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SERVICE_AUTH", "on")
    monkeypatch.setenv("SERVICE_TOKEN_SECRET", SECRET)
    return TestClient(main.app)


def bearer(**kw):
    return {"Authorization": f"Bearer {service_auth.mint(SECRET, **kw)}"}


def test_no_token_is_refused(client):
    answer = client.get("/search_osm_tag_v2", params={"word": "cafe"})
    assert answer.status_code == 401 and answer.json()["errorType"] == "unauthenticated"
    assert client.get("/color_mapping", params={"color": "red"}).status_code == 401


@pytest.mark.parametrize("header", ["Bearer nonsense", "Basic abc", "Bearer a.b.c"])
def test_a_bad_token_is_refused(client, header):
    assert client.get("/search_osm_tag_v2", params={"word": "x"}, headers={"Authorization": header}).status_code == 401


def test_wrong_secret_and_expired_are_refused(client):
    other = {"Authorization": "Bearer " + service_auth.mint("another-secret-0123456789", "frontend")}
    assert client.get("/search_osm_tag_v2", params={"word": "x"}, headers=other).status_code == 401
    old = {"Authorization": "Bearer " + service_auth.mint(SECRET, "frontend", ttl=10, now=time.time() - 100)}
    assert client.get("/search_osm_tag_v2", params={"word": "x"}, headers=old).status_code == 401


def test_a_valid_token_gets_through_to_the_route(client):
    # a blank word is answered before the search: [] without Elasticsearch
    for scope in ("service", "monitor"):
        answer = client.get("/search_osm_tag_v2", params={"word": " "}, headers=bearer(scope=scope))
        assert answer.status_code == 200 and answer.json() == []


def test_health_needs_no_token(client):
    assert client.get("/health").status_code in (200, 503)


def test_the_service_does_not_start_without_a_secret(monkeypatch):
    monkeypatch.setenv("SERVICE_AUTH", "on")
    monkeypatch.setenv("SERVICE_TOKEN_SECRET", "short")
    with pytest.raises(RuntimeError):
        main.load_dependencies()




@pytest.fixture
def log(monkeypatch):
    import io

    monkeypatch.delenv("LOG_LEVEL", raising=False)
    out = io.StringIO()
    main.configure_log(out)
    yield out
    main.configure_log()


def test_a_non_ascii_signature_is_a_401_and_a_traceback_prints_no_secret(client, log):
    # A byte like 0xE9 in the signature made compare_digest raise TypeError: a 500 whose traceback
    # (loguru's diagnose, on by default) printed the frame's secret into the log.
    header = {"Authorization": b"Bearer eyJhbGciOiJIUzI1NiJ9.e30.\xe9"}
    assert client.get("/search_osm_tag_v2", params={"word": "cafe"}, headers=header).status_code == 401

    def fails(secret):
        raise TypeError("boom")

    try:
        fails(SECRET)
    except TypeError as exc:
        main.logger.opt(exception=exc).error("unexpected error")
    assert "unexpected error" in log.getvalue() and SECRET not in log.getvalue()


def test_the_default_log_has_no_debug_lines_and_settings_hide_the_password(log):
    main.logger.debug("search_osm_tag_v2 word='an invented word'")
    main.logger.info("an info line")
    assert "an info line" in log.getvalue() and "an invented word" not in log.getvalue()
    from search_engine.settings import Settings
    settings = Settings("h", "m", "c", "s", 1.0, 8080, "elastic", "invented-password")
    assert "invented-password" not in repr(settings)
