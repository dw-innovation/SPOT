"""FE1 (session 19): the service token the services check, and this harness's way of sending it."""

import json
import time

import pytest

from e2e import net, service_auth

SECRET = "invented-secret-0123456789"
# also in the frontend's tests/unit/serviceToken.test.ts: the two sides make the same token
VECTOR = ("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzcG90Iiwic3ViIjoiZnJvbnRlbmQiLCJzY29wZSI6InNlcnZpY2Ui"
          "LCJpYXQiOjE4MDAwMDAwMDAsImV4cCI6MTgwMDAwMDMwMH0.T8jtQBt6FyMBbIdbehHYdJuTLJYuIKM1rYPfn2V1EQQ")


def test_the_token_is_the_frontends_token():
    assert service_auth.mint(SECRET, "frontend", "service", 300, now=1800000000) == VECTOR
    assert service_auth.verify(VECTOR, SECRET, now=1800000100)["sub"] == "frontend"


@pytest.mark.parametrize("change, why", [
    (lambda t: t[:-2] + "xx", "wrong signature"),
    (lambda t: "x" + t, "malformed"),
])
def test_a_changed_token_is_refused(change, why):
    with pytest.raises(service_auth.ServiceTokenError):
        service_auth.verify(change(VECTOR), SECRET, now=1800000100)


def test_expired_wrong_secret_and_scope():
    with pytest.raises(service_auth.ServiceTokenError, match="expired"):
        service_auth.verify(VECTOR, SECRET, now=1800000301)
    with pytest.raises(service_auth.ServiceTokenError, match="signature"):
        service_auth.verify(VECTOR, "another-secret-0123456789", now=1800000100)
    with pytest.raises(service_auth.ServiceTokenError, match="scope"):
        service_auth.verify(VECTOR, SECRET, scopes=("monitor",), now=1800000100)


def test_a_none_algorithm_token_is_refused():
    import base64

    def b64(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()
    forged = f"{b64({'alg': 'none'})}.{b64({'iss': 'spot', 'sub': 'x', 'scope': 'service', 'exp': time.time() + 99})}."
    with pytest.raises(service_auth.ServiceTokenError):
        service_auth.verify(forged, SECRET)


def test_a_monitor_token_is_labelled_and_read_only_scope():
    claims = service_auth.verify(service_auth.mint(SECRET, "monitor", "monitor", 86400), SECRET)
    assert (claims["sub"], claims["scope"]) == ("monitor", "monitor")
    with pytest.raises(service_auth.ServiceTokenError):   # a route that writes asks for "service"
        service_auth.verify(service_auth.mint(SECRET, "monitor", "monitor", 60), SECRET, scopes=("service",))


def test_a_short_secret_makes_and_checks_nothing():
    with pytest.raises(ValueError):
        service_auth.mint("short")
    with pytest.raises(service_auth.ServiceTokenError):
        service_auth.verify(VECTOR, "short")


def test_the_harness_signs_calls_to_the_stack_only():
    assert "Authorization" in net._signed("http://127.0.0.1:5812/transform", {})
    assert "Authorization" not in net._signed("https://nominatim.example/search", {})
    assert "Authorization" not in net._signed("http://127.0.0.1:9202/", {})
    own = {"Authorization": "Bearer mine"}
    assert net._signed("http://127.0.0.1:5811/x", own) == own
