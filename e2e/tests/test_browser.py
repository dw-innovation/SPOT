"""The browser smoke run's parts that need no browser: the query API proxy and the Nominatim
stand-in (e2e/browser.py)."""

import base64
import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from e2e import browser
from e2e.config import Settings
from e2e.geocode import GeocodeCache


def fake_query_api():
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen["auth"] = self.headers.get("Authorization")
            seen["encoding"] = self.headers.get("Accept-Encoding")
            seen["body"] = self.rfile.read(int(self.headers["Content-Length"]))
            payload = b'{"status": "success"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, seen


def test_proxy_swaps_the_session_token_for_the_service_token():
    upstream, seen = fake_query_api()
    settings = Settings(query=f"http://127.0.0.1:{upstream.server_port}", jwt_secret="s3cret")
    proxy = browser.query_proxy(settings, port=0)
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{proxy.server_port}/run-spot-query", data=b'{"nodes": []}', method="POST",
            headers={"Authorization": "Bearer session-cookie", "Accept-Encoding": "gzip",
                     "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=10) as response:
            assert json.loads(response.read()) == {"status": "success"}
    finally:
        proxy.shutdown()
        upstream.shutdown()
    token = seen["auth"].removeprefix("Bearer ")
    claims = json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "=="))
    assert claims["sub"] == "browser-smoke" and seen["body"] == b'{"nodes": []}'
    assert seen["encoding"] in (None, "identity")  # a gzip answer would reach the frontend undecoded


def test_nominatim_stand_in_answers_from_the_cache(tmp_path):
    cache = GeocodeCache(tmp_path)
    cache.store("Bonn", [{"display_name": "Bonn", "geojson": {"type": "Polygon", "coordinates": []}}])
    status, body = browser.nominatim_answer(cache, f"{browser.NOMINATIM}?q=bonn&format=json")
    assert status == 200 and json.loads(body)[0]["display_name"] == "Bonn"
    status, body = browser.nominatim_answer(cache, f"{browser.NOMINATIM}?q=Nowhere")
    assert status == 404 and "not in the geocode cache" in body


def test_frontend_settings_keep_everything_local():
    env = browser.frontend_env(Settings())
    assert env["SPOT_TEST_SIGN_IN"] == "1" and env["NODE_ENV"] == "development"
    assert env["OSM_API"] == f"http://127.0.0.1:{browser.PROXY_PORT}"
    outside = [v for k, v in env.items() if v.startswith("http") and "127.0.0.1" not in v]
    assert all(".invalid" in v for v in outside), outside
