"""HTTP API for the SPOT query builder.

The server keeps no state: every request carries the current query and the chat
history, and gets the updated ones back. Run it with

    uvicorn api:app --host 0.0.0.0 --port 8000

See API.md for the request and response format.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import dataclasses
import logging
import os
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from spot_chat.agent import ErrorEvent, ReplyEvent, ToolEvent, run_turn
from spot_chat.config import load_settings, make_client, number_setting
from spot_chat.descriptors import get_descriptors, tag_candidates
from spot_chat import service_auth
from spot_chat.focus import focus_place
from spot_chat.guard import classify
from spot_chat.results import SearchResult
from spot_chat.policy import (REFUSAL_CATEGORIES, for_country, guess_language, lock_in, refusal_for,
                              self_harm_words)
from spot_chat.query import QueryError, build_query, empty_query, from_yaml, normalize_area, to_export, to_yaml
from spot_chat.tag_search import get_tag_search

settings = load_settings()
# Fail fast: the API ends a turn after TURN_TIMEOUT_DEFAULT seconds (a 504) unless
# LLM_TURN_TIMEOUT says otherwise ("0" switches it off), below the frontend's 50 s abort and its 60 s
# limit. While a limit is set, a failed model call is not retried (it would run past it). The
# command-line tools and the benchmark keep their own default (no limit).
TURN_TIMEOUT_DEFAULT = 45.0
TURN_BUDGET_TOTAL = 49.0   # the frontend ends its call at 50 s: the turn and a blocking guard fit in 49
if not os.getenv("LLM_TURN_TIMEOUT", "").strip():
    settings = dataclasses.replace(settings, turn_timeout=TURN_TIMEOUT_DEFAULT)
client = make_client(settings)
API_KEY = os.getenv("SPOT_API_KEY", "").strip()          # optional; unset means open
CORS_ORIGINS = [o.strip() for o in os.getenv("SPOT_CORS_ORIGINS", "*").split(",") if o.strip()]
# Debug mode shows what a public deployment keeps to itself: /docs, the tool calls of a turn
# and the configuration in /health.
DEBUG = os.getenv("SPOT_DEBUG", "").strip().lower() in ("1", "true", "yes")
RATE_LIMIT = int(number_setting("SPOT_RATE_LIMIT", "30", int, 0, allow_zero=True))     # /chat calls per minute and user; 0 = off
# The kill switch: false turns /chat off (503) after a restart; /validate and /health stay on.
CHAT_ENABLED = os.getenv("SPOT_CHAT_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")
CHAT_OFF = "The chat assistant is switched off for the moment. You can still build searches in SPOT."
# A second model that checks each turn (safeguards review, M3). Log-only: it runs after the
# response, and its verdict is only compared with the chat model's in the log.
GUARD_MODEL = os.getenv("SPOT_GUARD_MODEL", "").strip()
guard_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="guard") if GUARD_MODEL else None
# "block" lets the guard decline a turn the chat model answered, before
# the response is sent (one more model call per turn, and the wait for it); "log" (the default)
# only logs its verdict, as before. A guard that fails or times out never blocks (fail open,
# logged as guard outcome=error).
GUARD_MODE = os.getenv("SPOT_GUARD_MODE", "log").strip().lower()
if GUARD_MODE not in ("log", "block"):
    raise RuntimeError(f"SPOT_GUARD_MODE must be 'log' or 'block', not '{GUARD_MODE}'")
GUARD_TIMEOUT = number_setting("SPOT_GUARD_TIMEOUT", "10", float, 0)
# The categories a blocking guard may decline with: a harmful purpose or self-harm, never
# off_topic (a question the chat answered is no harm).
GUARD_BLOCKS = {name for name, entry in REFUSAL_CATEGORIES.items() if entry.locks}
# Signs the assistant turns in the history, so a client cannot invent them or remove a lock
# marker from one. Without its own secret the key is derived from SPOT_API_KEY; with neither,
# histories are not signed.
_SECRET = (os.getenv("SPOT_HISTORY_SECRET", "").strip() or (f"history:{API_KEY}" if API_KEY else "")
           or (f"history:{service_auth.secret()}" if service_auth.enabled() and service_auth.secret() else ""))
HISTORY_KEY = hashlib.sha256(_SECRET.encode()).digest() if _SECRET else b""

MAX_BODY_BYTES = 256_000        # one request, including history and query
MAX_MESSAGE_CHARS = 2_000
MAX_HISTORY_MESSAGES = 200      # the model only sees the latest ones (Settings.history_turns)
MAX_HISTORY_CHARS = 4_000       # one message of the history: a user message or a reply
MAX_USER_CHARS = 80             # of the X-Spot-User header, see check_rate

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("spot.api")
if not API_KEY and not service_auth.enabled():
    log.warning("SPOT_API_KEY is not set and SERVICE_AUTH is off: anyone who can reach this server can use it.")
if not API_KEY and service_auth.startup_problem():
    raise RuntimeError(service_auth.startup_problem() + ", or set SPOT_API_KEY")
if not HISTORY_KEY:
    log.warning("Neither SPOT_HISTORY_SECRET nor SPOT_API_KEY is set: the chat history is not "
                "signed, so a client can forge assistant turns and remove the lock.")
if "*" in CORS_ORIGINS:
    log.warning("SPOT_CORS_ORIGINS is '*': any website can call this server from a browser.")

app = FastAPI(
    title="SPOT query builder",
    version="1.0",
    summary="Turns a chat message into a SPOT search query (area, entities, relations).",
    docs_url="/docs" if DEBUG else None,
    redoc_url="/redoc" if DEBUG else None,
    openapi_url="/openapi.json" if DEBUG else None,
)


def error_response(status_code: int, message: str, detail=None, headers=None) -> JSONResponse:
    """Every error has the same body. `status` and `message` are what the other SPOT services
    send and what the frontend's proxy reads; `detail` is FastAPI's own field."""
    body = {"status": "error", "message": message, "detail": message if detail is None else detail}
    return JSONResponse(body, status_code=status_code, headers=headers)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    return error_response(exc.status_code, str(exc.detail), headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """422: `detail` stays FastAPI's list of fields, `message` says the same in one line. On the routes behind the
    key an unauthorised caller gets the 401 first (a wrong body must not tell a stranger anything)."""
    if request.url.path in ("/chat", "/validate"):
        try:
            check_key(request.headers.get("x-api-key"), request.headers.get("authorization"))
        except HTTPException as denied:
            return error_response(denied.status_code, str(denied.detail), headers=denied.headers)
    errors = exc.errors()
    message = "; ".join(
        f"{'.'.join(str(part) for part in error['loc'][1:]) or 'body'}: {error['msg']}" for error in errors)
    return error_response(422, message, detail=jsonable_encoder(errors))


@app.middleware("http")
async def limit_body_size(request: Request, call_next):
    """Refuse oversized requests before they are read. A request without a length cannot be
    checked, so it is refused too (browsers and HTTP libraries always send one)."""
    if request.method == "POST":
        length = request.headers.get("content-length", "")
        if not length.isdigit():
            return error_response(411, "A Content-Length header is required.")
        if int(length) > MAX_BODY_BYTES:
            return error_response(413, f"The request is larger than {MAX_BODY_BYTES} bytes.")
    return await call_next(request)


# Added last, so it is the outermost layer and its headers are also on the errors above.
app.add_middleware(
    CORSMiddleware, allow_origins=CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"],
)


# --------------------------------------------------------------------------- #
# Request and response models
# --------------------------------------------------------------------------- #

class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=MAX_HISTORY_CHARS,
                         description="A user message is at most as long as `message`; a reply a little longer.")
    refusal: str | None = Field(
        default=None, max_length=40,
        description="Set by the server on the reply of a declined turn. Send it back unchanged: "
                    "it is what keeps a chat closed after a harmful request.",
    )
    signature: str | None = Field(
        default=None, max_length=100,
        description="Set by the server on every assistant message. Send it back unchanged: an "
                    "assistant message without a valid signature is refused.",
    )


class ChatRequest(BaseModel):
    message: str = Field(max_length=MAX_MESSAGE_CHARS, description="What the user typed.")
    query: dict | None = Field(default=None, description="The current query; omit to start fresh.")
    query_yaml: str | None = Field(default=None, description="The current query as YAML (alternative to query).")
    history: list[Message] = Field(
        default_factory=list, max_length=MAX_HISTORY_MESSAGES, description="Earlier turns, oldest first.")
    model: str | None = Field(default=None, description="One of the models the server offers (LLM_MODELS).")
    search_result: SearchResult | None = Field(
        default=None,
        description="What the last search of the current query found (counts, a cut, a large area's counts, "
                    "up to five examples). The chat answers questions about the results from it. Never logged.")
    country: str | None = Field(
        default=None, pattern=r"^[A-Za-z]{2}$",
        description="Where the user is, as a two-letter ISO 3166-1 code (e.g. DE). Optional; only "
                    "used to show local helplines with a self-harm reply.")


class ToolCall(BaseModel):
    name: str
    ok: bool
    message: str
    arguments: dict = {}
    warnings: list[str] = []
    notes: list[str] = []


class Helpline(BaseModel):
    name: str
    phone: str = Field(description="As dialled inside the country, e.g. \"0800 111 0 111\".")
    note: str = ""


class Refusal(BaseModel):
    category: str = Field(description="self_harm, violence, targeting_people, crime, hate or off_topic")
    locked: bool = Field(description="True: the chat is closed until it is reset (empty history).")
    url: str | None = Field(default=None, description="A link to show with the reply (self_harm: helpline directory).")
    helplines: list[Helpline] = Field(
        default_factory=list,
        description="self_harm only: phone numbers for the user's country, for a help card. Empty "
                    "when the request has no country or SPOT has no checked numbers for it.")
    rule: str | None = Field(
        default=None,
        description="self_harm only: what declined the message: code (a rule on the words), model, guard "
                    "or locked (a later message of a closed chat). For the minimal record of a flagged "
                    "message; never the message itself.")
    matched: list[str] = Field(
        default_factory=list,
        description="self_harm only: the trigger words (a crisis phrase, a place to fall from) that the "
                    "message contains. Empty when the model alone judged it.")
    language: str | None = Field(
        default=None,
        description="self_harm only: a rough language code of the message (en, de, ..., und when unsure).")


class Limitation(BaseModel):
    category: str
    detail: str = Field(description="The user's words for the part that could not be expressed.")
    message: str = Field(description="A fixed explanation that can be shown to the user.")


class TagCandidate(BaseModel):
    name: str = Field(description="The matched descriptor; the entity renamed to it searches for this bundle.")
    score: float = Field(description="The tag search's score (0-1 with its default fusion), best first.")
    descriptors: list[str] = Field(default_factory=list, description="Some descriptors of the same bundle.")


class EntityCandidates(BaseModel):
    entity: int = Field(description="The entity's id in `query`.")
    name: str = Field(description="Its name, which is not an exact SPOT descriptor.")
    close: int = Field(description="How many of the first candidates score within 5% of each other (1: the "
                                   "first is clearly ahead).")
    candidates: list[TagCandidate] = Field(description="What SPOT may read the name as; it searches for the first.")


class ChatResponse(BaseModel):
    reply: str
    model: str = Field(description="The language model that answered, to show next to the chat.")
    query: dict
    query_yaml: str
    changed: bool
    history: list[Message]
    tool_calls: list[ToolCall]
    refusal: Refusal | None = Field(default=None, description="Set when the message was declined.")
    limitations: list[Limitation] = Field(
        default_factory=list, description="Parts of the request the query could not express.")
    tag_candidates: list[EntityCandidates] = Field(
        default_factory=list, description="Entities whose name is not an exact SPOT descriptor, with the tag "
                                          "search's candidates (CAP-c1); empty when SPOT_TAG_CANDIDATES=off.")
    focus: str | None = Field(
        default=None, description="A place the message only asks to look at ('show me Paris'; CAP-c17): the "
                                  "client moves the map there. The query is not changed for it.")


class ValidateRequest(BaseModel):
    query: dict | None = None
    query_yaml: str | None = None


class ValidateResponse(BaseModel):
    valid: bool
    error: str | None = None
    query: dict | None = None
    query_yaml: str | None = None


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
    """At most `limit` calls per `window` seconds and client, counted in memory. Every worker
    process counts on its own, so this stops a runaway client, not a determined one."""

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

@app.get("/health")
def health() -> dict:
    if not DEBUG:
        # the model's name is shown next to every answer, so it is no secret (the note above the chat shows it
        # before the first answer too)
        return {"status": "ok", "chat": "on" if CHAT_ENABLED else "off", "model": settings.model}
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


@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest, http: Request, x_api_key: str | None = Header(default=None),
         x_spot_user: str | None = Header(default=None),
         authorization: str | None = Header(default=None)) -> ChatResponse:
    """One chat turn: runs the tools and returns the updated query and reply."""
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
    started = time.monotonic()

    query = read_query(request.query, request.query_yaml)
    # The query as the client sent it: a turn the guard blocks goes back to it.
    incoming = query
    before = to_export(query)
    conversation = [m.model_dump() for m in request.history]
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
    )


@app.post("/validate", response_model=ValidateResponse)
def validate(request: ValidateRequest, x_api_key: str | None = Header(default=None),
             authorization: str | None = Header(default=None)) -> ValidateResponse:
    """Check and normalise a query the user edited by hand (or in a graph editor)."""
    check_key(x_api_key, authorization)
    try:
        query = read_query(request.query, request.query_yaml)
    except HTTPException as exc:
        return ValidateResponse(valid=False, error=str(exc.detail))
    return ValidateResponse(valid=True, query=to_export(query), query_yaml=to_yaml(query))
