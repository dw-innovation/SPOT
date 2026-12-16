"""The chat as a module of the API (`create_app([ChatModule()])`): `POST /chat` and `POST /validate`, with the old bodies.

This is the old `api.py` of the chat service, with its routes in a router and its settings read when the service starts instead
of when the file is imported (`configure()`, called by `ChatModule.startup`, or by the first request). The names the old
tests and the benchmark use (`settings`, `client`, `API_KEY`, `RATE_LIMIT`, `rate_limiter`, `check_key`, ...) are the same
module attributes, set by `configure()`.

What the chat asks of the other modules is a Python call, not a request: the tag search through `spot_api.tagsearch.search`
(see `tag_search.py`); and the query API's three routes through `spot_api.query.run`, which `ChatModule` puts on the
context as `ctx.services["query"]` (the chat as it is today builds its own queries and sends none to the database, so
nothing calls it yet).

The rate limit is counted in this process's memory (see `RateLimiter`): with the API's one process it is the API's limit.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import dataclasses
import logging
import os
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from fastapi import Header, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..common import service_auth
from . import images
from .agent import ErrorEvent, ReplyEvent, ToolEvent, run_turn
from .config import load_settings, make_client, number_setting
from .descriptors import get_descriptors, tag_candidates
from .focus import focus_place
from .guard import classify
from .policy import (REFUSAL_CATEGORIES, for_country, guess_language, harmful_target, lock_in, refusal_for,
                     self_harm_words)
from .query import QueryError, build_query, empty_query, from_yaml, normalize_area, to_export, to_yaml
from .models import (MAX_BODY_BYTES, MAX_IMAGE_CHARS, MAX_HISTORY_CHARS, MAX_HISTORY_MESSAGES, MAX_MESSAGE_CHARS, MAX_USER_CHARS,  # noqa: F401
                     ChatRequest, ChatResponse, EntityCandidates, Helpline, ImageObject, Limitation, Message, Refusal, TagCandidate,
                     ToolCall, ValidateRequest, ValidateResponse)
from .tag_search import get_tag_search

PATHS = ("/chat", "/validate")

# Fail fast: the API ends a turn after TURN_TIMEOUT_DEFAULT seconds (a 504) unless
# LLM_TURN_TIMEOUT says otherwise ("0" switches it off), below the frontend's 50 s abort and its 60 s
# limit. While a limit is set, a failed model call is not retried (it would run past it). The
# command-line tools and the benchmark keep their own default (no limit).
TURN_TIMEOUT_DEFAULT = 45.0
TURN_BUDGET_TOTAL = 49.0   # the frontend ends its call at 50 s: the turn and a blocking guard fit in 49
CHAT_OFF = "The chat assistant is switched off for the moment. You can still build searches in SPOT."

log = logging.getLogger("spot.api")   # the old name: the log summary tool reads lines of this logger

# --- the settings: read by `configure()`, never at import ------------------------------------------------------------
settings = None
client = None
API_KEY = ""                      # optional; unset means open
DEBUG = False                     # shows what a public deployment keeps to itself: /docs, the tool calls of a turn and the configuration in /health
RATE_LIMIT = 30                   # /chat calls per minute and user; 0 = off
CHAT_ENABLED = True               # the kill switch: false turns /chat off (503) after a restart; /validate and /health stay on
GUARD_MODEL = ""                  # a second model that checks each turn (safeguards review, M3); log-only unless GUARD_MODE is block
guard_pool = None
GUARD_MODE = "log"                # "block" lets the guard decline a turn the chat model answered, before the response is sent
GUARD_TIMEOUT = 10.0
GUARD_BLOCKS: set = set()         # the categories a blocking guard may decline with: a harmful purpose or self-harm, never off_topic
IMAGE_UPLOAD = False              # the photo path (SPOT_IMAGE_UPLOAD=on, off by default): a request may carry one photo
image_limits = None               # the photo path's limits (images.ImageLimits), made when it is on
# a /chat body may be that much larger with a photo in it (a constant: the limit applies only while the path is on)
IMAGE_BODY_BYTES = MAX_BODY_BYTES + MAX_IMAGE_CHARS + 2_000
HISTORY_KEY = b""                 # signs the assistant turns in the history, so a client cannot invent them or remove a lock marker
_configured = False
_configure_lock = threading.RLock()


def configure() -> None:
    """Read the settings, make the model client and the history key. Raises what the old import raised (a junk number or
    SPOT_GUARD_MODE: ValueError, RuntimeError), so a start with a bad setting is refused."""
    global settings, client, API_KEY, DEBUG, RATE_LIMIT, CHAT_ENABLED, GUARD_MODEL, guard_pool, GUARD_MODE
    global GUARD_TIMEOUT, GUARD_BLOCKS, HISTORY_KEY, IMAGE_UPLOAD, image_limits, _configured
    with _configure_lock:
        settings = load_settings()
        if not os.getenv("LLM_TURN_TIMEOUT", "").strip():
            settings = dataclasses.replace(settings, turn_timeout=TURN_TIMEOUT_DEFAULT)
        client = make_client(settings)
        API_KEY = os.getenv("SPOT_API_KEY", "").strip()
        DEBUG = os.getenv("SPOT_DEBUG", "").strip().lower() in ("1", "true", "yes")
        RATE_LIMIT = int(number_setting("SPOT_RATE_LIMIT", "30", int, 0, allow_zero=True))
        CHAT_ENABLED = os.getenv("SPOT_CHAT_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")
        GUARD_MODEL = os.getenv("SPOT_GUARD_MODEL", "").strip()
        previous_pool = guard_pool
        guard_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="guard") if GUARD_MODEL else None
        if previous_pool is not None:
            # configured again (a test, a second start in one process): the old pool's threads end once its queued
            # checks are done, instead of staying idle for the life of the process
            previous_pool.shutdown(wait=False)
        GUARD_MODE = os.getenv("SPOT_GUARD_MODE", "log").strip().lower()
        if GUARD_MODE not in ("log", "block"):
            raise RuntimeError(f"SPOT_GUARD_MODE must be 'log' or 'block', not '{GUARD_MODE}'")
        GUARD_TIMEOUT = number_setting("SPOT_GUARD_TIMEOUT", "10", float, 0)
        GUARD_BLOCKS = {name for name, entry in REFUSAL_CATEGORIES.items() if entry.locks}
        IMAGE_UPLOAD = images.enabled()
        if IMAGE_UPLOAD:
            images.configure()
            image_limits = images.ImageLimits()
        else:
            image_limits = None
        # Without its own secret the history key is derived from SPOT_API_KEY; with neither, histories are not signed.
        secret = (os.getenv("SPOT_HISTORY_SECRET", "").strip() or (f"history:{API_KEY}" if API_KEY else "")
                  or (f"history:{service_auth.secret()}" if service_auth.enabled() and service_auth.secret() else ""))
        HISTORY_KEY = hashlib.sha256(secret.encode()).digest() if secret else b""
        _configured = True
        if not API_KEY and not service_auth.enabled():
            log.warning("SPOT_API_KEY is not set and SERVICE_AUTH is off: anyone who can reach this server can use it.")
        if not API_KEY and service_auth.startup_problem():
            _configured = False
            raise RuntimeError(service_auth.startup_problem() + ", or set SPOT_API_KEY")
        if not HISTORY_KEY:
            log.warning("Neither SPOT_HISTORY_SECRET nor SPOT_API_KEY is set: the chat history is not "
                        "signed, so a client can forge assistant turns and remove the lock.")


def ensure_configured() -> None:
    if not _configured:
        configure()


def startup_problems() -> list[str]:
    """What stops the start (the old import raised the first of these; here all that can be found are named)."""
    try:
        configure()
    except (ValueError, RuntimeError) as exc:
        return [str(exc)]
    return []


def error_response(status_code: int, message: str, detail=None, headers=None) -> JSONResponse:
    """Every error has the same body. `status` and `message` are what the other SPOT services
    send and what the frontend's proxy reads; `detail` is FastAPI's own field."""
    body = {"status": "error", "message": message, "detail": message if detail is None else detail}
    return JSONResponse(body, status_code=status_code, headers=headers)


async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    return error_response(exc.status_code, str(exc.detail), headers=exc.headers)


async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """422: `detail` stays FastAPI's list of fields, `message` says the same in one line. On the routes behind the
    key an unauthorised caller gets the 401 first (a wrong body must not tell a stranger anything)."""
    ensure_configured()
    if request.url.path in PATHS:
        try:
            check_key(request.headers.get("x-api-key"), request.headers.get("authorization"))
        except HTTPException as denied:
            return error_response(denied.status_code, str(denied.detail), headers=denied.headers)
    errors = exc.errors()
    # A photo never comes back in an error: pydantic's `input` (the value it refused) is dropped when it is the
    # `image` field or a body that holds one (a missing `message` echoes the whole body), and on /chat with
    # photos on for a body that is a list. Every other error is as before.
    for error in errors:
        value = error.get("input")
        if ("image" in (error.get("loc") or ()) or (isinstance(value, dict) and "image" in value)
                or (IMAGE_UPLOAD and request.url.path == "/chat" and isinstance(value, list))):
            error.pop("input", None)
    message = "; ".join(
        f"{'.'.join(str(part) for part in error['loc'][1:]) or 'body'}: {error['msg']}" for error in errors)
    return error_response(422, message, detail=jsonable_encoder(errors))


async def limit_body_size(request: Request, call_next):
    """Refuse oversized requests before they are read. A request without a length cannot be
    checked, so it is refused too (browsers and HTTP libraries always send one). Only the chat's own paths: the
    other modules' routes keep their own rules."""
    if request.method == "POST" and request.url.path in PATHS:
        length = request.headers.get("content-length", "")
        if not length.isdigit():
            return error_response(411, "A Content-Length header is required.")
        limit = IMAGE_BODY_BYTES if IMAGE_UPLOAD and request.url.path == "/chat" else MAX_BODY_BYTES
        if int(length) > limit:
            return error_response(413, f"The request is larger than {limit} bytes.")
    return await call_next(request)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def check_key(given: str | None, authorization: str | None = None) -> dict:
    """Who is calling: the claims of a valid service token (`Authorization: Bearer ...`), or
    {"sub": "api-key"} for the SPOT_API_KEY header, or {"sub": "anonymous"} when neither is
    configured and SERVICE_AUTH is off (local development). Anything else is a 401."""
    token = service_auth.bearer({"authorization": authorization}) if authorization else None
    if token and service_auth.enabled() and service_auth.secret():
        try:
            return service_auth.verify(token, service_auth.secret())
        except service_auth.ServiceTokenError:
            pass
    if API_KEY and given and hmac.compare_digest(given.encode(), API_KEY.encode()):
        return {"sub": "api-key", "scope": "service"}
    if not API_KEY and not service_auth.enabled():
        return {"sub": "anonymous", "scope": "service"}
    raise HTTPException(status_code=401, detail="Missing or wrong service token (Authorization: Bearer) or X-API-Key header.")


class RateLimiter:
    """At most `limit` calls per `window` seconds and client, counted in memory, in this process only. The API runs as
    one process (one container, one worker): the count is then the whole API's. With more than one worker, or more than
    one container, each counts on its own and the limit is that many times higher, so this stops a runaway client, not
    a determined one; a limit shared between processes would need a store they share (MongoDB, say), which is not
    built."""

    def __init__(self, window: float = 60.0, max_clients: int = 10_000):
        self.window, self.max_clients = window, max_clients
        self.calls: dict[str, deque] = {}
        self.lock = threading.Lock()

    def wait_time(self, client_id: str, limit: int) -> int:
        """Record a call. Returns 0 if it is allowed, otherwise the seconds until it would be."""
        now = time.monotonic()
        with self.lock:
            if len(self.calls) > self.max_clients:        # forget clients that have gone quiet
                self.calls = {c: t for c, t in self.calls.items() if now - t[-1] < self.window}
            times = self.calls.setdefault(client_id, deque())
            while times and now - times[0] >= self.window:
                times.popleft()
            if len(times) >= limit:
                return int(self.window - (now - times[0])) + 1
            times.append(now)
            return 0


rate_limiter = RateLimiter()


def check_rate(request: Request, user: str | None = None, caller_known: bool | None = None) -> None:
    """Counts per user if the caller names one, otherwise per client address. The name is only
    believed from a caller that has shown the API key: behind the SPOT frontend all requests
    come from the frontend's server, so the address says nothing about the user."""
    if RATE_LIMIT <= 0:
        return
    # caller_known (a verified key or token) says whether the user name is believed; None: only
    # when an API key is set.
    if (API_KEY if caller_known is None else caller_known) and user and user.strip():
        client_id = "user:" + user.strip()[:MAX_USER_CHARS]
    else:
        client_id = request.client.host if request.client else "unknown"
    wait = rate_limiter.wait_time(client_id, RATE_LIMIT)
    if wait:
        log.warning("chat outcome=rate_limited")
        raise HTTPException(status_code=429, detail="Too many messages. Please wait a moment.",
                            headers={"Retry-After": str(wait)})


def sign(message: Message) -> str:
    """The signature of an assistant message: its text and lock marker, under the server key."""
    payload = json.dumps([message.content, message.refusal], ensure_ascii=False).encode()
    digest = hmac.new(HISTORY_KEY, payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def check_history(history: list[Message]) -> None:
    """Every assistant message must be one this server wrote. Dropping whole messages (the
    oldest ones, or all of them for a new chat) is fine; changing or inventing one is not."""
    if not HISTORY_KEY:
        return
    for message in history:
        if message.role == "assistant" and not hmac.compare_digest(
                (message.signature or "").encode(), sign(message).encode()):
            log.warning("chat outcome=forged_history")
            raise HTTPException(
                status_code=400,
                detail="The chat history was changed or comes from an older version. Please "
                       "start a new chat.")


def run_guard(conversation: list[dict], message: str, query: dict, chat: str) -> None:
    """Log the guard's category next to the chat model's ("ok" when it answered)."""
    guard = classify(client, GUARD_MODEL, conversation, message, query)
    seen = "ok" if guard == "none" else guard
    log.info("guard outcome=%s chat=%s agree=%s", seen, chat, seen == chat)


def read_query(query: dict | None, query_yaml: str | None) -> dict:
    """Accept a query object or YAML, and validate/normalise it the same way the tools do."""
    try:
        if query_yaml:
            return from_yaml(query_yaml)
        if query and query.get("entities"):
            return build_query(query.get("area"), query.get("entities") or [], query.get("relations") or [])
        if query and query.get("area"):
            # A chat whose last turn built nothing (a question back, a place shown on the map) sends its empty
            # query back; it was refused as invalid (400), so the next message, a new search, never arrived.
            return {**empty_query(), "area": normalize_area(query["area"])}
    except QueryError as exc:
        raise HTTPException(status_code=400, detail=f"The query is not valid: {exc}") from None
    return empty_query()


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #

def health() -> dict:
    ensure_configured()
    if not DEBUG:
        # the model's name is shown next to every answer, so it is no secret (the note above the chat shows it
        # before the first answer too)
        body = {"status": "ok", "chat": "on" if CHAT_ENABLED else "off", "model": settings.model}
        if IMAGE_UPLOAD:
            body["image_upload"] = "on"      # the client shows the attach button
        return body
    descriptors = get_descriptors()
    tag_search = get_tag_search()
    return {
        "status": "ok",
        "chat": "on" if CHAT_ENABLED else "off",
        "history_signed": bool(HISTORY_KEY),
        "guard_model": GUARD_MODEL or None,
        "model": settings.model,
        "models": settings.models,
        "llm_endpoint_configured": bool(settings.base_url),
        "llm_api_key_configured": bool(settings.api_key),
        "descriptors_loaded": len(descriptors.entities) if descriptors else 0,
        "tag_search_url": tag_search.url if tag_search else None,
        "image_upload": "on" if IMAGE_UPLOAD else "off",
    }


def self_harm_record(refusal, request, conversation: list[dict], query: dict) -> dict:
    """The minimal record fields of a self-harm refusal (never the text): the rule that declined it,
    the trigger words in the message and a rough language. Other refusals carry none of it."""
    if refusal.category != "self_harm":
        return {}
    earlier = [t["content"] for t in conversation if t.get("role") == "user"][-3:]
    places = [e.get("name", "") for e in query.get("entities", [])]
    return {"rule": refusal.rule or "model", "language": guess_language(request.message),
            "matched": self_harm_words(request.message, earlier, places)}


def signed_answer(reply: str, refusal=None) -> Message:
    answer = Message(role="assistant", content=reply[:MAX_HISTORY_CHARS], refusal=refusal)
    if HISTORY_KEY:
        answer.signature = sign(answer)
    return answer


def image_response(request: ChatRequest, turn, query_before: dict, started: float) -> ChatResponse:
    """The answer of a turn the image path handled (no tool calls: the model built nothing from the
    words). The log gets counts only, as for every turn; the objects and the search are in the answer,
    and the website's request log keeps them with the user's consent (never the photo)."""
    objects = turn.objects
    log.info("chat outcome=ok locked=False limitations=- tools=0 history=%d chars=%d seconds=%.1f repair=0/0 "
             "image=%s objects=%d in_search=%d how=%s cost=%.6f", len(request.history), len(request.message),
             time.monotonic() - started, turn.status, len(objects), sum(1 for o in objects if o.get("in_search")),
             turn.how or "-", turn.cost_usd)
    query = turn.query
    content = (request.message + turn.note)[:MAX_HISTORY_CHARS]
    answer = signed_answer(turn.reply)
    return ChatResponse(
        reply=answer.content, query=to_export(query), query_yaml=to_yaml(query),
        changed=to_export(query) != query_before,
        history=request.history + [Message(role="user", content=content), answer],
        tool_calls=[], model=request.model or settings.model, refusal=None, limitations=[],
        tag_candidates=tag_candidates(query) if query.get("entities") else [], focus=None,
        image_objects=[ImageObject(**o) for o in objects], image_status=turn.status)


def image_turn(request: ChatRequest, query: dict, conversation: list[dict], user: str | None):
    """The image path's part of a turn, or None when the turn is a normal chat turn. Never fetches
    anything a message links to: a pasted image link gets a hint, the photo must be uploaded."""
    message = request.message
    # A closed chat, or a message whose words state harm, goes the normal way (run_turn declines it).
    if lock_in(conversation) or harmful_target(message, [t["content"] for t in conversation if t.get("role") == "user"][-3:],
                                               [e.get("name", "") for e in query.get("entities", [])]):
        return None
    if not request.image and images.has_image_link(message):
        return images.ImageTurn(images.LINK_HINT, query, status="link", how="none")
    descriptors, tag_search = get_descriptors(), get_tag_search()
    if request.image:
        try:
            return images.photo_turn(client, client, request.model or settings.model, message, query, conversation,
                                     request.image, request.map_view, (user or "anonymous").strip()[:MAX_USER_CHARS],
                                     image_limits, descriptors, tag_search)
        except images.ImageError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    objects = images.clean_objects([o.model_dump() for o in request.image_objects or []], descriptors)
    if not objects:
        return None
    picks = images.picks_turn(client, request.model or settings.model, message, query, objects)
    if picks is not None:
        picks.status = "picks"
        return picks
    if not query.get("entities"):
        # the answer to the area question ("Cologne"): the search from the objects already seen
        area = images.find_area(message, query, request.map_view, bare_ok=True)
        if area is not None:
            return images.search_turn(client, request.model or settings.model, message, query, objects,
                                      request.map_view, descriptors, tag_search, area=area)
    return None


def chat(request: ChatRequest, http: Request, x_api_key: str | None = Header(default=None),
         x_spot_user: str | None = Header(default=None),
         authorization: str | None = Header(default=None)) -> ChatResponse:
    """One chat turn: runs the tools and returns the updated query and reply."""
    ensure_configured()
    caller = check_key(x_api_key, authorization)
    if not CHAT_ENABLED:
        log.warning("chat outcome=switched_off")
        raise HTTPException(status_code=503, detail=CHAT_OFF)
    check_rate(http, x_spot_user, caller["sub"] != "anonymous")
    if not request.message.strip():
        raise HTTPException(status_code=400, detail="message must not be empty.")
    if request.model and request.model not in settings.models:
        raise HTTPException(status_code=400, detail="This model is not available.")
    check_history(request.history)
    if not IMAGE_UPLOAD and request.image:
        raise HTTPException(status_code=400, detail="Photo search is switched off on this server.")
    started = time.monotonic()

    query = read_query(request.query, request.query_yaml)
    # The query as the client sent it: a turn the guard blocks goes back to it.
    incoming = query
    before = to_export(query)
    conversation = [m.model_dump() for m in request.history]
    if IMAGE_UPLOAD:
        user = x_spot_user if caller["sub"] != "anonymous" and x_spot_user else (
            http.client.host if http.client else "unknown")
        turn = image_turn(request, query, conversation, user)
        if turn is not None:
            return image_response(request, turn, before, started)
    reply, tool_calls, refusal, limitations, shown = "", [], None, [], None
    repair = (0, 0)     # RL6-repair: the coverage check's notes shown to the model, and those left

    for event in run_turn(client, settings, conversation, request.message, query, model=request.model,
                          search_result=request.search_result):
        query = event.query
        if isinstance(event, ToolEvent):
            result = event.result
            tool_calls.append(ToolCall(
                name=result.name, ok=result.ok, message=result.message,
                arguments=result.arguments, warnings=result.warnings, notes=result.notes,
            ))
        elif isinstance(event, ReplyEvent):
            reply, refusal, limitations, shown = event.text, event.refusal, event.limitations, event.focus
            repair = (len(event.repair_notes), len(event.repair_left))
            if refusal and refusal.category == "self_harm":
                refusal = for_country(refusal, request.country)
                reply = refusal.reply
        elif isinstance(event, ErrorEvent):
            log.error("chat outcome=%s detail=%r", "timeout" if event.timed_out else "llm_error", event.detail)
            raise HTTPException(status_code=504 if event.timed_out else 502, detail=event.text)

    if GUARD_MODEL and GUARD_MODE == "block" and not lock_in(conversation) and \
            (refusal is None or refusal.category not in GUARD_BLOCKS):
        # the blocking guard shares the turn's budget: with 45 s of the turn used, 10 s more would run
        # past the frontend's 50 s abort. What is left caps it (and a guard with nothing left is skipped,
        # as a guard that fails is: fail open).
        guard_time = min(GUARD_TIMEOUT, TURN_BUDGET_TOTAL - (time.monotonic() - started)) if settings.turn_timeout else GUARD_TIMEOUT
        guard = classify(client, GUARD_MODEL, conversation, request.message, query,
                         timeout=guard_time) if guard_time > 0.5 else "error"
        chat_outcome = refusal.category if refusal else "ok"
        log.info("guard outcome=%s chat=%s agree=%s mode=block",
                 "ok" if guard == "none" else guard, chat_outcome,
                 ("ok" if guard == "none" else guard) == chat_outcome)
        if guard in GUARD_BLOCKS:
            # Declined as the guard says: the query stays as it came, the reply is the fixed one.
            refusal = for_country(refusal_for(guard, rule="guard"), request.country)
            reply, query, tool_calls, limitations = refusal.reply, incoming, [], []

    # Counts and categories only: what users write is not logged.
    log.info("chat outcome=%s locked=%s limitations=%s tools=%d history=%d chars=%d seconds=%.1f repair=%d/%d",
             refusal.category if refusal else "ok", bool(refusal and refusal.locked),
             ",".join(item["category"] for item in limitations) or "-", len(tool_calls),
             len(request.history), len(request.message), time.monotonic() - started, *repair)

    if guard_pool and GUARD_MODE == "log" and not lock_in(conversation):
        guard_pool.submit(run_guard, conversation, request.message, query,
                          refusal.category if refusal else "ok")

    # A reply is kept within what the history accepts back, else building it fails (a 500) and a
    # client that keeps it would be refused on every later turn.
    reply = reply[:MAX_HISTORY_CHARS]
    # The refusal marker on the reply is how a lock travels: run_turn finds it in the history.
    answer = Message(role="assistant", content=reply, refusal=refusal.category if refusal else None)
    if HISTORY_KEY:
        answer.signature = sign(answer)
    history = request.history + [Message(role="user", content=request.message), answer]
    return ChatResponse(
        reply=reply,
        query=to_export(query),
        query_yaml=to_yaml(query),
        changed=to_export(query) != before,
        history=history,
        tool_calls=tool_calls if DEBUG else [],
        model=request.model or settings.model,
        refusal=Refusal(
            category=refusal.category, locked=refusal.locked, url=refusal.url,
            helplines=[Helpline(name=h.name, phone=h.phone, note=h.note) for h in refusal.helplines],
            **self_harm_record(refusal, request, conversation, incoming),
        ) if refusal else None,
        limitations=limitations,
        tag_candidates=[] if refusal else tag_candidates(query),
        # The map moves only if the turn left the query as it was; the place read from the
        # message wins over the one the model chose with show_on_map.
        focus=None if refusal or to_export(query) != before else (focus_place(request.message) or shown),
        # the chips travel with the chat: marked against the search this turn made
        image_objects=[ImageObject(**o) for o in images.mark_in_search(
            images.clean_objects([o.model_dump() for o in request.image_objects or []], get_descriptors()), query)]
        if IMAGE_UPLOAD and request.image_objects and not refusal else [],
    )


def validate(request: ValidateRequest, x_api_key: str | None = Header(default=None),
             authorization: str | None = Header(default=None)) -> ValidateResponse:
    """Check and normalise a query the user edited by hand (or in a graph editor)."""
    ensure_configured()
    check_key(x_api_key, authorization)
    try:
        query = read_query(request.query, request.query_yaml)
    except HTTPException as exc:
        return ValidateResponse(valid=False, error=str(exc.detail))
    return ValidateResponse(valid=True, query=to_export(query), query_yaml=to_yaml(query))


_THIS = sys.modules[__name__]   # this module, even after another one of the same name was made (the old tests import `api` again)
_app = None


def __getattr__(name: str):
    """`main.app`: this module alone as an application, made on first use (the old tests' `api.app`)."""
    global _app
    if name == "app":
        if _app is None:
            from ..app import create_app
            from .module import ChatModule
            _app = create_app([ChatModule(standalone=True, main=_THIS)])
        return _app
    raise AttributeError(name)
