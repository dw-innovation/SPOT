"""The demo's password page: the same curtain the other sites have (their `src/lib/demo-gate.ts`), in front of apps that
have none of their own. It is a deploy piece only: the demo's code is unchanged.

Caddy asks this service about every request first (`forward_auth`, see ../caddy/spot.caddy.example). A request with a
valid cookie gets 200 and goes on to the app. A page view without one gets the password page with status 401, at the
address asked for, so a reload after the right password shows that page; anything else (API calls, the build's files)
gets a bare 401. The page sends the password to POST /_spot-gate/login, which sets the cookie (30 days, per site,
HttpOnly, Secure, SameSite=Lax). Every attempt counts against a limit per client address (8 in 10 minutes), right or
wrong, as the front door's does. A curtain in front of a demo, not access control: the apps' own checks behind it are unchanged.

The passwords are stored as bcrypt hashes (Caddy's `hash-password`, so the hashes of the earlier `basic_auth` screen stay
valid) in a secrets file, one `key value` per line: `secret` (the cookie key), `spot` and `status` (one hash per site).
The file is read again when it changes, so a new password needs no restart; the hash is part of what the cookie signs,
so a new password ends every cookie of that site. Standard library only (bcrypt through the system's libcrypt).
"""

import base64
import ctypes
import ctypes.util
import hashlib
import hmac
import html
import json
import os
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SECRETS_FILE = Path(os.environ.get("GATE_SECRETS_FILE", "/run/gate/gate.secrets"))
PORT = int(os.environ.get("GATE_PORT", "8080"))
SITES = ("spot", "status")
COOKIE = "spot_gate"
COOKIE_MAX_AGE = 30 * 24 * 60 * 60
ATTEMPTS_MAX, ATTEMPTS_WINDOW = 8, 10 * 60
MAX_PASSWORD_LENGTH = 200
MAX_BODY = 4096
PREFIX = "/_spot-gate"
HERE = Path(__file__).resolve().parent

TEXT = {
    "spot": {"title": "Demo password", "submit": "Open the demo"},
    "status": {"title": "Status password", "submit": "Open the status page"},
}
ERRORS = {
    "wrong": "That is not the password.",
    "limited": "Too many attempts. Wait a few minutes, then try again.",
    "failed": "Something went wrong. Please try again.",
}

# --- bcrypt through libcrypt (crypt(3) is not thread-safe: one call at a time, which also caps the CPU it takes) ---
_libcrypt = ctypes.CDLL(ctypes.util.find_library("crypt") or "libcrypt.so.1")
_libcrypt.crypt.restype = ctypes.c_char_p
_libcrypt.crypt.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
_crypt_lock = threading.Lock()


def verify_password(password: str, stored: str) -> bool:
    """Whether `password` is the one the bcrypt hash `stored` was made from. Anything else matches nothing."""
    if not stored.startswith(("$2a$", "$2b$", "$2y$")) or len(stored) != 60:
        return False
    with _crypt_lock:
        result = _libcrypt.crypt(password.encode("utf-8"), stored.encode("ascii"))
    return result is not None and hmac.compare_digest(result, stored.encode("ascii"))


# --- the secrets file, read again when it changes ---
_secrets: dict[str, str] = {}
_secrets_stamp = None
_secrets_lock = threading.Lock()


def load_secrets() -> dict[str, str]:
    global _secrets, _secrets_stamp
    try:
        stat = SECRETS_FILE.stat()
    except OSError:
        return {}
    stamp = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
    with _secrets_lock:
        if stamp != _secrets_stamp:
            values = {}
            for line in SECRETS_FILE.read_text().splitlines():
                key, _, value = line.strip().partition(" ")
                if key and not key.startswith("#"):
                    values[key] = value.strip()
            _secrets, _secrets_stamp = values, stamp
        return _secrets


# --- the cookie: when it stops being valid and a signature over that, the site and the site's hash ---
def _sign(expires: int, site: str, secret: str, password_hash: str) -> str:
    message = f"spot-gate\n{site}\n{expires}\n{password_hash}".encode()
    digest = hmac.new(secret.encode(), message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def make_cookie(site: str, secret: str, password_hash: str, now: float | None = None) -> str:
    expires = int(((now or time.time()) + COOKIE_MAX_AGE) * 1000)
    return f"{expires}.{_sign(expires, site, secret, password_hash)}"


def valid_cookie(value: str | None, site: str, secret: str, password_hash: str, now: float | None = None) -> bool:
    if not value or not secret or not password_hash:
        return False
    expires_part, _, signature = value.partition(".")
    if not expires_part.isdigit() or len(expires_part) > 15 or not signature or "." in signature:
        return False
    expires = int(expires_part)
    if expires <= (now or time.time()) * 1000:
        return False
    return hmac.compare_digest(signature, _sign(expires, site, secret, password_hash))


# --- attempts per client address ---
_attempts: dict[tuple[str, str], list[float]] = {}
_attempts_lock = threading.Lock()


def attempt_allowed(site: str, address: str, now: float | None = None) -> tuple[bool, int]:
    now = now or time.time()
    with _attempts_lock:
        if len(_attempts) > 10_000:  # a flood of addresses: forget the oldest windows
            for key in [k for k, v in _attempts.items() if not v or v[-1] < now - ATTEMPTS_WINDOW]:
                del _attempts[key]
        recent = [t for t in _attempts.get((site, address), []) if t > now - ATTEMPTS_WINDOW]
        if len(recent) >= ATTEMPTS_MAX:
            _attempts[(site, address)] = recent
            return False, int(recent[0] + ATTEMPTS_WINDOW - now) + 1
        recent.append(now)
        _attempts[(site, address)] = recent
        return True, 0


def is_page_view(method: str, path: str, fetch_mode: str = "") -> bool:
    """the front door's rule: a GET or HEAD outside the API and the build's files is a page view. Also any address the browser
    opens as a page (Sec-Fetch-Mode: navigate), so a sign-in link from an email (/api/auth/callback/...) opened in a new
    browser shows the password page and, after the password, goes on at the same address."""
    if method not in ("GET", "HEAD"):
        return False
    if fetch_mode.strip().lower() == "navigate":
        return True
    return not any(part in ("api", "_next") for part in path.split("?", 1)[0].split("/"))


# The demo's mark and wordmark; the status page has a variant of each with the same shape in teal (spot-status-*.svg), so
# the two password pages, like the two cards on the start page, tell apart. The demo's own files are unchanged.
LOGO = {"spot": (HERE / "spot-logo.svg").read_text(), "status": (HERE / "spot-status-logo.svg").read_text()}
ICON = {"spot": (HERE / "spot-icon.svg").read_bytes(), "status": (HERE / "spot-status-icon.svg").read_bytes()}
FONT = (HERE / "inter-latin.woff2").read_bytes()


def page(site: str, nonce: str, error: str | None = None, next_path: str = "/") -> bytes:
    text = TEXT[site]
    error_html = (
        f'<p id="gate-password-error" class="error" role="alert">{html.escape(ERRORS[error])}</p>' if error else
        '<p id="gate-password-error" class="error" role="alert" hidden></p>'
    )
    invalid = ' aria-invalid="true" aria-describedby="gate-password-error"' if error else ""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>{html.escape(text["title"])}</title>
<link rel="icon" href="{PREFIX}/icon.svg" type="image/svg+xml">
<style nonce="{nonce}">
@font-face {{ font-family: Inter; font-style: normal; font-weight: 100 900; font-display: swap;
  src: url("{PREFIX}/inter-latin.woff2") format("woff2"); }}
/* SPOT's light theme (the frontend's src/styles/globals.css): background, foreground, primary, input, ring, radius */
:root {{ --background: #ffffff; --foreground: #020817; --primary: #2a3b51; --primary-foreground: #f8fafc;
  --input: #e2e8f0; --ring: #020817; --destructive: #ef4444; --radius: 0.5rem; }}
* {{ box-sizing: border-box; }}
html, body {{ height: 100%; margin: 0; }}
body {{ display: flex; flex-direction: column; background: var(--background); color: var(--foreground);
  font-family: Inter, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; -webkit-font-smoothing: antialiased; }}
/* the front door's layout of the page: one narrow column in the middle, the mark above the form */
main {{ margin: 0 auto; display: flex; width: 100%; max-width: 20rem; flex: 1; flex-direction: column; align-items: center;
  justify-content: center; gap: 2rem; padding: 2.5rem 1rem; }}
.logo svg {{ display: block; width: 80px; height: auto; }}
.sr-only {{ position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0,0,0,0);
  white-space: nowrap; border: 0; }}
form {{ display: flex; width: 100%; flex-direction: column; gap: 1rem; }}
.field {{ display: flex; flex-direction: column; gap: 0.375rem; }}
label {{ font-size: 0.875rem; line-height: 1; font-weight: 500; }}
input {{ width: 100%; height: 2.25rem; border: 1px solid var(--input); border-radius: calc(var(--radius) - 2px);
  background: var(--background); color: inherit; padding: 0.25rem 0.625rem; font: inherit; font-size: 0.875rem; outline: none;
  transition: box-shadow .15s, border-color .15s; }}
input:focus-visible {{ border-color: var(--ring); box-shadow: 0 0 0 3px rgba(2, 8, 23, .2); }}
input[aria-invalid="true"] {{ border-color: var(--destructive); box-shadow: 0 0 0 3px rgba(239, 68, 68, .2); }}
.error {{ margin: 0; font-size: 0.875rem; color: var(--destructive); }}
button {{ display: inline-flex; align-items: center; justify-content: center; height: 2.25rem; padding: 0 1rem; width: 100%;
  border: 0; border-radius: calc(var(--radius) - 2px); background: var(--primary); color: var(--primary-foreground);
  font: inherit; font-size: 0.875rem; font-weight: 500; cursor: pointer; transition: background-color .15s; }}
button:hover {{ background: rgba(42, 59, 81, .9); }}
button:focus-visible {{ outline: none; box-shadow: 0 0 0 3px rgba(2, 8, 23, .2); }}
button:disabled {{ opacity: .5; pointer-events: none; }}
</style>
</head>
<body>
<main id="main-content">
<span class="logo" aria-hidden="true">{LOGO[site]}</span>
<h1 class="sr-only">{html.escape(text["title"])}</h1>
<form id="gate" method="post" action="{PREFIX}/login" novalidate>
<input type="hidden" name="next" value="{html.escape(next_path)}">
<div class="field">
<label for="gate-password">Password</label>
<input id="gate-password" name="password" type="password" autocomplete="current-password" autofocus required{invalid}>
{error_html}
</div>
<button type="submit">{html.escape(text["submit"])}</button>
</form>
</main>
<script nonce="{nonce}">
(() => {{
  const form = document.getElementById("gate"), input = document.getElementById("gate-password");
  const error = document.getElementById("gate-password-error"), button = form.querySelector("button");
  const label = button.textContent;
  const messages = {json.dumps(ERRORS)};
  function show(kind) {{
    error.textContent = messages[kind]; error.hidden = false;
    input.setAttribute("aria-invalid", "true"); input.setAttribute("aria-describedby", "gate-password-error");
  }}
  form.addEventListener("submit", async (event) => {{
    event.preventDefault();
    if (!input.value) {{ show("wrong"); return; }}
    error.hidden = true; input.removeAttribute("aria-invalid"); input.removeAttribute("aria-describedby");
    button.disabled = true; button.textContent = "Checking\\u2026";
    const status = await fetch("{PREFIX}/login", {{
      method: "POST", headers: {{ "Content-Type": "application/json" }}, credentials: "same-origin",
      body: JSON.stringify({{ password: input.value }}),
    }}).then((response) => response.status, () => 0);
    if (status === 200) {{ window.location.reload(); return; }}
    show(status === 401 ? "wrong" : status === 429 ? "limited" : "failed");
    button.disabled = false; button.textContent = label;
  }});
}})();
</script>
</body>
</html>
""".encode()


def csp(nonce: str) -> str:
    return (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; font-src 'self'; img-src 'self'; "
            "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")


def safe_next(value: str | None) -> str:
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value or PREFIX in value.split("?")[0]:
        return "/"
    return value


class Handler(BaseHTTPRequestHandler):
    server_version = "spot-gate"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # one short line per request; never a header or a body
        if os.environ.get("GATE_LOG", "on") != "off":
            super().log_message(fmt, *args)

    # -- helpers --
    def site(self) -> str | None:
        site = (self.headers.get("X-Gate-Site") or "").strip()
        return site if site in SITES else None

    def client(self) -> str:
        return (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip() or self.client_address[0]

    def cookie(self) -> str | None:
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE:
                return value
        return None

    def send(self, status: int, body: bytes = b"", ctype: str = "application/json", headers: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, status: int, payload: dict, headers: dict | None = None):
        self.send(status, json.dumps(payload).encode(), headers=headers)

    def send_page(self, site: str, error: str | None = None, next_path: str = "/", status: int = 401):
        nonce = secrets.token_urlsafe(16)
        self.send(status, page(site, nonce, error, next_path), "text/html; charset=utf-8",
                  {"Content-Security-Policy": csp(nonce), "X-Frame-Options": "DENY",
                   "Referrer-Policy": "strict-origin-when-cross-origin"})

    # -- routes --
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/healthz":
            return self.send_json(200, {"ok": True})
        if path == f"{PREFIX}/inter-latin.woff2":
            return self.send(200, FONT, "font/woff2", {"Cache-Control": "public, max-age=604800"})
        if path in (f"{PREFIX}/icon.svg", "/favicon.ico"):
            return self.send(200, ICON[self.site() or "spot"], "image/svg+xml", {"Cache-Control": "public, max-age=604800"})
        if path == "/check":
            # forward_auth asks with GET; a body it may still carry is never read, so the connection is not reused
            if self.headers.get("Content-Length") not in (None, "0") or self.headers.get("Transfer-Encoding"):
                self.close_connection = True
            return self.check()
        return self.send_json(404, {"error": "Not found"})

    def check(self):
        """Caddy's forward_auth: 200 lets the request through, any other answer goes to the visitor as it is."""
        site = self.site()
        stored = load_secrets()
        if site is None or not stored.get("secret") or not stored.get(site):
            return self.send_json(503, {"error": "The password page is not set up"})
        if valid_cookie(self.cookie(), site, stored["secret"], stored[site]):
            return self.send(200)
        method = (self.headers.get("X-Forwarded-Method") or "GET").upper()
        uri = self.headers.get("X-Forwarded-Uri") or "/"
        if is_page_view(method, uri, self.headers.get("Sec-Fetch-Mode") or ""):
            return self.send_page(site, next_path=safe_next(uri))
        return self.send_json(401, {"error": "Password required"})

    def do_POST(self):
        if self.path.split("?", 1)[0] != f"{PREFIX}/login":
            return self.send_json(404, {"error": "Not found"})
        site = self.site()
        stored = load_secrets()
        if site is None or not stored.get("secret") or not stored.get(site):
            return self.send_json(503, {"error": "The password page is not set up"})
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        as_form = ctype == "application/x-www-form-urlencoded"
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            return self.send_json(413, {"error": "Too large"})
        raw = self.rfile.read(length) if length else b""

        allowed, retry_after = attempt_allowed(site, self.client())
        if not allowed:
            if as_form:
                return self.send_page(site, "limited", status=429)
            return self.send_json(429, {"error": "Too many attempts"}, {"Retry-After": str(retry_after)})

        password, next_path = None, "/"
        try:
            if as_form:
                fields = urllib.parse.parse_qs(raw.decode("utf-8"), max_num_fields=4)
                password = (fields.get("password") or [None])[0]
                next_path = safe_next((fields.get("next") or ["/"])[0])
            else:
                body = json.loads(raw or b"null")
                password = body.get("password") if isinstance(body, dict) else None
        except (ValueError, UnicodeDecodeError):
            password = None
        if (not isinstance(password, str) or not password or len(password) > MAX_PASSWORD_LENGTH
                or not verify_password(password, stored[site])):
            if as_form:
                return self.send_page(site, "wrong", next_path)
            return self.send_json(401, {"error": "Wrong password"})

        cookie = (f"{COOKIE}={make_cookie(site, stored['secret'], stored[site])}; Max-Age={COOKIE_MAX_AGE}; Path=/; "
                  "HttpOnly; Secure; SameSite=Lax")
        if as_form:
            return self.send(303, b"", "text/plain", {"Set-Cookie": cookie, "Location": next_path})
        return self.send_json(200, {"ok": True}, {"Set-Cookie": cookie})


def main():
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    print(f"[spot-gate] listening on {PORT}; secrets file {'found' if load_secrets() else 'MISSING'}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
