import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from spot_api.app import create_app
from spot_api.common import config, service_auth
from conftest import SECRET


class Fake:
    name = "fake"

    def __init__(self, ok=True):
        self.ok = ok

    def mount(self, app, ctx):
        router = APIRouter()

        @router.get("/fake")
        def fake():
            return {"fake": True}

        app.include_router(router)

    def health_checks(self, ctx):
        def check():
            if not self.ok:
                raise RuntimeError("down")
            return "fine"

        return [("dependency", check, True)]


def headers():
    return {"Authorization": "Bearer " + service_auth.mint(SECRET, "monitor", "monitor")}


def test_health_and_live_are_open_and_add_up_the_modules(secret):
    with TestClient(create_app([Fake()])) as client:
        r = client.get("/health")
        assert r.status_code == 200 and r.json()["modules"]["fake"]["checks"]["dependency"]["ok"]
        assert client.get("/live").json() == {"status": "ok"}


def test_a_failed_critical_check_is_503(secret):
    with TestClient(create_app([Fake(ok=False)])) as client:
        r = client.get("/health")
        assert r.status_code == 503 and r.json()["status"] == "degraded"
        assert client.get("/live").status_code == 200


def test_a_module_route_needs_the_token(secret):
    with TestClient(create_app([Fake()])) as client:
        assert client.get("/fake").status_code == 401
        assert client.get("/fake", headers=headers()).json() == {"fake": True}


def test_the_service_does_not_start_with_bad_settings(monkeypatch):
    monkeypatch.setenv("SPOT_MONGO_TIMEOUT_MS", "soon")
    with pytest.raises(RuntimeError) as e:
        with TestClient(create_app()):
            pass
    message = str(e.value)
    assert "SPOT_MONGO_TIMEOUT_MS" in message and "SERVICE_TOKEN_SECRET" in message  # both named at once


def test_it_starts_with_the_check_off_and_needs_no_mongo(monkeypatch):
    monkeypatch.setenv("SERVICE_AUTH", "off")
    with TestClient(create_app()) as client:
        assert client.get("/health").json()["status"] == "ok"
        assert client.get("/nothing").status_code == 404
