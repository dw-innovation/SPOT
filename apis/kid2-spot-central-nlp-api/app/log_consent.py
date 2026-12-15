"""Whether a request's text may be stored (the logging decision of 27 Nov 2026).

The frontend asks every user whether what they type may be stored and sends the answer with
each request in the header X-Spot-Log-Consent ("yes" or "no"). With "yes" a record keeps the
sentence, the model's answer and the search, as before; without it (no header, "no", anything
else) the record keeps no text: the time, the status, the error type, the model, the user id,
the request id, the number of attempts and the sentence's length. The debug log follows the
same rule.

NLP_RECORD_TEXT: "consent" (the default), "never" (no text for anyone), "always" (text for
everyone, agreed or not: for the local stack only).
"""

import os
import re
from contextvars import ContextVar

CONSENT_HEADER = "x-spot-log-consent"
# The version of the wording the user agreed to, sent next to "yes"; stored with the record.
VERSION_HEADER = "x-spot-log-consent-version"
_VERSION = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

# The fields of a record that hold what the user typed, or text made from it.
TEXT_FIELDS = ("inputSentence", "imr", "display", "rawOutput", "warnings", "error")

# Set per request by the endpoint; read where a log line would hold text (the debug log).
text_allowed: ContextVar[bool] = ContextVar("text_allowed", default=False)
# Set per request with the consent: the wording's version (None when the header is missing or odd).
consent_version: ContextVar = ContextVar("consent_version", default=None)


def record_text_mode(env=os.environ) -> str:
    value = str(env.get("NLP_RECORD_TEXT", "")).strip().lower()
    return value if value in ("never", "always") else "consent"


def consent_of(headers) -> bool:
    """Only "yes" is an agreement; no header is no."""
    return str((headers or {}).get(CONSENT_HEADER) or "").strip().lower() == "yes"


def version_of(headers):
    """The wording's version the frontend sent, if it looks like one."""
    value = str((headers or {}).get(VERSION_HEADER) or "").strip()
    return value if _VERSION.match(value) else None


def stores_text(consent: bool, env=os.environ) -> bool:
    mode = record_text_mode(env)
    return mode == "always" or (mode == "consent" and consent)


def scrub(document: dict, consent: bool, env=os.environ) -> dict:
    """The record as it may be stored: every record says whether the user agreed; without
    the text, the sentence's length stands in for it."""
    record = dict(document)
    record["consent"] = bool(consent)
    record["consentVersion"] = consent_version.get() if consent else None
    if stores_text(consent, env):
        return record
    sentence = record.get("inputSentence")
    record["sentenceChars"] = len(sentence) if isinstance(sentence, str) else None
    for field in TEXT_FIELDS:
        record.pop(field, None)
    return record
