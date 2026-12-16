"""The sign-in check (spot_api.web.session) against next-auth itself.

`fixtures/nextauth/tokens.json` was made by `fixtures/nextauth/mint.mjs` with the website's own next-auth: each case
is a Cookie header (and the site's settings and a time), and next-auth's own verdict on it, the result of the
`session` action that `getServerSession(authOptions)` runs in a website route. The API must give the same verdict for
every case, except the few tokens next-auth never makes that jose would still read (marked "refuses"): the API reads
less, never more.
"""

import json
import re
from pathlib import Path

import pytest

from spot_api.web import session as S

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
FIXTURE = json.loads((HERE / "fixtures" / "nextauth" / "tokens.json").read_text())
CASES = FIXTURE["cases"]


def verdict(case):
    settings = S.SessionSettings.load(case["env"])
    headers = {k.lower(): v for k, v in (case.get("headers") or {}).items()}
    if case.get("cookie") is not None:
        headers["cookie"] = case["cookie"]
    try:
        return {"session": S.read_session(settings, headers, case["now"] / 1000)}
    except S.SessionNotConfigured:
        return {"error": True}


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_the_same_verdict_as_next_auth(case):
    expected = {"error": True} if "error" in case["expected"] else case["expected"]
    if case["api"] == "refuses":
        assert expected["session"] is not None  # next-auth (jose) reads it ...
        expected = {"session": None}            # ... the API does not
    assert verdict(case) == expected, case["why"]


def test_the_fixture_covers_what_it_must():
    ids = {c["id"] for c in CASES}
    for needed in ("valid-plain", "valid-secure", "chunked", "chunked-out-of-order", "expired-at-mint", "skew-14s",
                   "skew-15s", "wrong-secret", "tampered-ciphertext", "tampered-header", "alg-none-jws", "alg-none-jwe",
                   "authjs-v5-token", "a256cbc-hs512-v4-key", "plain-name-on-https-site", "secure-name-on-http-site",
                   "wrong-name", "bearer-header", "no-secret", "email-user", "credentials-user"):
        assert needed in ids
    accepted = [c for c in CASES if c["api"] == "same" and c["expected"].get("session")]
    refused = [c for c in CASES if c["api"] == "same" and c["expected"].get("session") is None]
    assert len(accepted) >= 15 and len(refused) >= 25


def test_the_fixture_was_made_by_the_website_s_next_auth():
    """A new next-auth (or jose) in the website means new tokens: mint the fixture again (see mint.mjs)."""
    package = json.loads((REPO / "frontend" / "package.json").read_text())
    lock = (REPO / "frontend" / "pnpm-lock.yaml").read_text()
    made = FIXTURE["made_by"]
    assert re.search(r"^  next-auth@%s[(:]" % re.escape(made["nextAuth"]), lock, re.M), "next-auth changed: mint again"
    assert re.search(r"^  jose@%s:" % re.escape(made["jose"]), lock, re.M), "jose changed: mint again"
    assert package["dependencies"]["next-auth"].lstrip("^~").split(".")[0] == made["nextAuth"].split(".")[0] == "4"


def test_the_website_still_signs_in_as_the_check_assumes():
    """The rules come from the website's auth options: JWT sessions, NEXTAUTH_SECRET, the name callback, no own
    cookie names, no own encode or decode. A change there must come here too."""
    text = (REPO / "frontend" / "src" / "lib" / "auth.ts").read_text()
    options = text[text.index("export const authOptions"):]
    assert "secret: process.env.NEXTAUTH_SECRET," in options
    assert re.search(r'session:\s*\{\s*strategy:\s*"jwt",?\s*\}', options)
    assert "token.name ??= token.email;" in options
    outside_providers = options[:options.index("providers:")] + options[options.index("callbacks:"):]
    for absent in ("cookies:", "useSecureCookies", "jwt: {", "encode:", "decode:", "maxAge:"):
        assert absent not in outside_providers, absent


def test_the_routes_use_get_server_session_only():
    """The website's code reads the session with getServerSession (cookies), never with getToken (which would also
    read an Authorization header)."""
    src = REPO / "frontend" / "src"
    users = [p for p in src.rglob("*.ts") if "getToken" in p.read_text()]
    assert users == []


def test_the_key_is_next_auth_s():
    key = S.encryption_key(FIXTURE["secret"])
    assert len(key) == 32
    assert S.encryption_key(FIXTURE["secret"]) is key  # derived once per secret
    assert S.encryption_key(FIXTURE["wrong_secret"]) != key


def test_the_cookie_header_is_read_as_next_reads_it():
    # what Next's parseCookie (@edge-runtime/cookies) gives for the same header: [a 3] [b "x y"] [c 2] [d true]
    assert S.parse_cookie_header("a=1; b=x%20y;c=2;  d; e=%zz; a=3") == {"a": "3", "b": "x y", "c": "2", "d": "true"}
    assert S.parse_cookie_header("") == {}
    with pytest.raises(ValueError):
        S.decode_uri_component("%C3")
    assert S.decode_uri_component("%C3%BC") == "ü"


def test_chunks_are_put_in_order_as_v8_sorts_them():
    cookies = {"next-auth.session-token.1": "B", "next-auth.session-token.0": "A", "next-auth.session-token.2": "C"}
    assert S.session_token(cookies, S.PLAIN_COOKIE) == "ABC"
    assert S.session_token({"next-auth.session-token": "T"}, S.PLAIN_COOKIE) == "T"
    assert S.session_token({"other": "T"}, S.PLAIN_COOKIE) == ""
    # a name without a number among chunks: V8's order (the comparator's NaN is neither below nor above 0)
    mixed = {"next-auth.session-token.1": "B", "next-auth.session-token": "", "next-auth.session-token.0": "A"}
    assert S.session_token(mixed, S.PLAIN_COOKIE) == "BA"
    assert S.js_parse_int("0x1f") == 31 and S.js_parse_int(" 7abc") == 7
    assert S.js_parse_int("session-token") != S.js_parse_int("session-token")  # NaN


def test_the_cookie_name_follows_the_site():
    https = S.SessionSettings(secret="s", site="https://spot.example.org", trust_host=False)
    http = S.SessionSettings(secret="s", site="http://localhost:3000", trust_host=False)
    trusted = S.SessionSettings(secret="s", site=None, trust_host=True)
    assert S.cookie_name(https, {}) == S.SECURE_COOKIE
    assert S.cookie_name(http, {}) == S.PLAIN_COOKIE
    assert S.cookie_name(S.SessionSettings("s", None, False), {"x-forwarded-proto": "https"}) == S.PLAIN_COOKIE
    assert S.cookie_name(trusted, {"x-forwarded-proto": "http"}) == S.PLAIN_COOKIE
    assert S.cookie_name(trusted, {"x-forwarded-proto": "https"}) == S.SECURE_COOKIE
    assert S.cookie_name(trusted, {}) == S.SECURE_COOKIE
    assert S.SessionSettings.load({"VERCEL": "1"}).trust_host
    assert not S.SessionSettings.load({"VERCEL": "", "AUTH_TRUST_HOST": "1"}).trust_host  # VERCEL ?? AUTH_TRUST_HOST


def test_the_authorization_header_is_never_read():
    token = FIXTURE["long"]["ann"]["plain"]
    settings = S.SessionSettings(secret=FIXTURE["secret"], site="http://localhost:3000", trust_host=False)
    assert S.read_session(settings, {"authorization": "Bearer " + token}) is None
    assert S.read_session(settings, {"cookie": "next-auth.session-token=" + token}) == {
        "user": {"name": "Ann", "email": "ann@example.org"}}
