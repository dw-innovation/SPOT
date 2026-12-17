"""Serves the dashboard's static file behind HTTP Basic Auth (user and password from the env file). With no
password set the dashboard stays closed: nothing is served (as the analytics dashboard does, INF37)."""

from __future__ import annotations

import base64
import hmac
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .config import MonitorSettings


def authorised(header: str | None, user: str, password: str) -> bool:
    if not password or not header or not header.lower().startswith("basic "):
        return False
    try:
        given = base64.b64decode(header[6:].strip(), validate=True).decode("utf-8")
    except Exception:
        return False
    name, sep, secret = given.partition(":")   # a colon is allowed in the password
    if not sep:
        return False
    return hmac.compare_digest(name.encode(), user.encode()) & hmac.compare_digest(secret.encode(), password.encode())


def make_handler(s: MonitorSettings):
    class Handler(BaseHTTPRequestHandler):
        server_version = "spot-monitor"

        def log_message(self, *args):   # no access log: nothing but the dashboard is served
            pass

        def _send(self, code: int, body: bytes, headers: dict | None = None, ctype: str = "text/html; charset=utf-8"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not s.dashboard_password:
                return self._send(503, b"The dashboard is closed: no password is set.", ctype="text/plain")
            if not authorised(self.headers.get("Authorization"), s.dashboard_user, s.dashboard_password):
                return self._send(401, b"Authentication required.", {"WWW-Authenticate": 'Basic realm="SPOT status"'}, "text/plain")
            if self.path.split("?")[0] not in ("/", "/index.html"):
                return self._send(404, b"Not found.", ctype="text/plain")
            page = s.dashboard_dir / "index.html"
            if not page.exists():
                return self._send(503, b"No check has run yet.", ctype="text/plain")
            return self._send(200, page.read_bytes())


    return Handler


def serve(s: MonitorSettings) -> ThreadingHTTPServer:
    """Starts the server in a daemon thread and returns it (`.shutdown()` stops it)."""
    server = ThreadingHTTPServer((s.dashboard_bind, s.dashboard_port), make_handler(s))
    threading.Thread(target=server.serve_forever, daemon=True, name="dashboard").start()
    return server
