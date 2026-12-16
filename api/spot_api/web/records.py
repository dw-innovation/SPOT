"""What the website's routes keep, ported line by line from its `lib/` (the file each comes from is named).

The constants shared with the website's pages (the consent's wording version, the reasons of a thumbs-down, the two
signals) are copies: `tests/test_web.py` reads the website's files and fails when they differ.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from typing import Any, Mapping

from .jsjson import UNDEFINED, is_plain_object, stringify, to_string, trim, utf16_length, utf16_slice

# lib/consent.ts
CONSENT_VERSION = "draft-2026-11-29"
CONSENT_HEADER = "x-spot-log-consent"
# lib/interface36.ts
FEEDBACK_REASONS = ("place", "object", "distance", "other")
SIGNALS = ("undo", "handEdit")


# --- lib/anonymizeUser.ts --------------------------------------------------------------------------------------------

def _list(value: str | None) -> list[str]:
    return [item for item in (trim(part).lower() for part in (value or "").split(",")) if item]


def _text(value: Any, what: str) -> str | None:
    """`value?.trim()`: None for null or missing; a value that is not text throws, as `.trim` of a number does."""
    if value is None or value is UNDEFINED:
        return None
    if not isinstance(value, str):
        raise TypeError("session.user.%s is not text" % what)
    return trim(value)


def node_utf8(text: str) -> bytes:
    """A text as Node writes it in UTF-8 (`hash.update(text)`): a surrogate pair is one character, a lone surrogate
    becomes U+FFFD."""
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace").encode("utf-8")


def anonymize_user(session: dict | None, env: Mapping[str, str]) -> str | None:
    """The stable, pseudonymous user id: 16 hex characters of a salted SHA-256 of the account (the email, else the
    user name), `DW-` before it for a dw.com address; a test account (TEST_ACCOUNTS) keeps its name."""
    if not session or not isinstance(session.get("user"), dict):
        return None
    user = session["user"]
    name = _text(user.get("name"), "name") or ""
    account = (_text(user.get("email"), "email") or name).lower()
    if not account:
        return None
    tests = _list(env.get("TEST_ACCOUNTS"))
    if account in tests or (name and name.lower() in tests):
        return name or account
    digest = hashlib.sha256(node_utf8("%s:%s" % (env.get("APP_SALT") or "", account))).hexdigest()
    return "DW-" + digest[:16] if account.endswith("@dw.com") else digest[:16]


# --- short-uuid's generate(): a random UUID in flickrBase58, padded to 22 characters ---------------------------------

FLICKR_BASE58 = "123456789abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ"


def short_uuid(value: uuid.UUID | None = None) -> str:
    number = (value or uuid.UUID(bytes=secrets.token_bytes(16), version=4)).int
    out = []
    while number:
        number, digit = divmod(number, 58)
        out.append(FLICKR_BASE58[digit])
    return "".join(reversed(out)).rjust(22, FLICKR_BASE58[0])


# --- lib/consent.server.ts -------------------------------------------------------------------------------------------

def has_agreed(stored: dict | None) -> bool:
    return bool(stored) and stored.get("agreed") is True and stored.get("version") == CONSENT_VERSION


def request_consent(stored: dict | None, headers: Mapping[str, str] | None) -> dict:
    """The answer a request is handled with: the stored agreement to the current wording, unless the page sends
    "no"; its "yes" is never trusted. `{"agreed": bool, "version": ...}` (version undefined without a stored answer)."""
    says_no = trim((headers or {}).get(CONSENT_HEADER) or "").lower() == "no" if headers is not None else False
    return {"agreed": has_agreed(stored) and not says_no,
            "version": stored.get("version", UNDEFINED) if stored else UNDEFINED}


def answer_to_show(stored: dict | None) -> bool | None:
    if not stored:
        return None
    if stored.get("agreed") is True and stored.get("version") != CONSENT_VERSION:
        return None
    return stored.get("agreed", UNDEFINED)  # a record without one: undefined (the key is left out of the answer)


# --- lib/interface36.ts and the feedback route ------------------------------------------------------------------------

def clean_reasons(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [r for r in FEEDBACK_REASONS if any(isinstance(v, str) and v == r for v in value)]


def is_signal(value: Any) -> bool:
    return isinstance(value, str) and value in SIGNALS


def _feedback_without_text(payload: dict) -> dict:
    inner = payload.get("data")
    if not is_plain_object(inner):
        return {}
    data: dict = {}
    if isinstance(inner.get("feedback"), bool):
        data["feedback"] = inner["feedback"]
    if isinstance(inner.get("feedbackId"), str):
        data["feedbackId"] = inner["feedbackId"]
    reasons = clean_reasons(inner.get("reasons"))
    if reasons:
        data["reasons"] = reasons
    return {"data": data}


def feedback_record(payload: dict, agreed: bool) -> dict:
    """What a feedback record keeps: the thumbs, its id and the reasons (a fixed list) always; the rest (the share
    link, the comment) only with the agreement."""
    if not agreed:
        return _feedback_without_text(payload)
    inner = payload.get("data")
    if not is_plain_object(inner):
        return payload
    rest = {k: v for k, v in inner.items() if k != "reasons"}
    reasons = clean_reasons(inner.get("reasons"))
    return {**payload, "data": {**rest, **({"reasons": reasons} if reasons else {})}}


# --- the reportFlag route --------------------------------------------------------------------------------------------

MAX_MESSAGE_CHARS = 2_000


def flag_report_from(body: dict, user_id: str | None, now) -> dict | None:
    message = trim(body["message"]) if isinstance(body.get("message"), str) else ""
    if not message:
        return None

    def word(value: Any, most: int):
        return utf16_slice(value, most) if isinstance(value, str) else UNDEFINED

    matched = body.get("matched")
    words = [utf16_slice(w, 40) for w in matched if isinstance(w, str)][:8] if isinstance(matched, list) else []
    return {
        "date": now,
        "userId": user_id if user_id is not None else UNDEFINED,
        "message": utf16_slice(message, MAX_MESSAGE_CHARS),
        "rule": word(body.get("rule"), 20),
        "language": word(body.get("language"), 8),
        "matched": words,
    }


# --- lib/requestContext.ts, lib/requestLog.server.ts ----------------------------------------------------------------

_REQUEST_ID = re.compile(r"[A-Za-z0-9-]{8,64}")


def clean_request_id(value: Any) -> Any:
    return value if isinstance(value, str) and _REQUEST_ID.fullmatch(value) else UNDEFINED


def request_log_mode(env: Mapping[str, str]) -> str:
    value = trim(env.get("REQUEST_LOG") or "").lower()
    return value if value in ("off", "full", "meta") else "consent"


def stores_text(consent: bool | None, env: Mapping[str, str], self_harm: bool = False) -> bool:
    mode = request_log_mode(env)
    if mode in ("off", "meta") or self_harm:
        return False
    return mode == "full" or consent is True


# --- lib/errorRecord.ts ---------------------------------------------------------------------------------------------

MAX_QUERY_CHARS = 8_000


def fnv1a(text: str) -> str:
    """FNV-1a (32 bit) over the UTF-16 code units, as the website's `charCodeAt` loop."""
    value = 0x811C9DC5
    data = text.encode("utf-16-le", "surrogatepass")
    for i in range(0, len(data), 2):
        value ^= data[i] | (data[i + 1] << 8)
        value = (value * 0x01000193) & 0xFFFFFFFF
    return "%08x" % value


def _is_position(value: Any) -> bool:
    return (isinstance(value, list) and len(value) >= 2
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value[:2]))


def summarise_outline(outline: Any) -> dict:
    """Type, box, point count and hash of a GeoJSON geometry, Feature or collection."""
    box = [float("inf"), float("inf"), float("-inf"), float("-inf")]  # west, south, east, north
    points = 0
    stack = [outline]
    while stack:
        value = stack.pop()
        if _is_position(value):
            lon, lat = value[0], value[1]
            box = [min(box[0], lon), min(box[1], lat), max(box[2], lon), max(box[3], lat)]
            points += 1
        elif isinstance(value, list):
            stack.extend(reversed(value))
        elif isinstance(value, dict):
            stack.extend(reversed(list(value.values())))
    kind = outline.get("type") if isinstance(outline, dict) and isinstance(outline.get("type"), str) else None
    return {
        "summarised": True,
        "type": kind,
        "bbox": box if points else None,
        "points": points,
        "hash": fnv1a(stringify(outline) or ""),
    }


def compact_spot_query(spot_query: Any) -> Any:
    """The search as an error record keeps it: the area's outline replaced by its summary, and the whole cut to
    8,000 characters of JSON when it is still longer."""
    if not is_plain_object(spot_query):
        return spot_query
    compact = spot_query
    area = spot_query.get("area")
    if is_plain_object(area) and area.get("geometry", UNDEFINED) not in (None, UNDEFINED):
        geometry = area["geometry"]
        kept = geometry if is_plain_object(geometry) and geometry.get("summarised") is True else summarise_outline(geometry)
        compact = {**spot_query, "area": {**area, "geometry": kept}}
    text = stringify(compact) or ""
    if utf16_length(text) <= MAX_QUERY_CHARS:
        return compact
    return {"clipped": True, "chars": utf16_length(text), "json": utf16_slice(text, MAX_QUERY_CHARS) + "…"}


# --- lib/errorReporting.server.ts -----------------------------------------------------------------------------------

MAX_STRING = 8_000


def clip(value: Any) -> Any:
    if value is None or value is UNDEFINED:
        return UNDEFINED
    text = value if isinstance(value, str) else to_string(value)
    return utf16_slice(text, MAX_STRING) + "…" if utf16_length(text) > MAX_STRING else text


def error_document(report: dict, consent: dict | None, env: Mapping[str, str], now) -> dict:
    """The document of one error record (`persistErrorReport`), in its field order; undefined fields are stored as
    null, as the Node driver stores them."""
    error_type = report.get("errorType") or "Unknown error occurred"
    agreed = bool(consent) and consent.get("agreed") is True
    with_text = stores_text(agreed, env)

    def get(name):
        return report.get(name, UNDEFINED)

    commit = env.get("VERCEL_GIT_COMMIT_SHA")
    return {
        "id": report["id"],
        "date": now,
        "errorType": error_type,
        "severity": report.get("severity") if report.get("severity") is not None else "error",
        "source": get("source"),
        "route": get("route"),
        "message": clip(get("message")) if with_text else UNDEFINED,
        "stack": clip(get("stack")) if with_text else UNDEFINED,
        "status": get("status"),
        "sessionLink": get("sessionLink"),
        "userId": get("userId"),
        "prompt": clip(get("prompt")) if with_text else UNDEFINED,
        "spotQuery": compact_spot_query(get("spotQuery")) if with_text else UNDEFINED,
        "consent": agreed,
        "consentVersion": consent.get("version", UNDEFINED) if agreed else UNDEFINED,
        "userAgent": clip(get("userAgent")),
        "requestId": get("requestId"),
        "commit": commit[:7] if commit is not None else UNDEFINED,
        "error": {"params": {"errorType": error_type, "sessionLink": get("sessionLink")}},
    }
