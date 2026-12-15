"""The frontend's own chat code, run with Node from the frontend checkout (e2e/node/bridge.mjs).

The chat path's names-to-tags conversion (`chatQueryToSpotQuery`), the follow-up query
(`syncChatQuery`) and the merge of a turn into the current search (`mergeChatTurn`) are not
re-implemented here: one Node process imports the frontend's TypeScript files unchanged and
answers one JSON line per request. By default Node runs in the image the frontend pins
(`.nvmrc`), with the frontend checkout mounted read-only and the host network, so its tag
search calls reach the local stack.
"""

from __future__ import annotations

import itertools
import json
import os
import selectors
import subprocess
import time
from pathlib import Path

from . import net
from .config import E2E_DIR, Settings

NODE_DIR = E2E_DIR / "node"
_BRIDGES = itertools.count()   # several bridges in one process (the conversation suite) need distinct container names


class BridgeError(Exception):
    """The Node process died, hung or answered out of order: a harness problem."""


class FrontendBridge:
    def __init__(self, settings: Settings, log_file: Path | None = None, timeout: float | None = None,
                 extra_env: dict | None = None):
        self.settings = settings
        # settings of this bridge only (the monitor's token): never put into this process's environment,
        # where a later child process (the nightly run) would inherit them
        self.extra_env = dict(extra_env or {})
        self.timeout = timeout or settings.hop_timeout
        self.log_file = log_file
        self.process: subprocess.Popen | None = None
        self.info: dict = {}
        self._ids = itertools.count(1)
        self._buffer = b""

    def command(self) -> list[str]:
        env = {"SERVICE_TOKEN_SECRET": net.service_secret(), "FRONTEND_ROOT": "/frontend" if self.settings.node == "docker" else str(self.settings.frontend),
               "SPOT_TAG_SEARCH_URL": f"{self.settings.tagsearch}/search_osm_tag_v2"}
        if os.getenv("BRIDGE_AUTHORIZATION"):   # the monitor: a read-only token instead of the secret
            env["BRIDGE_AUTHORIZATION"] = os.environ["BRIDGE_AUTHORIZATION"]
            env["BRIDGE_MIN_GAP_MS"] = os.getenv("BRIDGE_MIN_GAP_MS", "1000")
        env.update(self.extra_env)
        if self.settings.node == "docker":
            args = ["docker", "run", "--rm", "-i", "--network", "host", "--name",
                    f"spot-lodestar-frontend-code-{os.getpid()}-{next(_BRIDGES)}", "--user", f"{os.getuid()}:{os.getgid()}"]
            for key in env:   # the values go through the process environment, not the command line (ps, inspect)
                args += ["-e", key]
            args += ["-v", f"{self.settings.frontend}:/frontend:ro", "-v", f"{NODE_DIR}:/bridge:ro",
                     self.settings.node_image, "node", "--import", "/bridge/register.mjs", "/bridge/bridge.mjs"]
            self._env = env
            return args
        self._env = env
        return [self.settings.node, "--import", str(NODE_DIR / "register.mjs"), str(NODE_DIR / "bridge.mjs")]

    def start(self) -> dict:
        if not (Path(self.settings.frontend) / "src" / "lib" / "chatQuery.server.ts").exists():
            raise BridgeError(f"no frontend checkout with src/lib/chatQuery.server.ts at {self.settings.frontend}")
        command = self.command()
        env = {**os.environ, **getattr(self, "_env", {})}
        stderr = open(self.log_file, "ab") if self.log_file else subprocess.DEVNULL
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=stderr, env=env)
        self._selector = selectors.DefaultSelector()
        self._selector.register(self.process.stdout, selectors.EVENT_READ)
        ready = self._read(timeout=120)  # the first start may pull the image
        if not ready.get("ok"):
            raise BridgeError(f"the frontend code did not load: {ready}")
        self.info = ready["result"]
        return self.info

    def _read(self, timeout: float) -> dict:
        deadline = time.monotonic() + timeout
        while b"\n" not in self._buffer:
            left = deadline - time.monotonic()
            if left <= 0 or not self._selector.select(left):
                raise BridgeError(f"no answer from the frontend code within {timeout:.0f} s")
            chunk = os.read(self.process.stdout.fileno(), 65536)
            if not chunk:
                raise BridgeError(f"the frontend code exited (code {self.process.poll()}); see {self.log_file}")
            self._buffer += chunk
        line, self._buffer = self._buffer.split(b"\n", 1)
        return json.loads(line)

    def request(self, op: str, request_id: str | None = None, **payload) -> tuple[dict, float]:
        """(answer, seconds). The answer has "ok", "result" or "error", and "fetches"."""
        if self.process is None or self.process.poll() is not None:
            raise BridgeError("the frontend code is not running")
        message_id = next(self._ids)
        start = time.monotonic()
        self.process.stdin.write(json.dumps({"id": message_id, "op": op, "requestId": request_id,
                                             **payload}).encode() + b"\n")
        self.process.stdin.flush()
        deadline = start + self.timeout
        answer = self._read(self.timeout)
        # A late answer to an earlier request that timed out: drop it and keep reading, so one
        # slow request does not shift every later answer by one.
        while isinstance(answer.get("id"), int) and answer["id"] < message_id:
            answer = self._read(max(deadline - time.monotonic(), 0.001))
        if answer.get("id") != message_id:
            raise BridgeError(f"answer {answer.get('id')} for request {message_id}")
        return answer, time.monotonic() - start

    def close(self) -> None:
        if self.process is None:
            return
        try:
            self.process.stdin.close()
            self.process.wait(timeout=10)
        except Exception:
            self.process.kill()
        self.process = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.close()
