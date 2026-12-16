"""The OSM query: the three routes that turn a spot query (the IMR) into PostgreSQL and run it on PostGIS.

    from spot_api.query import QueryModule      # create_app([QueryModule(), ...])
    from spot_api.query import run               # run("/get-pg-query", imr): the other modules' call, no HTTP

Importing the package loads nothing (no driver, no connection, no settings, no schema); see `module.py` and `main.py`.
"""

from __future__ import annotations


def __getattr__(name: str):
    if name == "QueryModule":
        from .module import QueryModule
        return QueryModule
    raise AttributeError(name)


class Answer:
    """What a route answers, without HTTP: the status, the body as the route wrote it (bytes) and its content type."""

    def __init__(self, status: int, body: bytes, content_type: str) -> None:
        self.status, self.body, self.content_type = status, body, content_type

    @property
    def ok(self) -> bool:
        return self.status == 200

    def json(self):
        import json
        return json.loads(self.body)

    def __repr__(self) -> str:
        return f"Answer({self.status}, {self.content_type!r}, {len(self.body)} bytes)"


def run(path: str, query: dict) -> Answer:
    """The body of one of the three routes (`/validate-spot-query`, `/get-pg-query`, `/run-spot-query`) for a spot query
    (the IMR) given as a dict, by a plain call: the same code, the same pool and the same answers as the route (the body
    is read as the JSON of an `application/json` request). Blocking, like the routes (they are sync functions run in the
    thread pool); call it from a thread, not from the event loop."""
    import json

    from . import main
    from .answers import RawBody
    if path not in main.HANDLERS:
        raise ValueError(f"no such route: {path!r}; one of {', '.join(main.HANDLERS)}")
    response = main.HANDLERS[path](RawBody("application/json", json.dumps(query).encode("utf-8")))
    return Answer(response.status_code, bytes(response.body), response.media_type or response.headers.get("content-type", ""))
