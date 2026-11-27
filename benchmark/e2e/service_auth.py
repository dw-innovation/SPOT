"""The service token the SPOT services check on each other's requests (FE1, QA5, NLP6, TS10).

One signed token (HS256, standard JWT, standard library only) goes with every call from the
frontend to the NLP, the chat, the tag search and the query API, and from the NLP and the chat to
the tag search, instead of forwarding a user's session cookie. All services share one secret,
`SERVICE_TOKEN_SECRET`, and each runs this same file (the benchmark's `./bench offline` fails
when the copies differ).

Claims:  iss "spot", sub (who calls: "frontend", "nlp", "monitor", ...), scope, iat, exp.
Scopes:  "service"  the services' own calls;
         "monitor"  read-only: it may read health, search the tags, validate and run queries and
                    ask the NLP and the chat (these never change anything), and nothing a service
                    of the future adds that writes: such a route asks for scope "service" with
                    `authorize(headers, scopes=("service",))`.
Every request that carries a monitor token is labelled `sub`, so logs and analytics can leave it out.

Settings:  SERVICE_TOKEN_SECRET  the shared secret (at least 16 characters);
           SERVICE_AUTH          "on" (default) or "off" (local development only).
With the check on and no usable secret nothing is let through (fail closed) and `startup_problem()`
says why, so a service can refuse to start.

Make a token (for example the monitor's, valid for 90 days):
    SERVICE_TOKEN_SECRET=... python service_auth.py mint --sub monitor --scope monitor --days 90
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sys
import time

ISSUER = "spot"
SCOPES = ("service", "monitor")
MIN_SECRET_LENGTH = 16


class ServiceTokenError(Exception):
    """The token is missing, malformed, wrongly signed, expired or of the wrong scope."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(secret: str, signing_input: str) -> str:
    return _b64(hmac.new(secret.encode(), signing_input.encode(), hashlib.sha256).digest())


def mint(secret: str, sub: str = "frontend", scope: str = "service", ttl: int = 300, now: float | None = None) -> str:
    """A token for `sub` valid for `ttl` seconds."""
    if scope not in SCOPES:
        raise ValueError(f"scope must be one of {SCOPES}")
    if len(secret or "") < MIN_SECRET_LENGTH:
        raise ValueError(f"the secret needs at least {MIN_SECRET_LENGTH} characters")
    issued = int(now if now is not None else time.time())
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    claims = {"iss": ISSUER, "sub": sub, "scope": scope, "iat": issued, "exp": issued + int(ttl)}
    payload = _b64(json.dumps(claims, separators=(",", ":")).encode())
    return f"{header}.{payload}.{_sign(secret, f'{header}.{payload}')}"


def verify(token: str, secret: str, scopes: tuple = SCOPES, now: float | None = None) -> dict:
    """The claims of a valid token; raises ServiceTokenError (the message never holds the token)."""
    if len(secret or "") < MIN_SECRET_LENGTH:
        raise ServiceTokenError("the service has no usable SERVICE_TOKEN_SECRET")
    try:
        header_part, payload_part, signature = token.split(".")
        header = json.loads(_unb64(header_part))
        claims = json.loads(_unb64(payload_part))
    except Exception:  # noqa: BLE001 - any malformed token is one error
        raise ServiceTokenError("malformed token") from None
    if not isinstance(header, dict) or header.get("alg") != "HS256" or not isinstance(claims, dict):
        raise ServiceTokenError("malformed token")
    # Compared as bytes: a str with a non-ASCII character makes compare_digest raise TypeError (a 500).
    if not hmac.compare_digest(signature.encode(), _sign(secret, f"{header_part}.{payload_part}").encode()):
        raise ServiceTokenError("wrong signature")
    if claims.get("iss") != ISSUER:
        raise ServiceTokenError("wrong issuer")
    exp = claims.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        raise ServiceTokenError("no expiry")
    if exp <= (now if now is not None else time.time()):
        raise ServiceTokenError("expired")
    if claims.get("scope") not in scopes:
        raise ServiceTokenError("scope not allowed here")
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise ServiceTokenError("no subject")
    return claims


def enabled() -> bool:
    return os.getenv("SERVICE_AUTH", "on").strip().lower() not in ("off", "false", "0", "no")


def secret() -> str:
    return os.getenv("SERVICE_TOKEN_SECRET", "")


def startup_problem() -> str | None:
    """Why a service should not start (the check is on and the secret is unusable), else None."""
    if enabled() and len(secret()) < MIN_SECRET_LENGTH:
        return (f"SERVICE_TOKEN_SECRET must be set to at least {MIN_SECRET_LENGTH} characters "
                "(or SERVICE_AUTH=off for local development)")
    return None


def bearer(headers) -> str | None:
    """The token of an `Authorization: Bearer <token>` header (case-insensitive lookup), or None."""
    value = headers.get("authorization") or headers.get("Authorization") or ""
    scheme, _, token = value.partition(" ")
    return token.strip() or None if scheme.lower() == "bearer" else None


def authorize(headers, scopes: tuple = SCOPES) -> dict:
    """The caller's claims; raises ServiceTokenError. With SERVICE_AUTH=off: {"sub": "anonymous"}."""
    if not enabled():
        return {"sub": "anonymous", "scope": "service"}
    token = bearer(headers)
    if token is None:
        raise ServiceTokenError("missing token")
    return verify(token, secret(), scopes)


def auth_header(sub: str, scope: str = "service", ttl: int = 300) -> dict:
    """The header for an outgoing call of this service ({} when the check is off)."""
    if not enabled():
        return {}
    return {"Authorization": f"Bearer {mint(secret(), sub, scope, ttl)}"}


def _main(argv: list) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="service_auth.py")
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("mint", help="print a token (the secret comes from SERVICE_TOKEN_SECRET)")
    make.add_argument("--sub", default="monitor")
    make.add_argument("--scope", default="monitor", choices=SCOPES)
    make.add_argument("--days", type=float, default=90)
    check = commands.add_parser("verify", help="print the claims of a token")
    check.add_argument("token")
    args = parser.parse_args(argv)
    try:
        if args.command == "mint":
            print(mint(secret(), args.sub, args.scope, int(args.days * 86400)))
        else:
            print(json.dumps(verify(args.token, secret()), indent=2))
    except (ValueError, ServiceTokenError) as exc:
        print(f"service_auth: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
