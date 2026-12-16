"""The website's routes that read and write its MongoDB stores, at their old paths and with their old answers.

Each is the TypeScript route of `frontend/src/app/api/<name>/route.ts` as it was before it moved here, step by step:
the same checks in the same order, the same status codes and the same bodies (written as `NextResponse.json` wrote
them), the same records. Who is signed in comes from next-auth's session cookie (`session.py`); a route that needs a
session answers 401 without one, as before. The Mongo work runs in a worker thread; the disk limit runs after a write,
in the background.

- `GET /api/consent`, `POST /api/consent`: the user's answer to "May SPOT store what you type?" (by user id).
- `POST /api/saveSession`, `GET /api/getSession?id=`: a saved search (a share link; at most 1 MB, it expires after
  SESSION_TTL_DAYS).
- `POST /api/saveFeedback`: the thumbs, the reasons, and with the agreement the comment and the share link.
- `POST /api/signal`: an undo or a hand edit (a name and a time), at most once per user and name in 5 s.
- `POST /api/reportFlag`: the one message a user sends with "flagged by mistake?".
- `POST /api/trackError`: a browser's error record (16 kB at most, 30 a minute per user).
"""

from __future__ import annotations

import datetime as dt
import logging
import math
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from fastapi import APIRouter, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from . import records as R
from .jsjson import (UNDEFINED, decode_body, for_bson, iso, is_plain_object, parse, stringify, to_string, truthy,
                     utf8_length, utf16_slice)
from .session import SessionNotConfigured, SessionSettings, read_session
from .store import WebStore

log = logging.getLogger("spot.api.web")

PATHS = ("/api/consent", "/api/saveSession", "/api/getSession", "/api/saveFeedback", "/api/signal",
         "/api/reportFlag", "/api/trackError")
CONSENT_WAIT_SECONDS = 1.0
MAX_SESSION_BYTES = 1024 * 1024
MAX_CONSENT_BYTES = 1024
MAX_ERROR_BYTES = 16 * 1024
ERROR_LIMIT = (60.0, 30)  # a window in seconds, the reports a user may send in it
SIGNAL_WINDOW_SECONDS = 5.0


class Crash(Exception):
    """What threw inside a TypeScript route, outside its try: Next answered 500 with no body."""


def answer(body: Any, status: int = 200) -> Response:
    """`NextResponse.json(body, { status })`."""
    return Response(content=(stringify(body) or "").encode("utf-8"), status_code=status, media_type="application/json")


def crashed() -> Response:
    """Next's answer to a route that threw: 500, an empty body."""
    return Response(content=b"", status_code=500)


def read_json_object(raw: bytes, max_bytes: int | None = None) -> tuple[dict | None, Response | None]:
    """lib/requestBody.ts readJsonObject: the body as a JSON object, or the 413 / 400 to answer."""
    text = decode_body(raw)
    if max_bytes is not None and utf8_length(text) > max_bytes:
        return None, answer({"status": "error", "errorType": "payloadTooLarge",
                             "message": "payloadTooLarge: the request body is larger than %d bytes" % max_bytes}, 413)
    try:
        data = parse(text)
    except ValueError:
        data = UNDEFINED
    if not is_plain_object(data):
        return None, answer({"status": "error", "errorType": "badRequest",
                             "message": "badRequest: the request body must be a JSON object"}, 400)
    return data, None


def headers_of(request: Request) -> dict[str, str]:
    """The request's headers as `Headers.get` reads them: lower-case names, repeated ones joined with ", " (the
    cookie with "; ", as Node joins it)."""
    out: dict[str, str] = {}
    for key, value in request.scope.get("headers", []):
        name, text = key.decode("latin-1").lower(), value.decode("latin-1")
        if name in out:
            out[name] += ("; " if name == "cookie" else ", ") + text
        else:
            out[name] = text
    return out


def error_message(exc: BaseException) -> str:
    return str(exc) or exc.__class__.__name__


def _coalesce(*values: Any) -> Any:
    """`a ?? b ?? ...`."""
    for value in values:
        if value is not None and value is not UNDEFINED:
            return value
    return values[-1] if values else UNDEFINED


@dataclass
class Web:
    """The routes' shared state: the settings (read at the start), the store, the clock and the per-process limit of
    error reports."""

    env: Mapping[str, str]
    session_settings: SessionSettings
    store: WebStore
    clock: Callable[[], float] = time.time
    _hits: dict = field(default_factory=dict)
    _hits_lock: threading.Lock = field(default_factory=threading.Lock)

    # --- helpers ---
    def now(self) -> dt.datetime:
        """`new Date()`: milliseconds, UTC."""
        ms = math.floor(self.clock() * 1000)
        return dt.datetime.fromtimestamp(ms // 1000, dt.timezone.utc).replace(microsecond=(ms % 1000) * 1000)

    def session(self, headers: Mapping[str, str]) -> dict | None:
        try:
            return read_session(self.session_settings, headers, self.clock())
        except SessionNotConfigured as exc:
            log.error("no session can be read: %s", exc)
            raise Crash() from exc

    def user_id(self, session: dict | None) -> str | None:
        try:
            return R.anonymize_user(session, self.env)
        except TypeError as exc:
            raise Crash() from exc

    def read_consent(self, user_id: str | None) -> dict | None:
        """lib/consent.server.ts readConsent: the stored answer, None when there is none or it does not come within
        a second (then it counts as no)."""
        if not user_id:
            return None
        try:
            import pymongo

            with pymongo.timeout(CONSENT_WAIT_SECONDS):
                found = self.store.database()["consents"].find_one({"_id": user_id})
            return found or None
        except Exception as exc:  # noqa: BLE001
            log.error("readConsent failed: %s", error_message(exc))
            return None

    def error_limited(self, user_id: str) -> bool:
        now = self.clock()
        with self._hits_lock:
            entry = self._hits.get(user_id)
            if entry is None or entry[1] < now:
                self._hits[user_id] = [1, now + ERROR_LIMIT[0]]
                return False
            entry[0] += 1
            return entry[0] > ERROR_LIMIT[1]

    # --- the routes ---
    def consent_get(self, headers):
        user_id = self.user_id(self.session(headers))
        if not user_id:
            return answer({"status": "error", "errorType": "unauthenticated", "message": "unauthenticated"}, 401)
        stored = self.read_consent(user_id)
        agreed = R.answer_to_show(stored)
        date = stored.get("date") if stored else None
        if truthy(date) and not isinstance(date, dt.datetime):
            try:  # new Date(text): an ISO text reads, anything else throws in toISOString
                date = dt.datetime.fromisoformat(str(date).replace("Z", "+00:00"))
            except ValueError as exc:
                raise Crash() from exc
        return answer({
            "agreed": agreed,
            "version": _coalesce(stored.get("version") if stored else None, None),
            "date": iso(date) if truthy(date) else None,
            "wordingChanged": agreed is None and bool(stored) and stored.get("agreed") is True
            and stored.get("version") != R.CONSENT_VERSION,
        })

    def consent_post(self, headers, raw: bytes):
        user_id = self.user_id(self.session(headers))
        if not user_id:
            return answer({"status": "error", "errorType": "unauthenticated", "message": "unauthenticated"}, 401)
        body, refusal = read_json_object(raw, MAX_CONSENT_BYTES)
        if refusal:
            return refusal
        if not isinstance(body.get("agreed"), bool):
            return answer({"status": "error", "errorType": "badRequest", "message": "badRequest"}, 400)
        now = self.now()
        entry = {"agreed": body["agreed"], "version": R.CONSENT_VERSION, "date": now}
        try:
            db = self.store.database()
            db["consents"].update_one({"_id": user_id},
                                      {"$set": dict(entry), "$push": {"history": {"$each": [dict(entry)], "$slice": -50}}},
                                      upsert=True)
            self.store.prune_after_write(db, "consents")
        except Exception as exc:  # noqa: BLE001
            log.error("writeConsent failed: %s", error_message(exc))
            return answer({"status": "error", "errorType": "consentNotSaved", "message": "consentNotSaved"}, 503)
        return answer({"agreed": entry["agreed"], "version": entry["version"], "date": iso(now)})

    def save_session(self, headers, raw: bytes):
        session = self.session(headers)
        if not session:
            return answer({"status": "error", "message": "unauthenticated"}, 401)
        new_id = R.short_uuid()
        payload, refusal = read_json_object(raw, MAX_SESSION_BYTES)
        if refusal:
            return refusal
        data = {"id": new_id, "settings": payload, "date": self.now(), "userId": _coalesce(self.user_id(session))}
        try:
            db = self.store.database()
            self.store.ensure_indexes(db)
            db["sessions"].insert_one(for_bson(data))
            self.store.prune_after_write(db, "sessions")
        except Exception as exc:  # noqa: BLE001
            return answer({"status": "error", "message": "errorAddingData", "error": error_message(exc)}, 500)
        return answer({"status": "success", "message": "sessionSuccessfullySaved", "id": new_id})

    def get_session(self, query: str):
        params = urllib.parse.parse_qsl(query, keep_blank_values=True, errors="replace")
        wanted = next((v for k, v in params if k == "id"), None)
        if not wanted:
            return answer({"message": "missingSessionId", "status": "error"}, 400)
        try:
            db = self.store.database()
            found = db["sessions"].find_one({"id": wanted})
            settings = found.get("settings") if isinstance(found, dict) else None
            data = settings.get("data") if isinstance(settings, dict) else None
            if not truthy(data) or self.store.session_expired(found.get("date"), self.clock()):
                return answer({"status": "error", "errorType": "sessionNotFound", "message": "sessionNotFound"}, 404)
            return answer({"status": "success", "message": "sessionFound", "data": data})
        except Exception as exc:  # noqa: BLE001
            return answer({"status": "error", "message": "errorFindingSession", "error": error_message(exc)}, 500)

    def save_feedback(self, headers, raw: bytes):
        session = self.session(headers)
        if not session:
            return answer({"status": "error", "message": "unauthenticated"}, 401)
        new_id = R.short_uuid()
        payload, refusal = read_json_object(raw)
        if refusal:
            return refusal
        consent = R.request_consent(self.read_consent(self.user_id(session)), headers)
        data = {"id": new_id, "feedback": R.feedback_record(payload, consent["agreed"]), "consent": consent["agreed"],
                "consentVersion": consent["version"], "date": self.now()}
        try:
            db = self.store.database()
            db["feedback"].insert_one(for_bson(data))
            self.store.prune_after_write(db, "feedback")
        except Exception as exc:  # noqa: BLE001
            return answer({"status": "error", "message": "errorAddingData", "error": error_message(exc)}, 500)
        return answer({"status": "success", "message": "sessionSuccessfullySaved", "id": new_id})

    def signal(self, headers, raw: bytes):
        session = self.session(headers)
        if not session or not truthy((session.get("user") or {}).get("name")):
            return answer({"status": "error", "message": "unauthenticated"}, 401)
        body, refusal = read_json_object(raw)
        if refusal:
            return refusal
        if not R.is_signal(body.get("name")):
            return answer({"status": "error", "message": "unknownSignal"}, 400)
        try:
            db = self.store.database()
            now = self.now()
            user_id = R.anonymize_user(session, self.env)  # inside the try, as in the route: a throw is a 500 here
            recent = db["signals"].find_one({"userId": user_id, "name": body["name"],
                                             "date": {"$gte": now - dt.timedelta(seconds=SIGNAL_WINDOW_SECONDS)}})
            if recent:
                return answer({"status": "error", "message": "rateLimited"}, 429)
            db["signals"].insert_one(for_bson({"date": now, "userId": _coalesce(user_id), "name": body["name"]}))
            self.store.prune_after_write(db, "signals")
            return answer({"status": "success"})
        except Exception as exc:  # noqa: BLE001
            log.error("signal failed: %s", error_message(exc))
            return answer({"status": "error", "message": "errorAddingData"}, 500)

    def report_flag(self, headers, raw: bytes):
        session = self.session(headers)
        if not session or not truthy((session.get("user") or {}).get("name")):
            return answer({"status": "error", "message": "unauthenticated"}, 401)
        body, refusal = read_json_object(raw)
        if refusal:
            return refusal
        report = R.flag_report_from(body, self.user_id(session), self.now())
        if report is None:
            return answer({"status": "error", "message": "emptyMessage"}, 400)
        try:
            db = self.store.database()
            db["flag_reports"].insert_one(for_bson(report))
            self.store.prune_after_write(db, "flag_reports")
            return answer({"status": "success"})
        except Exception as exc:  # noqa: BLE001
            log.error("reportFlag failed: %s", error_message(exc))
            return answer({"status": "error", "message": "errorAddingData"}, 500)

    def track_error(self, headers, raw: bytes):
        session = self.session(headers)
        user_id = self.user_id(session)
        if not session or not user_id:
            log.warning("trackError without a session, not stored")
            return answer({"status": "error", "message": "unauthenticated"}, 401)
        if self.error_limited(user_id):
            return answer({"status": "error", "message": "rateLimited"}, 429)
        text = decode_body(raw)
        if utf8_length(text) > MAX_ERROR_BYTES:
            return answer({"status": "error", "message": "payloadTooLarge"}, 413)
        try:
            payload = parse(text)
        except ValueError:
            return answer({"status": "error", "message": "invalidJson"}, 400)
        if not is_plain_object(payload):
            return answer({"status": "error", "message": "invalidJson"}, 400)
        since = self.now() - dt.timedelta(seconds=ERROR_LIMIT[0])
        recent = self.count_client_reports(user_id, since)
        if recent is not None and recent >= ERROR_LIMIT[1]:
            return answer({"status": "error", "message": "rateLimited"}, 429)
        params = payload.get("params")
        legacy = params if isinstance(params, dict) else {}
        get = payload.get
        report = {
            "id": R.short_uuid(),
            "errorType": utf16_slice(to_string(_coalesce(get("errorType"), legacy.get("errorType"),
                                                         "Unknown error occurred")), 100),
            "severity": "info" if get("severity") == "info" else "error",
            "source": "client",
            "route": get("route", UNDEFINED),
            "message": get("message", UNDEFINED),
            "stack": get("stack", UNDEFINED),
            "sessionLink": _coalesce(get("sessionLink", UNDEFINED), legacy.get("sessionLink", UNDEFINED)),
            "prompt": get("prompt", UNDEFINED),
            "spotQuery": get("spotQuery", UNDEFINED),
            "requestId": R.clean_request_id(get("requestId")),
            "userId": user_id,
            "userAgent": headers.get("user-agent", UNDEFINED),
        }
        consent = R.request_consent(self.read_consent(user_id), headers)
        saved = self.persist_error_report(report, consent)
        if not saved:
            return answer({"status": "error", "message": "errorAddingData"}, 500)
        return answer({"status": "success", "message": "errorLogged", "id": saved})

    def count_client_reports(self, user_id: str, since: dt.datetime) -> int | None:
        try:
            db = self.store.database()
            self.store.ensure_indexes(db)
            return db["errors"].count_documents({"userId": user_id, "source": "client", "date": {"$gte": since}})
        except Exception as exc:  # noqa: BLE001
            log.error("countClientReports failed: %s", error_message(exc))
            return None

    def persist_error_report(self, report: dict, consent: dict) -> str | None:
        doc = R.error_document(report, consent, self.env, self.now())
        try:
            db = self.store.database()
            self.store.ensure_indexes(db)
            db["errors"].insert_one(for_bson(doc))
            self.store.prune_after_write(db, "errors")
            return report["id"]
        except Exception as exc:  # noqa: BLE001
            log.error("persistErrorReport failed: %s", error_message(exc))
            return None


def router(web: Callable[[], Web]) -> APIRouter:
    """The routes, each reading the request and running its work in a worker thread."""
    api = APIRouter()

    async def run(work, *args) -> Response:
        try:
            return await run_in_threadpool(work, *args)
        except Crash:
            return crashed()
        except Exception:  # noqa: BLE001 - anything else that threw: Next's 500 as well
            log.exception("a website route failed")
            return crashed()

    @api.get("/api/consent", include_in_schema=False)
    async def consent_get(request: Request) -> Response:
        return await run(web().consent_get, headers_of(request))

    @api.post("/api/consent", include_in_schema=False)
    async def consent_post(request: Request) -> Response:
        return await run(web().consent_post, headers_of(request), await request.body())

    @api.post("/api/saveSession", include_in_schema=False)
    async def save_session(request: Request) -> Response:
        return await run(web().save_session, headers_of(request), await request.body())

    @api.get("/api/getSession", include_in_schema=False)
    async def get_session(request: Request) -> Response:
        return await run(web().get_session, request.scope.get("query_string", b"").decode("latin-1"))

    @api.post("/api/saveFeedback", include_in_schema=False)
    async def save_feedback(request: Request) -> Response:
        return await run(web().save_feedback, headers_of(request), await request.body())

    @api.post("/api/signal", include_in_schema=False)
    async def signal(request: Request) -> Response:
        return await run(web().signal, headers_of(request), await request.body())

    @api.post("/api/reportFlag", include_in_schema=False)
    async def report_flag(request: Request) -> Response:
        return await run(web().report_flag, headers_of(request), await request.body())

    @api.post("/api/trackError", include_in_schema=False)
    async def track_error(request: Request) -> Response:
        return await run(web().track_error, headers_of(request), await request.body())

    # The other methods, as Next answered them for a route file: HEAD runs the GET and sends no body, OPTIONS is a 204
    # with the methods in Allow, any other is a 405 with no body.
    gets = {"/api/consent": consent_get, "/api/getSession": get_session}
    for path in PATHS:
        own = {m for route in api.routes if route.path == path for m in route.methods}
        api.add_api_route(path, other_methods(own, gets.get(path)), include_in_schema=False,
                          methods=[m for m in NEXT_METHODS if m not in own])
    return api


NEXT_METHODS = ("GET", "HEAD", "OPTIONS", "POST", "PUT", "DELETE", "PATCH")


def other_methods(own: set[str], get: Callable | None):
    allow = ", ".join(sorted(own | {"OPTIONS"} | ({"HEAD"} if "GET" in own else set())))

    async def other(request: Request) -> Response:
        if request.method == "OPTIONS":
            return Response(status_code=204, headers={"allow": allow})
        if request.method == "HEAD" and get is not None:
            full = await get(request)
            head = Response(content=b"", status_code=full.status_code)
            if "content-type" in full.headers:
                head.headers["content-type"] = full.headers["content-type"]
            del head.headers["content-length"]
            return head
        return Response(status_code=405)

    return other
