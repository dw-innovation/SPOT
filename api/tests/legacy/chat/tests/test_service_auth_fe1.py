"""The chat API accepts the service token as well as the API key, and is closed without either."""

import pytest
from fastapi import HTTPException

import api
from spot_chat import service_auth

SECRET = "invented-secret-0123456789"


@pytest.fixture
def closed(monkeypatch):
    monkeypatch.setattr(api, "API_KEY", "")
    monkeypatch.setenv("SERVICE_AUTH", "on")
    monkeypatch.setenv("SERVICE_TOKEN_SECRET", SECRET)


def bearer(**kw):
    return "Bearer " + service_auth.mint(SECRET, **kw)


def test_no_credentials_is_a_401(closed):
    with pytest.raises(HTTPException) as caught:
        api.check_key(None, None)
    assert caught.value.status_code == 401


def test_a_valid_token_names_its_caller(closed):
    assert api.check_key(None, bearer(sub="frontend"))["sub"] == "frontend"
    claims = api.check_key(None, bearer(sub="monitor", scope="monitor"))
    assert (claims["sub"], claims["scope"]) == ("monitor", "monitor")


@pytest.mark.parametrize("header", ["Bearer nonsense", "Basic abc", "Bearer a.b.c"])
def test_a_bad_token_is_a_401(closed, header):
    with pytest.raises(HTTPException):
        api.check_key(None, header)


def test_a_token_of_another_secret_is_a_401(closed):
    with pytest.raises(HTTPException):
        api.check_key(None, "Bearer " + service_auth.mint("another-secret-0123456789"))


def test_the_api_key_still_works(closed, monkeypatch):
    monkeypatch.setattr(api, "API_KEY", "k")
    assert api.check_key("k", None)["sub"] == "api-key"
    with pytest.raises(HTTPException):
        api.check_key("wrong", None)


def test_off_is_open(monkeypatch):
    monkeypatch.setattr(api, "API_KEY", "")
    monkeypatch.setenv("SERVICE_AUTH", "off")
    assert api.check_key(None, None)["sub"] == "anonymous"


def test_a_closed_route_through_the_client(closed):
    from fastapi.testclient import TestClient

    client = TestClient(api.app)
    assert client.post("/validate", json={"query": {}}).status_code == 401
    assert client.get("/health").status_code == 200
