"""The one token check accepts exactly what the four copies accept."""
import hashlib
import importlib.util
import time
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from spot_api.common import auth, service_auth
from conftest import SECRET

ROOT = Path(__file__).resolve().parents[2]
COPIES = ["apis/osmquery/app/service_auth.py", "apis/osmtagsearch/app/service_auth.py",
          "apis/kid2-spot-central-nlp-api/app/service_auth.py", "apis/chatapi/spot_chat/service_auth.py",
          "benchmark/e2e/service_auth.py"]


def old_copies():
    return [p for p in COPIES if (ROOT / p).exists()]


def load(path):
    spec = importlib.util.spec_from_file_location("old_" + hashlib.md5(path.encode()).hexdigest()[:6], ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_copies_that_are_still_in_the_repository_are_byte_equal_to_the_one():
    own = Path(service_auth.__file__).read_bytes()
    for path in old_copies():
        assert (ROOT / path).read_bytes() == own, path


@pytest.mark.parametrize("path", old_copies() or [pytest.param("none", marks=pytest.mark.skip("no old copy left"))])
def test_a_token_made_by_a_copy_verifies_in_the_one_and_the_other_way_round(path):
    old = load(path)
    now = time.time()
    for sub, scope in (("frontend", "service"), ("monitor", "monitor"), ("nlp", "service")):
        assert service_auth.verify(old.mint(SECRET, sub, scope, 60, now), SECRET, now=now)["sub"] == sub
        assert old.verify(service_auth.mint(SECRET, sub, scope, 60, now), SECRET, now=now)["scope"] == scope
    # the same refusals
    bad = ["", "a.b", "a.b.c", service_auth.mint(SECRET, "x", "service", 60, now - 100),
           service_auth.mint("another-secret-0123456789", "x", "service", 60, now)]
    for token in bad:
        for module in (old, service_auth):
            with pytest.raises(module.ServiceTokenError):
                module.verify(token, SECRET, now=now)


def make_app(**kwargs):
    app = FastAPI()
    app.add_middleware(auth.ServiceTokenMiddleware, **kwargs)

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/thing")
    def thing(request: Request):
        return {"caller": request.state.caller}

    @app.get("/other")
    def other():
        return {"other": True}

    return TestClient(app)


def test_no_token_is_401_in_the_body_the_services_gave(secret):
    r = make_app().get("/thing")
    assert r.status_code == 401
    assert r.json() == {"status": "error", "errorType": "unauthenticated", "message": "unauthenticated: missing token"}
    assert r.content == b'{"status":"error","errorType":"unauthenticated","message":"unauthenticated: missing token"}'


def test_a_good_token_passes_and_names_the_caller(secret):
    token = service_auth.mint(SECRET, "frontend")
    r = make_app().get("/thing", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and r.json() == {"caller": "frontend"}


def test_a_wrong_expired_or_malformed_token_is_401(secret):
    client = make_app()
    for token in (service_auth.mint("another-secret-0123456789", "x"), service_auth.mint(SECRET, "x", ttl=-5), "junk"):
        r = client.get("/thing", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 401, token
        assert token not in r.text


def test_health_and_options_need_no_token_and_the_check_can_be_off(secret, monkeypatch):
    client = make_app()
    assert client.get("/health").status_code == 200
    assert client.options("/thing").status_code != 401
    monkeypatch.setenv("SERVICE_AUTH", "off")
    assert client.get("/thing").json() == {"caller": "anonymous"}


def test_without_a_secret_nothing_gets_through(monkeypatch):
    monkeypatch.delenv("SERVICE_TOKEN_SECRET", raising=False)
    r = make_app().get("/thing", headers={"Authorization": "Bearer " + service_auth.mint(SECRET, "x")})
    assert r.status_code == 401 and "no usable SERVICE_TOKEN_SECRET" in r.json()["message"]


def test_a_module_can_leave_its_own_paths_to_another_check(secret):
    client = make_app(guarded=lambda path: path != "/other")
    assert client.get("/other").status_code == 200
    assert client.get("/thing").status_code == 401
