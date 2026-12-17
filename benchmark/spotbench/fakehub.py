"""A stand-in for the LLM hub, so the NLP service can be checked alone (layer 4) with invented model
answers instead of the model's: a case says which answer a sentence gets, the NLP is asked that
sentence, and what it makes of the answer (the IMR, the warnings, the error) is checked.

The NLP talks to it as to any OpenAI-compatible endpoint (`LLMHUB_ENDPOINT`): a POST to
`.../chat/completions`. The answer is picked by the sentence found in the last user message (case
and spacing ignored, so an NLP that lowercases still finds its answer); every request is kept, so a
case can read what the NLP sent (the sentence as written, NLP14). An answer `FakeHub.FAIL` is a 500,
as an unreachable hub would be. No network beyond 127.0.0.1, no hub spend.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def _key(text: str) -> str:
    return " ".join(str(text).split()).casefold()


class FakeHub:
    FAIL = object()

    def __init__(self, host: str = "127.0.0.1", port: int = 0):
        self.answers: dict[str, object] = {}
        self.requests: list[dict] = []
        self._lock = threading.Lock()
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 (http.server's name)
                length = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                except ValueError:
                    body = {}
                status, payload = hub.answer(self.path, body)
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):  # noqa: N802 - the NLP's /health lists the hub's models
                ok = self.path.rstrip("/").endswith("/models")
                data = json.dumps({"object": "list", "data": [{"id": "bench-stand-in", "object": "model"}]} if ok
                                  else {"error": {"message": f"no route {self.path}"}}).encode()
                self.send_response(200 if ok else 404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer((host, port), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def start(self) -> "FakeHub":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def set(self, sentence: str, answer) -> None:
        with self._lock:
            self.answers[_key(sentence)] = answer

    def sent_for(self, sentence: str) -> list[str]:
        """The user messages that carried this sentence, as the NLP sent them."""
        key = _key(sentence)
        return [r["user"] for r in self.requests if key in _key(r["user"])]

    def answer(self, path: str, body: dict) -> tuple[int, dict]:
        messages = body.get("messages") or []
        user = next((m.get("content") for m in reversed(messages) if m.get("role") in ("user", "human")), "")
        if isinstance(user, list):   # content parts
            user = " ".join(part.get("text", "") for part in user if isinstance(part, dict))
        with self._lock:
            self.requests.append({"path": path, "user": user, "model": body.get("model"), "time": time.time()})
            text = _key(user)
            # the longest registered sentence found in the message wins (one may contain another)
            hits = sorted((k for k in self.answers if k and k in text), key=len, reverse=True)
            answer = self.answers[hits[0]] if hits else None
        if not path.rstrip("/").endswith("chat/completions"):
            return 404, {"error": {"message": f"no route {path}"}}
        if answer is None:
            return 500, {"error": {"message": "the stand-in hub has no answer for this sentence"}}
        if answer is FakeHub.FAIL:
            return 500, {"error": {"message": "the stand-in hub fails on purpose"}}
        return 200, {
            "id": f"bench-{len(self.requests)}", "object": "chat.completion", "created": int(time.time()),
            "model": body.get("model") or "bench-stand-in",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": answer}}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }
