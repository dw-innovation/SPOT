"""HTTP for the harness: standard library only, never raises for HTTP or network errors.

The stack is reached on 127.0.0.1, so no name lookup happens there. Calls to outside hosts
(only the geocode recorder) go through `ipv4_only()`: on the machine this was built on,
outbound IPv6 hangs and Python's resolver tries it first (31 s for the first lookup).
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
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


def call(method: str, url: str, body: Any = None, headers: dict | None = None,
         timeout: float = 90.0) -> Response:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={
        "Content-Type": "application/json", "User-Agent": USER_AGENT, **(headers or {})})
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


def jwt_token(secret: str, subject: str = "e2e", lifetime: int = 3600) -> str:
    """An HS256 token for the query API (AUTH_ENABLED), as the frontend's session token."""
    def b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()
    header = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    payload = b64(json.dumps({"sub": subject, "exp": int(time.time()) + lifetime}).encode())
    signature = hmac.new(secret.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
    return f"{header}.{payload}.{b64(signature)}"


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
