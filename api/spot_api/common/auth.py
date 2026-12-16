"""The service token check as one ASGI middleware, for every module.

It replaces the four copies of the same few lines (NLP, tag search and query each had a middleware or a
`before_request` hook around `service_auth.authorize`). The answer to a caller without a good token is the one the
three services gave: 401 with `{"status": "error", "errorType": "unauthenticated", "message": "unauthenticated:
<why>"}`. The check reads `SERVICE_TOKEN_SECRET` and `SERVICE_AUTH` on every request, as `service_auth` does, and
leaves the caller's name (the token's `sub`) in `request.state.caller`.

A module whose routes answer to another key (the chat's own API key) says which paths are the token's with
`guarded`, a function of the path; the default is every path.
"""

from __future__ import annotations

import json
from typing import Callable

from . import service_auth

OPEN_PATHS = ("/health", "/live")


def unauthenticated_body(why: str) -> dict:
    return {"status": "error", "errorType": "unauthenticated", "message": f"unauthenticated: {why}"}


class ServiceTokenMiddleware:
    """Pure ASGI (no response is buffered): it reads the Authorization header and either lets the request go on
    or answers 401 itself."""

    def __init__(self, app, open_paths: tuple[str, ...] = OPEN_PATHS, guarded: Callable[[str], bool] | None = None):
        self.app = app
        self.open_paths = open_paths
        self.guarded = guarded

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if (scope.get("method") == "OPTIONS" or path in self.open_paths
                or (self.guarded is not None and not self.guarded(path))):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        try:
            claims = service_auth.authorize(headers)
        except service_auth.ServiceTokenError as exc:
            # written as the old services' JSONResponse wrote it (compact, UTF-8), so the bytes are theirs too
            body = json.dumps(unauthenticated_body(str(exc)), ensure_ascii=False, allow_nan=False, indent=None,
                              separators=(",", ":")).encode("utf-8")
            await send({"type": "http.response.start", "status": 401,
                        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})
            return
        state = scope.setdefault("state", {})
        state["caller"] = claims["sub"]
        state["scope"] = claims.get("scope")  # a monitor token may carry another subject: its scope still says so
        await self.app(scope, receive, send)
