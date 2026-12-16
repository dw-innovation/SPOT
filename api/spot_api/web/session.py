"""Who is signed in: next-auth's session cookie, read as `getServerSession(authOptions)` reads it in a website route.

The website signs people in with next-auth 4 (`frontend/src/lib/auth.ts`, JWT sessions) and keeps doing so; the API
only reads the cookie it set. The rules, all from next-auth 4.24 and the jose 4 it uses, and each tested against
cookies and verdicts made by next-auth itself (`tests/fixtures/nextauth`):

- **The secret** is `NEXTAUTH_SECRET`, or `AUTH_SECRET` when `NEXTAUTH_SECRET` is not set at all. No secret (or an
  empty one) is a configuration error: the website's routes failed (500) on every call then, so do the API's.
- **The cookie's name** is `next-auth.session-token`, or `__Secure-next-auth.session-token` when the site's address
  is https: `NEXTAUTH_URL` (an address without a scheme counts as https); without it, and with `VERCEL` or
  `AUTH_TRUST_HOST` set, the request's `X-Forwarded-Proto`; else the plain name. Only that one name is read.
- **The cookie header** is read as Next reads it (split at `;`, the value percent-decoded, a value that does not
  decode dropped, a repeated name the last one). A cookie over 4 kB comes in chunks `<name>.0`, `<name>.1`, ...: every
  cookie whose name starts with the cookie's name is a chunk, put in order of the number after its last dot (with the
  sort of V8, which is what decides when a name has no number), and joined.
- **The token** is a JWE: `dir` with `A256GCM`, the key HKDF-SHA256 of the secret (no salt, the info "NextAuth.js
  Generated Encryption Key", 32 bytes), the protected header as the additional data. The claims must be a JSON
  object; `iat`, `nbf` and `exp` must be numbers where they are given; `nbf` may be up to 15 s ahead and `exp` up to
  15 s behind the clock (the 15 s tolerance of next-auth); `iss`, `sub` and `aud` repeated in the header must match.
- **The session** is `{"user": {"name", "email", "image"}}` from the claims `name`, `email` and `picture`, after the
  website's `jwt` callback (a token without a name gets the email as name).

Narrower than jose on purpose (only the holder of the secret could make such a token, and next-auth never does): no
other algorithm or encryption (jose would also read `A128CBC-HS256`, a wrapped key or a password-based key with the
same secret), no compressed (`zip`) token, no `crit` header (jose refuses those too), and the base64 parts must be
clean base64url. Never read: the `Authorization` header (getServerSession does not), Auth.js 5 tokens, an unsigned
token (`alg: none`) or a signed one (JWS).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

PLAIN_COOKIE = "next-auth.session-token"
SECURE_COOKIE = "__Secure-next-auth.session-token"
CLOCK_TOLERANCE_SECONDS = 15
_INFO = b"NextAuth.js Generated Encryption Key"
_MISSING = object()


class SessionNotConfigured(RuntimeError):
    """There is no secret (or the site's address cannot be read): no session can be read at all."""


@dataclass(frozen=True)
class SessionSettings:
    secret: str | None
    site: str | None          # NEXTAUTH_URL as it is set (None = not set)
    trust_host: bool          # VERCEL or AUTH_TRUST_HOST: the address comes from the request

    @classmethod
    def load(cls, env: Mapping[str, str]) -> "SessionSettings":
        # process.env.NEXTAUTH_SECRET ?? process.env.AUTH_SECRET: an empty NEXTAUTH_SECRET is kept (and is no secret)
        secret = env["NEXTAUTH_SECRET"] if "NEXTAUTH_SECRET" in env else env.get("AUTH_SECRET")
        trust = env["VERCEL"] if "VERCEL" in env else env.get("AUTH_TRUST_HOST")
        return cls(secret=secret, site=env.get("NEXTAUTH_URL"), trust_host=bool(trust))

    def problem(self) -> str | None:
        """Why no session can be read, or None."""
        if not self.secret:
            return "NEXTAUTH_SECRET is not set (nor AUTH_SECRET): no one can be signed in"
        if self.site == "" and not self.trust_host:
            return "NEXTAUTH_URL is empty"  # next-auth fails to read the address then
        return None


# --- the cookie header, as Next reads it ---------------------------------------------------------------------------

def decode_uri_component(text: str) -> str:
    """JavaScript's decodeURIComponent; ValueError where it throws (a bad escape or bytes that are no UTF-8)."""
    if "%" not in text:
        return text
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        if text[i] != "%":
            j = text.find("%", i)
            j = n if j < 0 else j
            out.append(text[i:j])
            i = j
            continue
        run = bytearray()
        while i < n and text[i] == "%":
            pair = text[i + 1:i + 3]
            if len(pair) != 2 or not all(c in "0123456789abcdefABCDEF" for c in pair):
                raise ValueError("bad escape")
            run.append(int(pair, 16))
            i += 3
        out.append(run.decode("utf-8"))  # strict: what decodeURIComponent refuses, this refuses
    return "".join(out)


def parse_cookie_header(header: str) -> dict[str, str]:
    """`parseCookie` of Next's cookies (`@edge-runtime/cookies`): a Map from name to value, in order."""
    found: dict[str, str] = {}
    for pair in re.split(r"; *", header):
        if not pair:
            continue
        cut = pair.find("=")
        if cut < 0:
            found[pair] = "true"
            continue
        try:
            found[pair[:cut]] = decode_uri_component(pair[cut + 1:])
        except ValueError:
            pass
    return found


def cookie_header(headers: Iterable[tuple[bytes, bytes]] | Mapping[str, str]) -> str:
    """The request's Cookie header (several are joined with "; ", as Node joins them)."""
    if isinstance(headers, Mapping):
        values = [v for k, v in headers.items() if k.lower() == "cookie"]
    else:
        values = [v.decode("latin-1") for k, v in headers if k.decode("latin-1").lower() == "cookie"]
    return "; ".join(values)


_JS_SPACE = "\t\n\x0b\x0c\r                  　﻿"


def js_parse_int(text: str) -> float:
    """`parseInt(text)` (radix 10, or 16 after 0x); NaN where it finds no digit."""
    text = text.lstrip(_JS_SPACE)
    sign = 1
    if text[:1] in "+-" and text:
        sign = -1 if text[0] == "-" else 1
        text = text[1:]
    radix, digits = 10, "0123456789"
    if text[:2] in ("0x", "0X"):
        radix, digits, text = 16, "0123456789abcdefABCDEF", text[2:]
    m = 0
    while m < len(text) and text[m] in digits:
        m += 1
    if m == 0:
        return math.nan
    return float(sign * int(text[:m], radix))


def _v8_sort(items: list, compare) -> list:
    """Array.prototype.sort of V8 for fewer than 64 items (one run, then binary insertion), with the comparator's
    NaN treated as V8 treats it (neither below nor at or above 0)."""
    a = list(items)
    n = len(a)
    if n < 2:
        return a
    run = 2
    descending = compare(a[1], a[0]) < 0
    previous = a[1]
    for idx in range(2, n):
        order = compare(a[idx], previous)
        if (descending and order >= 0) or (not descending and order < 0):
            break
        previous = a[idx]
        run += 1
    if descending:
        a[:run] = a[:run][::-1]
    for start in range(run, n):
        pivot = a[start]
        left, right = 0, start
        while left < right:
            mid = left + ((right - left) >> 1)
            if compare(pivot, a[mid]) < 0:
                right = mid
            else:
                left = mid + 1
        a[left + 1:start + 1] = a[left:start]
        a[left] = pivot
    return a


def session_token(cookies: Mapping[str, str], name: str) -> str:
    """next-auth's SessionStore: the cookie, or its chunks joined in order ("" when there is none)."""
    chunks = {k: v for k, v in cookies.items() if k.startswith(name)}
    if len(chunks) >= 64:  # V8 merges runs past this size; a browser never holds that many chunks
        return ""

    def compare(a: str, b: str) -> float:
        return js_parse_int(a.split(".")[-1]) - js_parse_int(b.split(".")[-1])

    return "".join(chunks[k] for k in _v8_sort(list(chunks), compare))


def site_is_https(settings: SessionSettings, headers: Mapping[str, str]) -> bool:
    """`useSecureCookies`: the base address of the site starts with https:// (next-auth's detectOrigin, parseUrl)."""
    origin = settings.site or None
    if origin is None and settings.trust_host:
        proto = headers.get("x-forwarded-proto")
        return proto != "http"
    if origin is None:
        return False  # next-auth's default address, http://localhost:3000
    if not origin.startswith("http"):
        return True  # parseUrl puts https:// before an address without a scheme
    return origin.split(":", 1)[0].lower() == "https"


def cookie_name(settings: SessionSettings, headers: Mapping[str, str]) -> str:
    return SECURE_COOKIE if site_is_https(settings, headers) else PLAIN_COOKIE


# --- the token ------------------------------------------------------------------------------------------------------

_B64URL = re.compile(r"^[A-Za-z0-9_-]*$")
_keys: dict[str, bytes] = {}
_keys_lock = threading.Lock()


class InvalidToken(ValueError):
    pass


def encryption_key(secret: str) -> bytes:
    """HKDF-SHA256(secret, salt "", info "NextAuth.js Generated Encryption Key", 32 bytes), as next-auth 4 derives it."""
    with _keys_lock:
        key = _keys.get(secret)
        if key is None:
            prk = hmac.new(b"", secret.encode("utf-8"), hashlib.sha256).digest()
            key = hmac.new(prk, _INFO + b"\x01", hashlib.sha256).digest()[:32]
            _keys[secret] = key
        return key


def _b64(part: str) -> bytes:
    if not _B64URL.match(part) or len(part) % 4 == 1:
        raise InvalidToken("not base64url")
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _same(a: Any, b: Any) -> bool:
    """JavaScript's `===` for JSON values (two objects are never the same)."""
    if isinstance(a, (dict, list)) or isinstance(b, (dict, list)):
        return False
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if _is_number(a) and _is_number(b):
        return a == b
    return type(a) is type(b) and a == b


def decode(token: str, secret: str, now: float | None = None) -> dict:
    """The token's claims; InvalidToken when next-auth's decode would throw (or the API reads less than jose)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # only the routes that read a session need it

    from .jsjson import parse, stringify

    parts = token.split(".")
    if len(parts) != 5:
        raise InvalidToken("not a compact JWE")
    protected, encrypted_key, iv, ciphertext, tag = parts
    if not protected:
        raise InvalidToken("no protected header")
    try:
        header = json.loads(_b64(protected).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise InvalidToken("bad header") from exc
    if not isinstance(header, dict):
        raise InvalidToken("bad header")
    if "crit" in header or "zip" in header:
        raise InvalidToken("crit or zip")
    if header.get("alg") != "dir" or header.get("enc") != "A256GCM":
        raise InvalidToken("not dir/A256GCM")
    if encrypted_key:
        raise InvalidToken("dir with an encrypted key")
    iv_bytes, tag_bytes, data = _b64(iv), _b64(tag), _b64(ciphertext)
    if len(iv_bytes) != 12 or len(tag_bytes) != 16:
        raise InvalidToken("bad iv or tag")
    try:
        plain = AESGCM(encryption_key(secret)).decrypt(iv_bytes, data + tag_bytes, protected.encode("ascii"))
    except Exception as exc:  # InvalidTag
        raise InvalidToken("does not decrypt") from exc
    text = plain.decode("utf-8", errors="replace")
    if text.startswith("﻿"):
        text = text[1:]
    try:
        claims = parse(text)
    except ValueError as exc:
        raise InvalidToken("claims are not JSON") from exc
    if not isinstance(claims, dict):
        raise InvalidToken("claims are not an object")
    for name in ("iss", "sub"):
        if name in header and not _same(header[name], claims.get(name, _MISSING)):
            raise InvalidToken("replicated %s differs" % name)
    if "aud" in header and stringify(header["aud"]) != (stringify(claims["aud"]) if "aud" in claims else None):
        raise InvalidToken("replicated aud differs")
    seconds = math.floor((time.time() if now is None else now))
    if "iat" in claims and not _is_number(claims["iat"]):
        raise InvalidToken("iat")
    if "nbf" in claims:
        if not _is_number(claims["nbf"]) or claims["nbf"] > seconds + CLOCK_TOLERANCE_SECONDS:
            raise InvalidToken("nbf")
    if "exp" in claims:
        if not _is_number(claims["exp"]) or claims["exp"] <= seconds - CLOCK_TOLERANCE_SECONDS:
            raise InvalidToken("expired")
    return claims


def user_of(claims: dict) -> dict:
    """The session's user: the website's jwt callback (`token.name ??= token.email`), then next-auth's session body
    (`name`, `email`, `image` from `picture`; a claim that is not there is not in the user either)."""
    name = claims.get("name")
    if name is None:
        name = claims.get("email", _MISSING) if "email" in claims else _MISSING
    user: dict = {}
    if name is not _MISSING:
        user["name"] = name
    if "email" in claims:
        user["email"] = claims["email"]
    if "picture" in claims:
        user["image"] = claims["picture"]
    return user


def read_session(settings: SessionSettings, headers: Mapping[str, str], now: float | None = None) -> dict | None:
    """`getServerSession(authOptions)` of a website route: `{"user": {...}}` or None. Raises SessionNotConfigured
    where the route failed (no secret), whether a cookie came or not. `headers` has lower-case names."""
    problem = settings.problem()
    if problem:
        raise SessionNotConfigured(problem)
    cookies = parse_cookie_header(headers.get("cookie", ""))
    token = session_token(cookies, cookie_name(settings, headers))
    if not token:
        return None
    try:
        claims = decode(token, settings.secret, now)
    except InvalidToken:
        return None
    return {"user": user_of(claims)}
