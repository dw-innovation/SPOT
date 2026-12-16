"""The state of one request: the old `flask.g`, without Flask.

The query code keeps what one request works out (the connection, the search area, the UTM zone) in `g`, as it did in
Flask. A route runs inside `scope()`; each scope has its own state (a context variable, so a route in a worker thread
and a health check in another never share it), and `g` is a stand-in for the state of the scope that is current.

    with scope():
        g.area = {...}
        "db" in g, g.pop("db", None), getattr(g, "area", None), hasattr(g, "area")

Using `g` outside a scope is a RuntimeError, as using `flask.g` outside an application context was.
"""

from __future__ import annotations

import contextvars
from contextlib import contextmanager
from typing import Any, Iterator

_state: contextvars.ContextVar[dict | None] = contextvars.ContextVar("spot_query_state", default=None)


def _current() -> dict:
    state = _state.get()
    if state is None:
        raise RuntimeError("working outside of a request scope: wrap the call in request_state.scope()")
    return state


class _State:
    """`g`: attribute access to the current scope's dict."""

    def __getattr__(self, name: str) -> Any:
        try:
            return _current()[name]
        except KeyError:
            raise AttributeError(name) from None

    def __setattr__(self, name: str, value: Any) -> None:
        _current()[name] = value

    def __delattr__(self, name: str) -> None:
        try:
            del _current()[name]
        except KeyError:
            raise AttributeError(name) from None

    def __contains__(self, name: object) -> bool:
        return name in _current()

    def __iter__(self):
        return iter(_current())

    def get(self, name: str, default: Any = None) -> Any:
        return _current().get(name, default)

    def pop(self, name: str, *default: Any) -> Any:
        return _current().pop(name, *default)

    def setdefault(self, name: str, default: Any = None) -> Any:
        return _current().setdefault(name, default)


g = _State()


@contextmanager
def scope() -> Iterator[dict]:
    """A new, empty state for the code inside the `with`; the one outside comes back after it."""
    token = _state.set({})
    try:
        yield _state.get()
    finally:
        _state.reset(token)
