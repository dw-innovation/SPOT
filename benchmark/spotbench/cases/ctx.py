"""What the cases reach: the local stack's services and database, the pinned extracts, the NLP with
the stand-in hub, the frontend's code through the Node bridge, and the sibling checkouts.

Everything is looked up when a case first asks for it and kept for the next one; `missing(need)`
tells a case's runner why something is not there, so the case is skipped instead of failed.

    stack     the four services answer their health checks (e2e/stack.sh up)
    db        the stack's PostGIS answers
    es        the stack's Elasticsearch answers
    pbf       the pinned extracts are in LODESTAR_WORK/osm/download (and uv for pyosmium)
    nlp-fake  a second NLP from the stack's image, on BENCH_NLP_PORT (5816), answered by the
              stand-in hub (spotbench/fakehub.py) on BENCH_FAKE_HUB_PORT (5817); BENCH_NLP_IMAGE
              picks another image (an older build, to see a case fail before its fix; such an image
              may need BENCH_NLP_PROMPT_FILE=/app/data/prompt.txt)
    node      the frontend's own code through e2e/node/bridge.mjs (Docker, the frontend checkout)
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from e2e import net
from e2e.config import load_settings

from ..config import REPO, BenchSettings

DB_CONTAINER = "spot-lodestar-db"
MONGO_CONTAINER = "spot-lodestar-mongo"
BENCH_NLP_CONTAINER = "spot-lodestar-bench-nlp"
ES_URL = os.getenv("LODESTAR_ES_URL", "http://127.0.0.1:9202")
ES_AUTH = {"Authorization": "Basic " + __import__("base64").b64encode(
    f"elastic:{os.getenv('LODESTAR_ES_PASSWORD', 'lodestar-local-only')}".encode()).decode()}
EXTRACTS = ("koeln-regbez-261125.osm.pbf", "macedonia-261125.osm.pbf")
OSMIUM = ["uv", "run", "--no-project", "--python", "3.13", "--with", "osmium==4.3.2", "python", "-I"]


def _quiet(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


class Ctx:
    def __init__(self, settings: BenchSettings | None = None, log=None):
        self.settings = settings or BenchSettings()
        self.e2e = load_settings()
        self.log = log or (lambda text: print(f"[bench] {text}", file=sys.stderr, flush=True))
        self.cache: dict = {}
        self._missing: dict[str, str | None] = {}
        self._token = None
        self._bridge = None
        self._hub = None
        self._nlp_started = False

    # -- what is there --------------------------------------------------------------------------
    def missing(self, need: str) -> str | None:
        if need not in self._missing:
            self._missing[need] = getattr(self, f"_probe_{need.replace('-', '_')}")()
        return self._missing[need]

    def _probe_stack(self) -> str | None:
        for name, url in (("tag search", f"{self.e2e.tagsearch}/health"), ("query API", f"{self.e2e.query}/health"),
                          ("NLP", f"{self.e2e.nlp}/health"), ("chat", f"{self.e2e.chat}/health")):
            if net.call("GET", url, timeout=5).status != 200:
                return f"no stack: the {name} does not answer ({url}; ./bench stack up, or ./bench offline --stack)"
        return None

    def _probe_db(self) -> str | None:
        done = _quiet(["docker", "exec", DB_CONTAINER, "pg_isready", "-h", "127.0.0.1", "-p", "55433"])
        return None if done.returncode == 0 else "no stack database (spot-lodestar-db; ./bench stack up)"

    def _probe_es(self) -> str | None:
        return None if net.call("GET", ES_URL, headers=ES_AUTH, timeout=5).status == 200 else f"no Elasticsearch at {ES_URL}"

    def _probe_pbf(self) -> str | None:
        folder = self.settings.work / "osm" / "download"
        absent = [name for name in EXTRACTS if not (folder / name).exists()]
        if absent:
            return f"the pinned extracts are not in {folder} ({', '.join(absent)})"
        return None if shutil.which("uv") else "no uv (it runs pyosmium for the extracts)"

    def _probe_nlp_fake(self) -> str | None:
        if self.missing("stack"):
            return self.missing("stack")
        try:
            self.start_bench_nlp()
        except RuntimeError as error:
            return str(error)
        return None

    def _probe_node(self) -> str | None:
        frontend = Path(self.e2e.frontend)
        if not (frontend / "src" / "lib" / "chatQuery.server.ts").exists():
            return f"no frontend checkout at {frontend}"
        if not (frontend / "node_modules" / "typescript").exists():
            return f"the frontend checkout has no node_modules (pnpm install) at {frontend}"
        try:
            self.bridge()
        except Exception as error:  # noqa: BLE001 - any start failure means: not available here
            return f"the frontend code does not start: {error}"
        return None

    # -- the database ---------------------------------------------------------------------------
    @property
    def db(self) -> str:
        if "db_name" not in self.cache:
            out = _quiet(["docker", "inspect", "-f", "{{json .Config.Env}}", "spot-lodestar-osmquery"])
            env = dict(i.split("=", 1) for i in json.loads(out.stdout) if "=" in i) if out.returncode == 0 else {}
            self.cache["db_name"] = env.get("DATABASE_NAME") or "osm_full"
        return self.cache["db_name"]

    def sql(self, query: str, db: str | None = None) -> list[dict]:
        """Rows of a SELECT as dicts (through psql in the database container, as stack.sh does)."""
        wrapped = f"SELECT coalesce(json_agg(bench_rows), '[]'::json) FROM ({query}) bench_rows"
        done = _quiet(["docker", "exec", "-i", DB_CONTAINER, "psql", "-h", "127.0.0.1", "-p", "55433", "-U",
                       "postgres", "-d", db or self.db, "-v", "ON_ERROR_STOP=1", "-tAq", "-c", wrapped], timeout=300)
        if done.returncode != 0:
            raise RuntimeError(f"psql: {done.stderr.strip()[:300]}")
        return json.loads(done.stdout or "[]")

    def databases(self) -> list[str]:
        rows = self.sql("SELECT datname FROM pg_database WHERE datname LIKE 'osm_%' ORDER BY 1", db="postgres")
        return [r["datname"] for r in rows]

    # -- the services ---------------------------------------------------------------------------
    def token(self) -> str:
        if self._token is None:
            self._token = net.jwt_token(self.e2e.jwt_secret, "bench")
        return self._token

    def query(self, path: str, body, auth: bool = True, method: str = "POST", timeout: float = 60) -> net.Response:
        headers = {"Authorization": f"Bearer {self.token()}"} if auth else {}
        return net.call(method, f"{self.e2e.query}{path}", body, headers, timeout=timeout, auth=False)

    def run(self, imr: dict, timeout: float = 60) -> dict:
        """A query the API must run: its answer, with `ids` (OSM ids per set) added."""
        response = self.query("/run-spot-query", imr, timeout=timeout)
        if response.status != 200 or not isinstance(response.body, dict):
            message = response.body.get("message") if isinstance(response.body, dict) else response.error
            raise AssertionError(f"run answered {response.status}: {message}")
        ids: dict[str, set] = {}
        for feature in response.body["results"]["features"]:
            props = feature["properties"]
            ids.setdefault(props["set_name"], set()).update(props.get("osm_ids") or [])
        response.body["ids"] = ids
        return response.body

    def tag(self, path: str, timeout: float = 30, **params) -> net.Response:
        from urllib.parse import urlencode
        return net.call("GET", f"{self.e2e.tagsearch}{path}?{urlencode(params)}", timeout=timeout)

    def es(self, path: str, body=None, method: str | None = None) -> net.Response:
        return net.call(method or ("POST" if body is not None else "GET"), f"{ES_URL}{path}", body, ES_AUTH, timeout=60)

    def chat(self, path: str, body, key: str | None = "default", method: str = "POST") -> net.Response:
        headers = {} if key is None else {"X-API-Key": self.e2e.chat_key if key == "default" else key}
        # a call with no key or a wrong one is sent unsigned (what the chat answers to nobody);
        # with the right one the service token goes along (the chat takes either)
        return net.call(method, f"{self.e2e.chat}{path}", body, headers, timeout=30, auth=key == "default")

    def mongo(self, script: str):
        done = _quiet(["docker", "exec", MONGO_CONTAINER, "mongosh", "--quiet", "--port", "27018",
                       "KID2OverpassQueries", "--eval", script], timeout=60)
        if done.returncode != 0:
            raise RuntimeError(f"mongosh: {done.stderr.strip()[:300]}")
        return json.loads(done.stdout.strip() or "null")

    # -- the NLP with the stand-in hub ----------------------------------------------------------
    @property
    def nlp_url(self) -> str:
        return f"http://127.0.0.1:{os.getenv('BENCH_NLP_PORT', '5816')}"

    @property
    def nlp_image(self) -> str:
        return os.getenv("BENCH_NLP_IMAGE", "spot-lodestar-nlp")

    def start_bench_nlp(self) -> None:
        if self._nlp_started:
            return
        from ..fakehub import FakeHub
        if _quiet(["docker", "image", "inspect", self.nlp_image]).returncode != 0:
            raise RuntimeError(f"no image {self.nlp_image} (./bench stack up builds it)")
        self._hub = FakeHub(port=int(os.getenv("BENCH_FAKE_HUB_PORT", "5817"))).start()
        _quiet(["docker", "rm", "-f", BENCH_NLP_CONTAINER])
        port = self.nlp_url.rsplit(":", 1)[1]
        env = {"LLMHUB_ENDPOINT": self._hub.url, "LLMHUB_KEY": "bench-stand-in", "LLMHUB_MODEL": "bench-stand-in",
               "SEARCH_ENDPOINT": f"{self.e2e.tagsearch}/search_osm_tag_v2",
               "COLOR_BUNDLE_SEARCH": f"{self.e2e.tagsearch}/color_mapping",
               "MONGO_URI": "mongodb://127.0.0.1:27018/", "MONGO_DB_NAME": "KID2OverpassQueries",
               "MONGO_COLLECTION_NAME": "benchRequests", "MAX_RETRIES": "2", "LOG_FILE": "",
               "SERVICE_TOKEN_SECRET": net.service_secret()}
        if os.getenv("BENCH_NLP_PROMPT_FILE"):   # an older image that does not find its prompt by itself (NLP19)
            env["PROMPT_FILE"] = os.environ["BENCH_NLP_PROMPT_FILE"]
        cmd = ["docker", "run", "-d", "--rm", "--name", BENCH_NLP_CONTAINER, "--network", "host"]
        for key, value in env.items():
            cmd += ["-e", f"{key}={value}"]
        cmd += [self.nlp_image, "sh", "-c", f"exec uvicorn main:app --port {port} --host 127.0.0.1"]
        done = _quiet(cmd)
        if done.returncode != 0:
            self._hub.stop()
            raise RuntimeError(f"the bench NLP did not start: {done.stderr.strip()[:200]}")
        self._nlp_started = True
        for _ in range(90):
            # /docs for an older image that has no /health
            if any(net.call("GET", f"{self.nlp_url}{path}", timeout=3).status == 200 for path in ("/health", "/docs")):
                self.log(f"the NLP ({self.nlp_image}) answers on {self.nlp_url} with the stand-in hub")
                return
            time.sleep(1)
        logs = _quiet(["docker", "logs", "--tail", "5", BENCH_NLP_CONTAINER]).stderr.strip()[-300:]
        raise RuntimeError(f"the bench NLP did not answer within 90 s: {logs}")

    def nlp_ask(self, sentence: str, answer, headers: dict | None = None, model: str = "llmhub") -> net.Response:
        """Asks the bench NLP one sentence; the stand-in hub answers `answer` (text, or FakeHub.FAIL)."""
        self.start_bench_nlp()
        self._hub.set(sentence, answer)
        body = {"sentence": sentence, "model": model, "username": "bench", "environment": "production"}
        return net.call("POST", f"{self.nlp_url}/transform-sentence-to-imr", body, headers or {}, timeout=120)

    def hub_saw(self, sentence: str) -> list[str]:
        return self._hub.sent_for(sentence) if self._hub else []

    @property
    def fail_answer(self):
        from ..fakehub import FakeHub
        return FakeHub.FAIL

    # -- the frontend's code --------------------------------------------------------------------
    def bridge(self):
        if self._bridge is None:
            from e2e.frontend import FrontendBridge
            folder = self.settings.work / "bench" / "_cases"
            folder.mkdir(parents=True, exist_ok=True)
            bridge = FrontendBridge(self.e2e, log_file=folder / "node.log", timeout=120)
            bridge.start()
            self._bridge = bridge
        return self._bridge

    def frontend(self, op: str, **payload):
        """One request to the frontend's code: (ok, result or error text)."""
        answer, _ = self.bridge().request(op, **payload)
        return (True, answer["result"]) if answer.get("ok") else (False, answer.get("error"))

    # -- the extracts ---------------------------------------------------------------------------
    def pbf(self, ids: dict[str, list[int]]) -> dict:
        files = [str(self.settings.work / "osm" / "download" / name) for name in EXTRACTS]
        done = subprocess.run(OSMIUM + [str(REPO / "spotbench" / "pbf_sample.py")], input=json.dumps(
            {"files": files, "ids": ids}), capture_output=True, text=True, timeout=900)
        if done.returncode != 0:
            raise RuntimeError(f"reading the extracts failed: {done.stderr.strip()[-300:]}")
        return json.loads(done.stdout)

    # -- the end --------------------------------------------------------------------------------
    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close()
            self._bridge = None
        if self._nlp_started:
            _quiet(["docker", "rm", "-f", BENCH_NLP_CONTAINER])
            self._nlp_started = False
        if self._hub is not None:
            self._hub.stop()
            self._hub = None
