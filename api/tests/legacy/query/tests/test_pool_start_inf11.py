"""Flask 3 has no `before_first_request`; the connection pool is still opened once, before the
first request, and a failed start is tried again."""
import app as app_module


def test_the_pool_is_opened_once_before_the_first_request(monkeypatch):
    calls = []
    monkeypatch.setattr(app_module, "initialize_connection_pool", lambda config: calls.append(config))
    monkeypatch.setattr(app_module, "_pool_ready", False)
    client = app_module.app.test_client()
    client.get("/health")
    client.get("/health")
    assert len(calls) == 1


def test_a_failed_pool_start_is_tried_again_on_the_next_request(monkeypatch):
    attempts = []

    def flaky(config):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("database not up yet")

    monkeypatch.setattr(app_module, "initialize_connection_pool", flaky)
    monkeypatch.setattr(app_module, "_pool_ready", False)
    monkeypatch.setitem(app_module.app.config, "PROPAGATE_EXCEPTIONS", False)
    client = app_module.app.test_client()
    client.get("/health")
    client.get("/health")
    assert len(attempts) == 2


def test_a_caller_without_a_token_never_opens_the_pool_and_health_names_a_failed_start(monkeypatch):
    # The pool was opened before the token check (anonymous callers made the service
    # connect, and got a 500 instead of a 401); /health answered 500 instead of its 503.
    attempts = []

    def down(config):
        attempts.append(1)
        raise RuntimeError("database not up yet")

    monkeypatch.setattr(app_module, "initialize_connection_pool", down)
    monkeypatch.setattr(app_module, "_pool_ready", False)
    monkeypatch.setenv("SERVICE_AUTH", "on")
    monkeypatch.setenv("SERVICE_TOKEN_SECRET", "invented-secret-0123456789")
    client = app_module.app.test_client()
    answer = client.post("/validate-spot-query", json={})
    assert answer.status_code == 401 and attempts == []
    health = client.get("/health")
    assert health.status_code == 503 and len(attempts) == 1
    assert "database not up yet" in health.get_data(as_text=True)
