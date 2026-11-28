"""Browser smoke run: the real frontend in headless Chromium against the local stack.

    python3 -m e2e browser [--keep] [--headed]

Starts the frontend checkout (`LODESTAR_FRONTEND`) with `next dev` in the frontend's Node image
(host network, 127.0.0.1:5814), signs in with the test sign-in (only in development with
`SPOT_TEST_SIGN_IN=1`, `src/lib/testSignIn.ts`), and drives Chromium through a few searches on
the chat path, checking what the user sees: the area picker, the dots on the map, the result
count and the 500-row warning, the Google link of a result, the layer kept while zooming within
a step, and a follow-up turn.

Nothing leaves the machine except the hub calls of the chat: Nominatim is answered from the
recorded geocode cache (a name not recorded fails the step), every other outside request (base
map, Matomo, Street View) is blocked. The services need a service token (FE1, session 19): the frontend makes its own service token from SERVICE_TOKEN_SECRET (the stack's),
so no proxy stands between it and the services any more.

Needs Python Playwright with its Chromium (`pip install playwright` and `playwright install
chromium`, or `uv run --with playwright`). Writes screenshots and `browser.json` under
`$LODESTAR_WORK/e2e/browser/<run id>/`. Exit code 0 when every check passed, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import net
from .config import Settings, load_settings
from .geocode import GeocodeCache, GeocodeCacheMiss

FRONTEND_PORT = 5814
CONTAINER = "spot-lodestar-frontend"
NOMINATIM = "https://nominatim.invalid/search"
# The frontend's server asks Nominatim since FE22 (/api/areas): a stand-in on this port answers
# from the geocode cache, as the browser route does for a browser that would still ask.
NOMINATIM_PORT = 5819
LOCAL_NOMINATIM = f"http://127.0.0.1:{NOMINATIM_PORT}/search"
FRONTEND = f"http://127.0.0.1:{FRONTEND_PORT}"


# --- the frontend container ---------------------------------------------------------------------

def frontend_env(settings: Settings) -> dict[str, str]:
    return {
        "NODE_ENV": "development",
        "SPOT_TEST_SIGN_IN": "1",
        "NEXTAUTH_SECRET": "browser-smoke-only",
        "NEXTAUTH_URL": FRONTEND,
        "APP_SALT": "browser-smoke-only",
        "NLP_API": settings.nlp,
        "NLP_MODEL": settings.nlp_model,
        "SPOT_CHAT_API": settings.chat,
        "SPOT_CHAT_API_KEY": settings.chat_key,
        "SPOT_TAG_SEARCH_URL": f"{settings.tagsearch}/search_osm_tag_v2",
        "OSM_API": settings.query,
        "SERVICE_TOKEN_SECRET": net.service_secret(),
        "MONGODB_URI": "mongodb://127.0.0.1:27018",
        "MONGODB_DBNAME": "spot_frontend_smoke",
        "ENVIRONMENT": "development",
        "NEXT_PUBLIC_API_BASE_URL": FRONTEND,
        "NEXT_PUBLIC_SITE_URL": FRONTEND,
        "NEXT_PUBLIC_ENVIRONMENT": "development",
        "NEXT_PUBLIC_NOMINATIM_API": NOMINATIM,
        "NOMINATIM_API": LOCAL_NOMINATIM,
        "NEXT_PUBLIC_PMTILES_URL": "https://basemap.invalid/basemap.pmtiles",
        "NEXT_PUBLIC_MATOMO_URL": "https://matomo.invalid/matomo.php",
        "NEXT_PUBLIC_MATOMO_SITE_ID": "0",
        "NEXT_PUBLIC_TAG_INFO_API": "https://taginfo.invalid/api/4",
        "NEXT_TELEMETRY_DISABLED": "1",
    }


def start_frontend(settings: Settings, log_path: Path) -> subprocess.Popen:
    work = settings.work / "node"
    work.mkdir(parents=True, exist_ok=True)
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
    env_args = [arg for key, value in frontend_env(settings).items() for arg in ("-e", f"{key}={value}")]
    uid = f"{subprocess.check_output(['id', '-u']).decode().strip()}:{subprocess.check_output(['id', '-g']).decode().strip()}"
    script = ("mkdir -p /cache/bin /cache/home && corepack enable --install-directory /cache/bin && "
              "export PATH=/cache/bin:$PATH && pnpm install --frozen-lockfile >/dev/null && "
              f"pnpm dev -p {FRONTEND_PORT} -H 127.0.0.1")
    args = ["docker", "run", "--rm", "--name", CONTAINER, "--network", "host", "--user", uid,
            "-e", "HOME=/cache/home", "-e", "COREPACK_HOME=/cache/corepack",
            "-e", "npm_config_store_dir=/cache/pnpm-store", "-e", "COREPACK_ENABLE_DOWNLOAD_PROMPT=0",
            *env_args, "-v", f"{work}:/cache", "-v", f"{settings.frontend}:/src", "-w", "/src",
            settings.node_image, "bash", "-c", script]
    log = log_path.open("w")
    return subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)


def wait_for(url: str, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                if response.status < 500:
                    return True
        except urllib.error.HTTPError as error:
            if error.code < 500:
                return True
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(2)
    return False


def stop_frontend(process: subprocess.Popen | None) -> None:
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
    if process is not None:
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()


# --- the checks ---------------------------------------------------------------------------------

@dataclass
class Report:
    folder: Path
    checks: list[dict] = field(default_factory=list)

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"check": name, "ok": bool(ok), "detail": detail})
        print(f"  {'ok  ' if ok else 'FAIL'} {name}{': ' + detail if detail else ''}", flush=True)
        return bool(ok)

    @property
    def passed(self) -> bool:
        return all(c["ok"] for c in self.checks)


def nominatim_answer(cache: GeocodeCache, url: str) -> tuple[int, str]:
    """Nominatim's recorded answer for the frontend's request, from the geocode cache."""
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("q", [""])[0]
    try:
        return 200, json.dumps(cache.results(q))
    except GeocodeCacheMiss:
        return 404, json.dumps({"error": f"'{q}' is not in the geocode cache"})


def launch_chromium(p, headless: bool):
    """Playwright's own Chromium, else `LODESTAR_CHROMIUM`, else the newest Chromium another
    Playwright version installed under ~/.cache/ms-playwright."""
    import os

    from playwright.sync_api import Error

    explicit = os.getenv("LODESTAR_CHROMIUM")
    if explicit:
        return p.chromium.launch(headless=headless, executable_path=explicit)
    try:
        return p.chromium.launch(headless=headless)
    except Error:
        found = sorted(Path.home().glob(".cache/ms-playwright/chromium-*/chrome-linux64/chrome"),
                       key=lambda path: int(path.parts[-3].split("-")[-1]), reverse=True)
        if not found:
            raise
        return p.chromium.launch(headless=headless, executable_path=str(found[0]))


MONGO_CONTAINER = "spot-lodestar-mongo"
SMOKE_DB = "spot_frontend_smoke"


def mongo_eval(script: str) -> str | None:
    """Runs a mongosh line on the smoke run's frontend database (the stack's Mongo), or None."""
    try:
        done = subprocess.run(["docker", "exec", MONGO_CONTAINER, "mongosh", "--quiet", "--port", "27018",
                               SMOKE_DB, "--eval", script], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def serve_nominatim(cache: GeocodeCache, asked: list[str]):
    """The Nominatim stand-in for the frontend's server, on 127.0.0.1 only; returns the server."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Answer(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 (the standard library's name)
            url = f"http://127.0.0.1:{NOMINATIM_PORT}{self.path}"
            asked.append(url)
            status, body = nominatim_answer(cache, url)
            data = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", NOMINATIM_PORT), Answer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def run(settings: Settings, folder: Path, headed: bool = False) -> Report:
    from playwright.sync_api import sync_playwright  # optional dependency of this command only

    from . import browser_steps

    report = Report(folder)
    cache = GeocodeCache(settings.geocode_dir)
    # The test user answers the storing question afresh in every run (decision I).
    mongo_eval("db.consents.deleteMany({}); db.flag_reports.deleteMany({}); db.feedback.deleteMany({}); db.signals.deleteMany({})")
    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    with sync_playwright() as p:
        browser = launch_chromium(p, headless=not headed)
        context = browser.new_context(viewport={"width": 1400, "height": 900}, locale="en-US")
        asked: list[str] = []
        nominatim = serve_nominatim(cache, asked)

        def route(route_, request):
            url = request.url
            if url.startswith(FRONTEND) or url.startswith("data:") or url.startswith("blob:"):
                return route_.continue_()
            if url.startswith(NOMINATIM):
                asked.append(url)
                status, body = nominatim_answer(cache, url)
                return route_.fulfill(status=status, body=body, content_type="application/json",
                                      headers={"Access-Control-Allow-Origin": "*"})
            return route_.abort()

        context.route("**/*", route)
        page = context.new_page()
        page.set_default_timeout(120_000)
        try:
            browser_steps.run_all(page, context, report, asked)
        except Exception as error:  # a step that broke: keep the evidence
            report.check("steps ran to the end", False, f"{type(error).__name__}: {error}")
            page.screenshot(path=str(folder / "error.png"), full_page=True)
        browser.close()
        nominatim.shutdown()
        nominatim.server_close()
    # The user declined: this run's request records hold no text, and say so.
    counts = mongo_eval(
        f"const s = {{date: {{$gte: ISODate('{started}')}}}};"
        "print(JSON.stringify([db.requests.countDocuments(s),"
        " db.requests.countDocuments({...s, prompt: {$exists: true}}),"
        " db.requests.countDocuments({...s, consent: false})]))")
    try:
        total, with_text, declined = json.loads((counts or "").splitlines()[-1])
    except (ValueError, IndexError):
        total = with_text = declined = None
    report.check("records without text after a decline (decision I)",
                 bool(total) and with_text == 0 and declined == total,
                 f"{total} records, {with_text} with text, {declined} marked consent false")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m e2e browser", description=__doc__.split("\n\n")[0])
    parser.add_argument("--keep", action="store_true", help="leave the frontend container running")
    parser.add_argument("--headed", action="store_true", help="show the browser")
    parser.add_argument("--no-start", action="store_true", help="use a frontend already on :5814")
    args = parser.parse_args(argv)

    settings = load_settings()
    run_id = datetime.now(timezone.utc).strftime("browser-%Y%m%dT%H%M%SZ")
    folder = settings.work / "e2e" / "browser" / run_id
    folder.mkdir(parents=True, exist_ok=True)

    process = None
    try:
        if not args.no_start:
            print(f"starting the frontend on {FRONTEND} (log: {folder / 'frontend.log'})", flush=True)
            process = start_frontend(settings, folder / "frontend.log")
        if not wait_for(f"{FRONTEND}/api/auth/csrf", 600):
            print("the frontend did not come up", file=sys.stderr)
            return 1
        report = run(settings, folder, headed=args.headed)
    finally:
        if not args.keep and not args.no_start:
            stop_frontend(process)

    (folder / "browser.json").write_text(json.dumps(
        {"run": run_id, "passed": report.passed, "checks": report.checks}, indent=1, ensure_ascii=False))
    print(f"{sum(c['ok'] for c in report.checks)} of {len(report.checks)} checks passed; {folder}")
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
