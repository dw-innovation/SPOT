"""The website's routes that asked another service, now asking another module of the same process.

Each is the TypeScript route of `frontend/src/app/api/<name>/route.ts` as it was before it moved here: the same checks in the
same order, the same status codes and bodies, the same error and request records.

- `POST /api/transformSentence`: a sentence into a search. On the chat path (the default) the chat answers a turn and its query
  is turned into the website's search through the tag search (`chatquery.py`); on the one-shot path the NLP does it all. The
  request log and the error record are written as before.
- `POST /api/queryOSM`, `POST /api/validateQuery`: the query module's `/run-spot-query` and `/validate-spot-query`.
- `GET /api/areas`, `GET /api/geocode`: Nominatim (cached, one call a second) or MapTiler.
- `GET /api/chatModel`: the chat's model name, for the note above the chat. `GET /api/health`: the website's own health report
  (its database, and with `?deep=1` the NLP and the query module), with the answer's old shape.

The chat and the NLP are called through the application itself, in this process (no network, a service token made for the
call), so that what they check and answer is exactly what it was over HTTP: the 422 of a body that does not fit, their error
bodies, the rate limit per user. The query module is a plain call, as the other modules' are.

Settings (the website's names): `SPOT_TRANSFORM_PATH` (`chat`, the default, or `oneshot`), `NLP_MODEL`, `ENVIRONMENT`,
`SPOT_CHAT_API_KEY` (the chat's older key, still sent when set), `UPSTREAM_TIMEOUT_MS`, `TAG_SEARCH_TIMEOUT_MS`,
`NOMINATIM_API` (else `NEXT_PUBLIC_NOMINATIM_API`), `GEOCODER`, `MAPTILER_KEY`, `HEALTH_TOKEN`, `REQUEST_LOG`.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import re
import time
import urllib.parse
import uuid
from typing import Any, Callable, Mapping

from fastapi import APIRouter, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from ..common import service_auth
from . import records as R
from .chatquery import (ROUTE_BUDGET_MS, ChatQueryConversionError, TagSearcher, TagSearchUnavailable,
                        chat_query_to_spot_query, ms_left, upstream_timeout_ms)
from .jsjson import (UNDEFINED, for_bson, is_plain_object, parse, stringify, trim, truthy, utf16_length, utf16_slice)
from .routes import Crash, Web, answer, crashed, error_message, headers_of, other_methods, read_json_object
from .store import round_half_up

log = logging.getLogger("spot.api.web")
# What the website printed to the platform log (`console.log`): the sentence, only from a user who agreed that what they type is
# stored (REQUEST_LOG decides as for the records), never a message declined as self-harm.
prompts = logging.getLogger("spot.api.web.prompts")

PATHS = ("/api/transformSentence", "/api/queryOSM", "/api/validateQuery", "/api/areas", "/api/geocode",
         "/api/chatModel", "/api/health")
ROUTE = "/api/transformSentence"
MAX_SENTENCE_CHARS = 2_000
MAX_PROMPT_CHARS = 2_000
# The chat's own body cap grows to MAX_BODY_BYTES + 8,000,000 (base64) + 2,000 when photo search is on (spot_api.chat.main,
# IMAGE_BODY_BYTES); the route's own limit mirrors that so a downscaled photo is never refused here before it reaches the
# chat, while an unrelated flood of bytes still is.
MAX_CHAT_BODY_BYTES = 9_000_000
# The chat's photo-search fields in the website's request body: the NLP has no such path, so they never reach it (nor the
# platform log of its body).
PHOTO_FIELDS = ("image", "imageObjects", "mapView")
MAX_LOGGED_OBJECT_NAME = 120
LOG_WAIT_SECONDS = 0.25
CONSENT_HEADER = "X-Spot-Log-Consent"
CONSENT_VERSION_HEADER = "X-Spot-Log-Consent-Version"
REQUEST_ID_HEADER = "X-Request-ID"
# 4xx answers that are not about the user's input (the NLP's model wrote a search that does not fit the IMR schema, or this
# app asked for a model the NLP does not have): recorded like a 5xx.
RECORDED_CLIENT_ERRORS = ("imrInvalid", "unknownModel")
DEFAULT_NLP_MODEL = "llmhub"
MODEL_NAME = re.compile(r"^[\w.:/@+-]{1,80}$")


def new_request_id() -> str:
    return str(uuid.uuid4())


def request_id_from(headers: Mapping[str, str]) -> str:
    """The request id the client sent, or a new one when it sent none or junk."""
    sent = headers.get("x-request-id")
    return sent if sent and re.fullmatch(r"[A-Za-z0-9-]{8,64}", sent) else new_request_id()


def error_response(message: str, status: int, request_id: str | None = None) -> Response:
    body: dict[str, Any] = {"status": "error", "message": message}
    if request_id is not None:
        body["requestId"] = request_id
    return answer(body, status)


def unauthenticated() -> Response:
    return answer({"status": "error", "errorType": "unauthenticated", "message": "unauthenticated"}, 401)


def consent_headers(consent: Mapping[str, Any] | None) -> dict[str, str]:
    """`consentHeaders`: "yes" or "no", and the wording's version with a "yes"."""
    agreed = bool(consent) and consent.get("agreed") is True
    out = {CONSENT_HEADER: "yes" if agreed else "no"}
    version = consent.get("version") if consent else None
    if agreed and version and version is not UNDEFINED:
        out[CONSENT_VERSION_HEADER] = version
    return out


def too_long(sentence: Any) -> bool:
    return isinstance(sentence, str) and utf16_length(sentence) > MAX_SENTENCE_CHARS


def clean_country(country: Any) -> str | None:
    """A two-letter country code for the chat's helplines, or None."""
    return country.upper() if isinstance(country, str) and re.fullmatch(r"[A-Za-z]{2}", country) else None


def _number_record(value: Any) -> dict | None:
    if not isinstance(value, dict):
        return None
    entries = [(k, v) for k, v in value.items() if isinstance(v, (int, float)) and not isinstance(v, bool)][:10]
    return dict(entries) if entries else None


def _trunc(value: Any) -> int:
    return int(value)


def clean_search_result(raw: Any) -> dict | None:
    """What the route passes on to the chat: only the known fields, bounded (`cleanSearchResult`)."""
    if not isinstance(raw, dict):
        return None
    status = raw.get("status")
    if not isinstance(status, str) or status not in ("found", "empty", "truncated", "refused", "error"):
        return None
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)  # noqa: E731
    total = max(0, _trunc(raw["total"])) if number(raw.get("total")) else 0
    sets = None
    if isinstance(raw.get("sets"), list):
        sets = [{"name": utf16_slice(s["name"], 120), "count": _trunc(s["count"]), "truncated": s.get("truncated") is True}
                for s in raw["sets"][:10] if isinstance(s, dict) and isinstance(s.get("name"), str) and number(s.get("count"))]
    examples = None
    if isinstance(raw.get("examples"), list):
        examples = [{**({"set": utf16_slice(e["set"], 120)} if isinstance(e.get("set"), str) else {}),
                     "label": utf16_slice(e["label"], 160)}
                    for e in raw["examples"][:5] if isinstance(e, dict) and isinstance(e.get("label"), str)]
    counts = _number_record(raw.get("counts"))
    out: dict[str, Any] = {"status": status, "total": total}
    if sets:
        out["sets"] = sets
    if number(raw.get("limit")):
        out["limit"] = _trunc(raw["limit"])
    if number(raw.get("areaKm2")):
        out["areaKm2"] = raw["areaKm2"]
    if counts:
        out["counts"] = counts
    if isinstance(raw.get("detail"), str):
        out["detail"] = utf16_slice(raw["detail"], 400)
    if examples:
        out["examples"] = examples
    return out


def self_harm_record(prompt: str, consent: bool | None, info: Mapping[str, Any] | None) -> dict:
    """The minimal record of a message declined as self-harm: which rule fired, its language and its length, and the trigger
    words only with the agreement. Never the text."""
    info = info or {}

    def word(value: Any, size: int):
        return utf16_slice(value, size) if isinstance(value, str) else UNDEFINED

    matched = []
    if isinstance(info.get("matched"), list):
        matched = [utf16_slice(w, 40) for w in info["matched"] if isinstance(w, str)][:8]
    return {"rule": word(info.get("rule"), 20), "language": word(info.get("language"), 8),
            "length": utf16_length(prompt), **({"matched": matched} if consent is True else {})}


def clean_image_objects_request(raw: Any) -> list[dict] | None:
    """A request body's `imageObjects`: a list of plausibly shaped objects, else None (the chat checks the rest)
    (`cleanImageObjectsRequest`)."""
    if not isinstance(raw, list):
        return None
    out = [{"name": o["name"], "bundle": o["bundle"] if isinstance(o.get("bundle"), str) else "",
            "key": o.get("key") is True, "in_search": o.get("in_search") is True}
           for o in raw if isinstance(o, dict) and isinstance(o.get("name"), str)]
    return out or None


def clean_image_objects_for_log(raw: Any) -> list[dict] | None:
    """What the request log keeps of a photo turn's objects under consent: the mapped names and whether the search used
    them, never the photo, the scene sentence or any other text (`cleanImageObjectsForLog`)."""
    if not isinstance(raw, list):
        return None
    out = [{"name": utf16_slice(o["name"], MAX_LOGGED_OBJECT_NAME), "inSearch": o.get("in_search") is True}
           for o in raw if isinstance(o, dict) and isinstance(o.get("name"), str) and trim(o["name"])]
    return out or None


def query_request(data: Mapping[str, Any]) -> tuple[Any, str | None]:
    """The query and the prompt of a call to /api/queryOSM or /api/validateQuery: the client sends `{ spotQuery, prompt }`; a
    bare query (older clients) is the query alone."""
    spot = data.get("spotQuery")
    if isinstance(spot, (dict, list)):
        prompt = data.get("prompt")
        return spot, prompt if isinstance(prompt, str) else None
    return data, None


class Timeout(Exception):
    """A call that did not come back in time."""


class Upstream:
    """The routes' work. `web()` is the website's shared state, `app()` the application the chat and the NLP are called
    through. The hooks are for the tests: `query_run(path, query)` (the query module's plain call), `dispatch(method, path,
    headers, body)` (the chat and the NLP), `http` (a factory of the async HTTP client for Nominatim and MapTiler),
    `searcher` (the tag search)."""

    def __init__(self, web: Callable[[], Web], app: Callable[[], Any], query_run: Callable | None = None,
                 dispatch: Callable | None = None, http: Callable | None = None, searcher: TagSearcher | None = None,
                 ctx: Callable[[], Any] | None = None) -> None:
        self._web, self._app = web, app
        self._query_run, self._dispatch, self._http, self._searcher = query_run, dispatch, http, searcher
        self._ctx = ctx or (lambda: None)
        self._area_lock: asyncio.Lock | None = None
        self._area_last = 0.0
        self._area_cache: dict[str, tuple[float, bytes]] = {}

    @property
    def web(self) -> Web:
        return self._web()

    @property
    def env(self) -> Mapping[str, str]:
        return self.web.env

    # --- shared pieces ----------------------------------------------------------------------------------------------
    def session_of(self, headers: Mapping[str, str]) -> dict | None:
        return self.web.session(headers)

    async def read_consent(self, user_id: str | None) -> dict | None:
        return await run_in_threadpool(self.web.read_consent, user_id)

    async def request_consent(self, user_id: str | None, headers: Mapping[str, str]) -> dict:
        return R.request_consent(await self.read_consent(user_id), headers)

    async def report(self, *, error_type: str, message: str, status: int, route: str, request_id: str | None,
                     user_id: str | None, consent: Mapping[str, Any] | None = None, prompt: Any = UNDEFINED,
                     spot_query: Any = UNDEFINED, stack: str | None = None) -> None:
        """`persistErrorReport` for a fault of a service: never raises, and the prompt and the search are kept only for a user
        who agreed."""
        record = {"id": R.short_uuid(), "errorType": error_type, "severity": "error", "source": "server", "route": route,
                  "message": message, "status": status, "prompt": prompt, "spotQuery": spot_query,
                  "userId": user_id if user_id is not None else UNDEFINED}
        if stack is not None:
            record["stack"] = stack
        if request_id is not None:
            record["requestId"] = request_id
        if consent is None:
            stored = await self.read_consent(user_id)
            consent = R.request_consent(stored, None) if stored else None
        await run_in_threadpool(self.web.persist_error_report, record, consent)

    def log_document(self, entry: Mapping[str, Any]) -> dict:
        web, env = self.web, self.env
        doc: dict[str, Any] = {
            "date": web.now(), "route": entry["route"], "path": entry["path"], "requestId": entry["requestId"],
            "userId": entry.get("userId", UNDEFINED), "status": entry["status"], "ok": entry["status"] < 400,
            "errorType": entry.get("errorType", UNDEFINED), "durationMs": round_half_up(entry["durationMs"]),
            "promptChars": utf16_length(entry["prompt"]),
            "commit": env["VERCEL_GIT_COMMIT_SHA"][:7] if env.get("VERCEL_GIT_COMMIT_SHA") is not None else UNDEFINED,
            "consent": entry.get("consent") is True, "consentVersion": entry.get("consentVersion", UNDEFINED),
            "refusal": entry.get("refusal", UNDEFINED)}
        if entry.get("selfHarm"):
            doc["selfHarmRecord"] = self_harm_record(entry["prompt"], entry.get("consent"), entry.get("selfHarmInfo"))
        if R.stores_text(entry.get("consent"), env, self_harm=bool(entry.get("selfHarm"))):
            prompt = entry["prompt"]
            doc["prompt"] = utf16_slice(prompt, MAX_PROMPT_CHARS) + "…" if utf16_length(prompt) > MAX_PROMPT_CHARS else prompt
            if entry.get("query") is not None:
                doc["query"] = R.compact_spot_query(entry["query"])
            if entry.get("imageObjects"):
                doc["imageObjects"] = entry["imageObjects"]
        return doc

    def write_log(self, doc: dict) -> None:
        try:
            store = self.web.store
            db = store.database()
            store.ensure_indexes(db)
            db["requests"].insert_one(for_bson(doc))
            store.prune_after_write(db, "requests")
        except Exception as exc:  # noqa: BLE001
            log.error("logRequest failed: %s", error_message(exc))

    async def log_request(self, entry: Mapping[str, Any]) -> None:
        """`logRequest`: one record in `requests`. Never raises, and holds up the answer for a quarter of a second at most:
        the write goes on in the background after that (a database that is down must not hold up the answer)."""
        if R.request_log_mode(self.env) == "off":
            return
        try:
            doc = self.log_document(entry)
        except Exception as exc:  # noqa: BLE001 - a record that cannot be made never holds up an answer
            log.error("logRequest failed: %s", error_message(exc))
            return
        task = asyncio.ensure_future(run_in_threadpool(self.write_log, doc))
        done, _ = await asyncio.wait({task}, timeout=LOG_WAIT_SECONDS)
        del done  # the task keeps running in the background when it is not done

    # --- calling the other modules --------------------------------------------------------------------------------
    async def call(self, method: str, path: str, headers: dict[str, str], body: bytes | None, timeout: float):
        """(status, parsed JSON or None) of one call into the chat or the NLP, through the application, in this process."""
        merged = {**service_auth.auth_header("frontend"), **headers}
        if self._dispatch is not None:
            work = self._dispatch(method, path, merged, body)
        else:
            work = self._asgi(method, path, merged, body)
        try:
            status, raw = await asyncio.wait_for(work, timeout=timeout)
        except asyncio.TimeoutError:
            raise Timeout() from None
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            return status, None

    async def _asgi(self, method: str, path: str, headers: dict[str, str], body: bytes | None):
        import httpx

        transport = httpx.ASGITransport(app=self._app(), client=("127.0.0.1", 0))
        async with httpx.AsyncClient(transport=transport, base_url="http://api.internal") as client:
            response = await client.request(method, path, headers=headers, content=body)
            return response.status_code, response.content

    async def run_query(self, path: str, spot_query: Any):
        """(status, body bytes) of the query module's call, in a thread, ending at the upstream timeout."""
        run = self._query_run
        if run is None:
            from .. import query
            run = query.run
        limit = upstream_timeout_ms(self.env) / 1000
        try:
            result = await asyncio.wait_for(run_in_threadpool(run, path, spot_query), timeout=limit)
        except asyncio.TimeoutError:
            raise Timeout() from None
        return result.status, result.body

    # --- the proxied query routes -----------------------------------------------------------------------------------
    async def proxy_query(self, route: str, path: str, headers: Mapping[str, str], raw: bytes) -> Response:
        """`createUpstreamRoute` for queryOSM and validateQuery."""
        session = self.session_of(headers)
        if not session:
            return unauthenticated()
        request_id = request_id_from(headers)
        data, refusal = read_json_object(raw)
        if refusal:
            return refusal
        spot_query, prompt = query_request(data)
        user_id = self.web.user_id(session)

        async def report(error_type: str, message: str, status: int, stack: str | None = None) -> None:
            await self.report(error_type=error_type, message=message, status=status, route=route,
                              request_id=request_id, user_id=user_id, prompt=prompt if prompt is not None else UNDEFINED,
                              spot_query=spot_query, stack=stack)

        try:
            status, body = await self.run_query(path, spot_query)
            if 200 <= status < 300:
                json.loads(body)  # an answer that is not JSON is the service's fault (below)
                return Response(content=body, status_code=200, media_type="application/json")
            try:
                error = json.loads(body)
            except ValueError:
                error = {}
            if not isinstance(error, dict):
                error = {}
            message = error.get("message") if truthy(error.get("message")) else "Unknown error occurred"
            error_type = error.get("errorType") if isinstance(error.get("errorType"), str) else UNDEFINED
            if status >= 500:
                await report("upstreamError", message, status)
            elif isinstance(error_type, str) and error_type in RECORDED_CLIENT_ERRORS:
                await report(error_type, message, status)
            return answer({"status": "error", "errorType": error_type, "message": message, "requestId": request_id}, status)
        except Timeout:
            await report("upstreamTimeout", "the service did not answer in time", 504)
            return answer({"status": "error", "errorType": "timeout", "message": "timeout", "requestId": request_id}, 504)
        except Exception as exc:  # noqa: BLE001
            message = error_message(exc)
            await report("upstreamUnreachable", message, 500, repr(exc))
            return answer({"status": "error", "errorType": "upstreamUnreachable", "message": message,
                           "requestId": request_id}, 500)

    # --- transformSentence ------------------------------------------------------------------------------------------
    def chat_path(self) -> bool:
        return (self.env.get("SPOT_TRANSFORM_PATH") or "chat").strip().lower() != "oneshot"

    async def transform(self, headers: Mapping[str, str], raw: bytes) -> Response:
        return await (self.transform_chat if self.chat_path() else self.transform_oneshot)(headers, raw)

    async def transform_oneshot(self, headers: Mapping[str, str], raw: bytes) -> Response:
        # the length is checked before the NLP is asked, before the sign-in even
        try:
            early = parse(raw.decode("utf-8", "replace"))
        except ValueError:
            early = None
        if isinstance(early, dict) and too_long(early.get("sentence")):
            return error_response("promptTooLong", 400, request_id_from(headers))
        session = self.session_of(headers)
        if not session or not truthy((session.get("user") or {}).get("name")):
            return unauthenticated()
        request_id = request_id_from(headers)
        data, refusal = read_json_object(raw)
        if refusal:
            return refusal
        user_id = self.web.user_id(session)
        body = {**{k: v for k, v in data.items() if k != "country" and k not in PHOTO_FIELDS},
                "environment": (self.env.get("ENVIRONMENT") or "production"),
                "username": user_id if user_id is not None else UNDEFINED,
                "model": (self.env.get("NLP_MODEL") or "").strip() or DEFAULT_NLP_MODEL}
        consent = await self.request_consent(user_id, headers)
        prompt = data.get("sentence") if isinstance(data.get("sentence"), str) else None
        if R.stores_text(consent["agreed"], self.env):
            prompts.info("%s", stringify(body))
        started = time.monotonic()

        async def report(error_type: str, message: str, status: int, stack: str | None = None) -> None:
            await self.report(error_type=error_type, message=message, status=status, route=ROUTE, request_id=request_id,
                              user_id=user_id, consent=consent, prompt=prompt if prompt is not None else UNDEFINED,
                              stack=stack)

        error_type: Any = None
        query: Any = None
        try:
            status, parsed = await self.call(
                "POST", "/transform-sentence-to-imr",
                {"Content-Type": "application/json", REQUEST_ID_HEADER: request_id, **consent_headers(consent)},
                (stringify(body) or "").encode("utf-8"), upstream_timeout_ms(self.env) / 1000)
            if 200 <= status < 300:
                response = Response(content=(stringify(parsed) or "null").encode("utf-8"), status_code=200,
                                    media_type="application/json")
                query = parsed.get("imr") if isinstance(parsed, dict) else None
            else:
                error = parsed if isinstance(parsed, dict) else {}
                message = error["message"] if truthy(error.get("message")) else "Unknown error occurred"
                error_type = error.get("errorType") if isinstance(error.get("errorType"), str) else None
                if status >= 500:
                    await report("upstreamError", message, status)
                elif error_type in RECORDED_CLIENT_ERRORS:
                    await report(error_type, message, status)
                response = answer({"status": "error", "errorType": error_type if error_type else UNDEFINED,
                                   "message": message, "requestId": request_id}, status)
        except Timeout:
            await report("upstreamTimeout", "the service did not answer in time", 504)
            error_type = "timeout"
            response = answer({"status": "error", "errorType": "timeout", "message": "timeout", "requestId": request_id}, 504)
        except Exception as exc:  # noqa: BLE001
            message = error_message(exc)
            await report("upstreamUnreachable", message, 500, repr(exc))
            error_type = "upstreamUnreachable"
            response = answer({"status": "error", "errorType": "upstreamUnreachable", "message": message,
                               "requestId": request_id}, 500)
        await self.log_request({
            "consent": consent["agreed"], "consentVersion": consent["version"], "route": ROUTE, "path": "oneshot",
            "requestId": request_id, "userId": user_id if user_id is not None else UNDEFINED, "status": response.status_code,
            "errorType": error_type if error_type else UNDEFINED, "durationMs": (time.monotonic() - started) * 1000,
            "prompt": prompt or "", "query": query if response.status_code < 400 else None})
        return response

    def searcher(self) -> TagSearcher:
        return self._searcher or TagSearcher(self.env)

    async def transform_chat(self, headers: Mapping[str, str], raw: bytes) -> Response:
        session = self.session_of(headers)
        if not session or not truthy((session.get("user") or {}).get("name")):
            return error_response("unauthenticated", 401)
        request_id = request_id_from(headers)
        body, refusal = read_json_object(raw, MAX_CHAT_BODY_BYTES)
        if refusal:
            return refusal
        sentence = body.get("sentence")
        query = body.get("query", None) if "query" in body else None
        history = body["history"] if "history" in body else []
        if not isinstance(sentence, str) or not trim(sentence):
            return error_response("emptySentence", 400, request_id)
        if too_long(sentence):
            return error_response("promptTooLong", 400, request_id)
        country = clean_country(body.get("country"))
        search_result = clean_search_result(body.get("searchResult"))
        # SPOT_IMAGE_UPLOAD=on only: the chat ignores these when it is off. The photo itself is never logged, here or in the
        # request log (never printed, never stored); only the mapped object names end up in the request log, under consent.
        image = body.get("image") if isinstance(body.get("image"), str) else None
        image_objects = clean_image_objects_request(body.get("imageObjects"))
        map_view = body.get("mapView") if isinstance(body.get("mapView"), list) and len(body["mapView"]) == 4 else None
        user_id = self.web.user_id(session)
        consent = await self.request_consent(user_id, headers)
        started = time.monotonic()
        started_ms = time.time() * 1000
        deadline = started_ms + ROUTE_BUDGET_MS

        async def done(response: Response, error_type: str | None = None, spot_query: Any = None,
                       refusal_category: str | None = None, self_harm_info: Mapping[str, Any] | None = None,
                       objects: Any = None) -> Response:
            if R.stores_text(consent["agreed"], self.env, self_harm=refusal_category == "self_harm"):
                prompts.info("%s", stringify({"sentence": sentence, "username": user_id if user_id is not None else UNDEFINED}))
            await self.log_request({
                "route": ROUTE, "path": "chat", "requestId": request_id, "userId": user_id if user_id is not None else UNDEFINED,
                "status": response.status_code, "errorType": error_type if error_type else UNDEFINED,
                "durationMs": (time.monotonic() - started) * 1000, "prompt": sentence, "query": spot_query,
                "consent": consent["agreed"], "consentVersion": consent["version"],
                "refusal": refusal_category if refusal_category is not None else UNDEFINED,
                "selfHarm": refusal_category == "self_harm", "selfHarmInfo": self_harm_info,
                "imageObjects": clean_image_objects_for_log(objects)})
            return response

        async def report(error_type: str, message: str, status: int) -> None:
            await self.report(error_type=error_type, message=message, status=status, route=ROUTE, request_id=request_id,
                              user_id=user_id, consent=consent, prompt=sentence)

        try:
            headers_out = {"Content-Type": "application/json", REQUEST_ID_HEADER: request_id, **consent_headers(consent)}
            if self.env.get("SPOT_CHAT_API_KEY"):  # the older shared key, still sent when set
                headers_out["X-API-Key"] = self.env["SPOT_CHAT_API_KEY"]
            if user_id:  # the chat's rate limit counts per user (the pseudonymous id), not per server
                headers_out["X-Spot-User"] = user_id
            payload = {"message": sentence, "query": query, "history": history,
                       **({"country": country} if country else {}),
                       **({"search_result": search_result} if search_result else {}),
                       # SPOT_IMAGE_UPLOAD=on only; the chat ignores these (or refuses `image` alone) when off
                       **({"image": image} if image else {}),
                       **({"image_objects": image_objects} if image_objects else {}),
                       **({"map_view": map_view} if map_view else {})}
            limit = min(upstream_timeout_ms(self.env), ms_left(deadline)) / 1000
            status, data = await self.call("POST", "/chat", headers_out, (stringify(payload) or "").encode("utf-8"), limit)
            if not 200 <= status < 300:
                detail = data.get("detail") if isinstance(data, dict) else None
                message = detail if isinstance(detail, str) else "Unknown error occurred"
                fault = status >= 500 or status == 401  # 401 means our key is wrong, not the user's input
                if fault:
                    await report("upstreamError", message, status)
                return await done(error_response(message, 500 if status == 401 else status, request_id),
                                  "upstreamError" if fault else "upstreamRejected")
            if not isinstance(data, dict):
                raise ValueError("the chat answered something that is not JSON")
            refused = data.get("refusal")
            if refused:
                imr = {"area": {"type": "bbox"}, "nodes": [], "edges": []}
                category = refused.get("category") if isinstance(refused, dict) and refused.get("category") is not None else "unknown"
                return await done(answer({**data, "imr": imr, "inputSentence": sentence}), None, None, category,
                                  refused if isinstance(refused, dict) else None)
            searcher = self.searcher()
            imr = await run_in_threadpool(chat_query_to_spot_query, data["query"], searcher, deadline)
            return await done(answer({**data, "imr": imr, "inputSentence": sentence}), None, imr, None, None,
                              data.get("image_objects"))
        except ChatQueryConversionError as exc:
            return await done(error_response(str(exc), 400, request_id), "chatQueryConversion")
        except Timeout:
            await report("upstreamTimeout", "the chat API did not answer in time", 504)
            return await done(error_response("timeout", 504, request_id), "upstreamTimeout")
        except TagSearchUnavailable as exc:
            await report("tagSearchUnavailable", str(exc), 503)
            return await done(answer({"status": "error", "errorType": "tagSearchUnavailable",
                                      "message": "tagSearchUnavailable", "requestId": request_id}, 503),
                              "tagSearchUnavailable")
        except Exception as exc:  # noqa: BLE001
            message = error_message(exc)
            await report("upstreamUnreachable", message, 500)
            return await done(error_response(message, 500, request_id), "upstreamUnreachable")

    # --- areas and geocode ------------------------------------------------------------------------------------------
    def nominatim_url(self) -> str:
        return ((self.env.get("NOMINATIM_API") or "").strip() or (self.env.get("NEXT_PUBLIC_NOMINATIM_API") or "").strip())

    async def nominatim(self, q: str, extra: dict[str, str], cache_key: str) -> bytes:
        """A search of Nominatim: cached for an hour (500 names), one call a second, with the app's User-Agent. Raises
        `AreaLookupError`."""
        name = q.strip()
        if not name or len(name) > 300:
            raise AreaLookupError("badQuery", 400)
        base = self.nominatim_url()
        if not base:
            raise AreaLookupError("geocoderNotConfigured", 503)
        key = cache_key + name.lower()
        hit = self._area_cache.get(key)
        if hit and time.time() - hit[0] < 3600:
            return hit[1]
        if self._area_lock is None:
            self._area_lock = asyncio.Lock()
        async with self._area_lock:  # one call at a time, a second apart
            wait = self._area_last + 1.0 - time.time()
            if wait > 0:
                await asyncio.sleep(wait)
            self._area_last = time.time()
        params = urllib.parse.urlencode({"q": name, "format": "json", "accept-language": "en", **extra})
        try:
            async with self.client() as client:
                response = await client.get("%s?%s" % (base, params), headers={"User-Agent": USER_AGENT}, timeout=30,
                                                follow_redirects=True)
            if response.status_code >= 300:
                raise AreaLookupError("geocoderFailed", 502)
            json.loads(response.content)
        except AreaLookupError:
            raise
        except Exception as exc:  # noqa: BLE001 - what threw in the website's `fetch` and `.json()` was a 502 there
            raise AreaLookupError("geocoderFailed", 502) from exc
        self._area_cache[key] = (time.time(), response.content)
        if len(self._area_cache) > 500:
            self._area_cache.pop(next(iter(self._area_cache)))
        return response.content

    def client(self):
        if self._http is not None:
            return self._http()
        import httpx
        return httpx.AsyncClient()

    async def areas(self, headers: Mapping[str, str], query: str) -> Response:
        session = self.session_of(headers)
        if not session:
            return unauthenticated()
        q = _param(query, "q") or ""
        try:
            body = await self.nominatim(q, {"polygon_geojson": "1", "addressdetails": "1"}, "")
            return Response(content=body, status_code=200, media_type="application/json")
        except Exception as exc:  # noqa: BLE001
            status = exc.status if isinstance(exc, AreaLookupError) else 502
            message = str(exc) if isinstance(exc, AreaLookupError) else "geocoderFailed"
            return answer({"status": "error", "errorType": message, "message": message}, status)

    async def geocode(self, query: str) -> Response:
        address = _param(query, "address")
        if not address:
            return answer({"status": "error", "message": "address parameter is required"}, 400)
        if (self.env.get("GEOCODER") or "").strip().lower() == "nominatim":
            try:
                hits = json.loads(await self.nominatim(address, {"limit": "10"}, "place:"))
                return answer({"type": "FeatureCollection", "features": places_of(hits)})
            except Exception as exc:  # noqa: BLE001
                status = exc.status if isinstance(exc, AreaLookupError) else 502
                return answer({"status": "error", "message": "Geocoding request failed"}, status)
        try:
            params = urllib.parse.urlencode({
                "key": self.env.get("MAPTILER_KEY") or "", "language": "en", "limit": "10",
                "types": "region,subregion,county,joint_municipality,joint_submunicipality,municipality,"
                         "municipal_district,locality"})
            async with self.client() as client:
                response = await client.get("https://api.maptiler.com/geocoding/%s.json?%s"
                                            % (urllib.parse.quote(address, safe="-_.!~*'()"), params), timeout=30,
                                            follow_redirects=True)
            if response.status_code >= 300:
                try:
                    error = response.json()
                except ValueError:
                    error = {}
                text = error.get("message") if isinstance(error, dict) and truthy(error.get("message")) else "Geocoding request failed"
                return answer({"status": "error", "message": text}, response.status_code)
            return Response(content=response.content, status_code=200, media_type="application/json")
        except Exception:  # noqa: BLE001
            return answer({"status": "error", "message": "An unexpected error occurred"}, 500)

    # --- the chat's model name and the health report ------------------------------------------------------------------
    def chat_model(self) -> Response:
        """The language model's name for the note above the chat, before the first answer, and whether photo search is on
        (the attach button shows only when this says `imageUpload: true`): no sign-in needed, nothing else is passed on, and
        nothing (no model, no photo search: the button stays hidden, the safer default) when the chat is not the transform path
        or cannot say."""
        nothing = Response(content=b'{"model":null,"imageUpload":false}', media_type="application/json",
                           headers={"Cache-Control": "no-store"})
        if not self.chat_path():
            return nothing
        try:
            from ..chat import main as chat_main

            body = chat_main.health()
        except Exception:  # noqa: BLE001
            return nothing
        model = body.get("model")
        model = model if isinstance(model, str) and MODEL_NAME.match(model) else None
        return Response(content=(stringify({"model": model, "imageUpload": body.get("image_upload") == "on"}) or "").encode(),
                        media_type="application/json", headers={"Cache-Control": "public, max-age=300"})

    async def health(self, headers: Mapping[str, str], query: str) -> Response:
        deep = _param(query, "deep") == "1"
        required = self.env.get("HEALTH_TOKEN")
        if deep and required:
            given = _param(query, "token")
            if given is None:
                given = headers.get("x-health-token", "")
            if given != required:
                return Response(content=b'{"status":"error","message":"invalid or missing health token"}',
                                status_code=401, media_type="application/json", headers={"Cache-Control": "no-store"})
        started = time.monotonic()
        checks: dict[str, dict] = {"database": await self.timed(self.check_database)}
        if deep:
            results = await asyncio.gather(self.timed(self.check_nlp), self.timed(self.check_osm))
            checks["nlpApi"], checks["osmApi"] = results
        stores = None
        try:
            stores = await asyncio.wait_for(run_in_threadpool(lambda: self.web.store.store_statuses(self.web.store.database())), 5)
        except Exception:  # noqa: BLE001
            stores = None
        ok = all(c["ok"] for c in checks.values())
        commit = self.env.get("VERCEL_GIT_COMMIT_SHA")
        now = self.web.now()
        report: dict[str, Any] = {
            "status": "ok" if ok else "degraded", "mode": "deep" if deep else "shallow",
            "commit": commit[:7] if commit is not None else UNDEFINED,
            "timestamp": now.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (now.microsecond // 1000),
            "durationMs": round((time.monotonic() - started) * 1000), "checks": checks}
        if stores:
            report["stores"] = stores
        return Response(content=(stringify(report) or "").encode(), status_code=200 if ok else 503,
                        media_type="application/json", headers={"Cache-Control": "no-store"})

    async def timed(self, check: Callable[[], Any]) -> dict:
        started = time.monotonic()
        try:
            detail = await asyncio.wait_for(check(), timeout=HEALTH_TIMEOUT)
            out = {"ok": True, "latencyMs": round((time.monotonic() - started) * 1000)}
            if detail is not None:
                out["detail"] = detail
            return out
        except asyncio.TimeoutError:
            return {"ok": False, "latencyMs": round((time.monotonic() - started) * 1000),
                    "detail": "no response within %dms" % (HEALTH_TIMEOUT * 1000)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "latencyMs": round((time.monotonic() - started) * 1000), "detail": error_message(exc)}

    async def check_database(self) -> str:
        def ping() -> str:
            self.web.store.database().command({"ping": 1})
            return "ping ok"

        return await run_in_threadpool(ping)

    async def check_nlp(self) -> str:
        """The NLP's own checks (its LLM hub, its tag search), from the API's report: the other modules' checks do not turn it
        red, as they did not turn the NLP's own `/health` red."""
        ctx = self._ctx()
        if ctx is None:
            raise RuntimeError("the NLP module is not part of this API")
        report, _ = await ctx.health.report(ctx.settings().health_timeout)
        section = (report.get("modules") or {}).get("nlp")
        if section is None:
            raise RuntimeError("the NLP module is not part of this API")
        if section.get("status") != "ok":
            bad = [f"{name}: {c.get('detail', '')}" for name, c in (section.get("checks") or {}).items() if not c.get("ok")]
            raise RuntimeError("/health returned 503: %s" % "; ".join(bad))
        return "/health: " + (json.dumps(section, separators=(",", ":"))[:300])

    async def check_osm(self) -> str:
        """Validates a tiny known-good query: cheap, no LLM, and a real code path."""
        query = {"area": {"type": "bbox", "bbox": [6.9, 50.9, 7.05, 50.97]},
                 "nodes": [{"id": 0, "type": "nwr", "filters": [{"or": [{"key": "shop", "operator": "=", "value": "bakery"}]}],
                            "name": "bakery"}], "edges": []}
        status, body = await self.run_query("/validate-spot-query", query)
        if not 200 <= status < 300:
            raise RuntimeError("validate-spot-query returned %d" % status)
        try:
            parsed = json.loads(body)
        except ValueError:
            parsed = None
        if not (isinstance(parsed, dict) and parsed.get("status") == "success"):
            raise RuntimeError("unexpected body: %s" % json.dumps(parsed)[:200])
        return "validate-spot-query ok"


HEALTH_TIMEOUT = 5.0
USER_AGENT = "spot-frontend/1.0 (+https://findthatspot.io)"


class AreaLookupError(Exception):
    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


def _param(query: str, name: str) -> str | None:
    """`searchParams.get(name)`: the first value, or None."""
    for key, value in urllib.parse.parse_qsl(query, keep_blank_values=True, errors="replace"):
        if key == name:
            return value
    return None


def places_of(hits: Any) -> list[dict]:
    """Places in the shape /api/geocode answers with (MapTiler's features), from Nominatim: the box, the centre and the name
    of each hit, without outlines."""
    import math

    out = []
    for index, hit in enumerate(hits if isinstance(hits, list) else []):
        def number(value: Any) -> float:
            try:
                return float(value)
            except (TypeError, ValueError):
                return math.nan

        box = [number(v) for v in (hit.get("boundingbox") or [])[:4]]
        south, north, west, east = (box + [math.nan] * 4)[:4]
        lat, lon = number(hit.get("lat")), number(hit.get("lon"))
        if not all(math.isfinite(v) for v in (south, north, west, east, lat, lon)):
            continue
        display = hit.get("display_name") or ""
        out.append({"id": "nominatim.%s.%s" % (hit.get("osm_type") or "x", hit["osm_id"] if hit.get("osm_id") is not None else index),
                    "type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "center": [lon, lat],
                    "bbox": [west, south, east, north], "place_name": display, "place_name_en": display,
                    "place_type": [hit.get("type") or "place"], "text": hit.get("name") or display.split(",")[0],
                    "relevance": hit.get("importance") if hit.get("importance") is not None else 0, "properties": {}})
    return out


def router(upstream: Callable[[], Upstream]) -> APIRouter:
    api = APIRouter()

    async def run(work, *args) -> Response:
        try:
            return await work(*args)
        except Crash:
            return crashed()
        except Exception:  # noqa: BLE001 - anything else that threw: Next's 500 as well
            log.exception("a website route failed")
            return crashed()

    @api.post("/api/transformSentence", include_in_schema=False)
    async def transform(request: Request) -> Response:
        return await run(upstream().transform, headers_of(request), await request.body())

    @api.post("/api/queryOSM", include_in_schema=False)
    async def query_osm(request: Request) -> Response:
        return await run(upstream().proxy_query, "/api/queryOSM", "/run-spot-query", headers_of(request), await request.body())

    @api.post("/api/validateQuery", include_in_schema=False)
    async def validate_query(request: Request) -> Response:
        return await run(upstream().proxy_query, "/api/validateQuery", "/validate-spot-query", headers_of(request),
                         await request.body())

    @api.get("/api/areas", include_in_schema=False)
    async def areas(request: Request) -> Response:
        return await run(upstream().areas, headers_of(request), request.scope.get("query_string", b"").decode("latin-1"))

    @api.get("/api/geocode", include_in_schema=False)
    async def geocode(request: Request) -> Response:
        return await run(upstream().geocode, request.scope.get("query_string", b"").decode("latin-1"))

    @api.get("/api/chatModel", include_in_schema=False)
    async def chat_model(request: Request) -> Response:
        async def work() -> Response:
            return upstream().chat_model()

        return await run(work)

    @api.get("/api/health", include_in_schema=False)
    async def health(request: Request) -> Response:
        return await run(upstream().health, headers_of(request), request.scope.get("query_string", b"").decode("latin-1"))

    gets = {"/api/areas": areas, "/api/geocode": geocode, "/api/chatModel": chat_model, "/api/health": health}
    for path in PATHS:
        own = {m for route in api.routes if route.path == path for m in route.methods}
        api.add_api_route(path, other_methods(own, gets.get(path)), include_in_schema=False,
                          methods=[m for m in ("GET", "HEAD", "OPTIONS", "POST", "PUT", "DELETE", "PATCH") if m not in own])
    return api
