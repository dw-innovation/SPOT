"""What the old query tests use of Flask, made of the API's own parts (test-only; nothing here is in the API).

The old suite (the query service's own suite, `tests/legacy/query/tests`) was written for a Flask application: it imports `flask.g` and
`Flask(...).app_context()` to put a search area in the request state, and it takes `app.test_client()` of the
application, whose answers have `get_json()` and `get_data()`. The alias `flask` points here (`g`, `Flask`) and
`install()` gives the API's application for this module alone (`spot_api.query.main.app`) the rest (`config`,
`test_client()`, `app_context()`), so that the 644 old tests run unchanged against the API.
"""

from __future__ import annotations

from spot_api.query.request_state import g, scope  # `from flask import g`

__all__ = ["Flask", "g"]


class Flask:
    """`Flask("test").app_context()`: a request state for the `with`."""

    def __init__(self, name: str = "") -> None:
        self.name = name
        self.config: dict = {}

    def app_context(self):
        return scope()


class Answer:
    """An answer as Flask's test client gives it (`get_json`, `get_data`, `data`), over the test client's own."""

    def __init__(self, response) -> None:
        self._response = response

    def get_json(self):
        return self._response.json()

    def get_data(self, as_text: bool = False):
        return self._response.text if as_text else self._response.content

    @property
    def data(self) -> bytes:
        return self._response.content

    def __getattr__(self, name: str):
        return getattr(self._response, name)


class Client:
    def __init__(self, app) -> None:
        from fastapi.testclient import TestClient
        self.application = app
        self._client = TestClient(app, raise_server_exceptions=False)

    def _call(self, method: str, url: str, json=None, data=None, content_type=None, headers=None, **kwargs):
        headers = dict(headers or {})
        if content_type:
            headers["content-type"] = content_type
        # a header is bytes on the wire, read as latin-1 (a test sends a character past ASCII to see it is a 401)
        headers = {key: value.encode("latin-1") if isinstance(value, str) else value for key, value in headers.items()}
        if data is not None:
            kwargs["content"] = data
        return Answer(self._client.request(method, url, json=json, headers=headers, **kwargs))

    def get(self, url, **kw):
        return self._call("GET", url, **kw)

    def post(self, url, **kw):
        return self._call("POST", url, **kw)


class _UrlMap:
    """`app.url_map.iter_rules()`: the application's own paths, each with a `rule`."""

    def __init__(self, app) -> None:
        self._app = app

    def iter_rules(self):
        from types import SimpleNamespace
        return [SimpleNamespace(rule=route.path) for route in self._app.routes if hasattr(route, "methods")]


def install() -> None:
    from spot_api.query import main

    app = main.app
    app.config = {}
    app.test_client = lambda: Client(app)
    app.app_context = scope
    app.test_request_context = lambda *a, **k: scope()
    app.url_map = _UrlMap(app)
