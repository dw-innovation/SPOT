"""HTTP for the harness: standard library only, never raises for HTTP or network errors.

The stack is reached on 127.0.0.1, so no name lookup happens there. Calls to outside hosts
(only the geocode recorder) go through `ipv4_only()`: on the machine this was built on,
outbound IPv6 hangs and Python's resolver tries it first (31 s for the first lookup).
"""

from __future__ import annotations

import contextlib
import json
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

USER_AGENT = "spot-e2e/0.1"


@dataclass
class Response:
    status: int          # 0 when no HTTP answer came (refused, timeout, ...)
    body: Any            # parsed JSON, else the text (cut at 2,000 characters)
    seconds: float
    error: str | None = None

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


# The local stack's services, which check the service token (session 19, FE1): a call to one of
# these gets a token unless the caller sets its own `Authorization` header or passes auth=False
# (a case that checks what an unsigned call gets).
SERVICE_PORTS = ("5810", "5811", "5812", "5813", "5816", "5821")
_TOKENS: dict = {}


def service_secret() -> str:
    import os
    return os.getenv("LODESTAR_SERVICE_SECRET") or os.getenv("LODESTAR_JWT_SECRET") or "lodestar-local-only"


def _signed(url: str, headers: dict) -> dict:
    if any(key.lower() == "authorization" for key in headers):
        return headers
    host_port = url.split("/")[2] if url.startswith("http://") else ""
    if host_port.split(":")[0] != "127.0.0.1" or host_port.split(":")[-1] not in SERVICE_PORTS:
        return headers
    secret = service_secret()
    cached = _TOKENS.get(secret)
    if cached is None or cached[0] < time.time():
        _TOKENS[secret] = cached = (time.time() + 1800, jwt_token(secret, "e2e", 3600))
    return {**headers, "Authorization": f"Bearer {cached[1]}"}


def call(method: str, url: str, body: Any = None, headers: dict | None = None,
         timeout: float = 90.0, auth: bool = True) -> Response:
    headers = _signed(url, headers or {}) if auth else (headers or {})
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={
        "Content-Type": "application/json", "User-Agent": USER_AGENT, **headers})
    start = time.monotonic()
    error = None
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as http_error:
        status, raw = http_error.code, http_error.read()
        error = f"HTTP {status}"
    except Exception as exc:  # timeouts, refused connections, resets
        return Response(0, None, time.monotonic() - start, f"{type(exc).__name__}: {exc}")
    seconds = time.monotonic() - start
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = raw.decode(errors="replace")[:2000]
    return Response(status, parsed, seconds, error)


def jwt_token(secret: str, subject: str = "e2e", lifetime: int = 3600, scope: str = "service") -> str:
    """The service token the services check (e2e/service_auth.py: the same file they run)."""
    from . import service_auth
    return service_auth.mint(secret, subject, scope, lifetime)


@contextlib.contextmanager
def ipv4_only():
    """Name lookups inside the block return IPv4 addresses only."""
    original = socket.getaddrinfo

    def getaddrinfo(host, port, family=0, *args, **kwargs):
        return original(host, port, socket.AF_INET, *args, **kwargs)

    socket.getaddrinfo = getaddrinfo
    try:
        yield
    finally:
        socket.getaddrinfo = original
