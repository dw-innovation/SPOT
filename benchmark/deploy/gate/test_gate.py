"""Tests of the password page (gate.py): the cookie, the password check against Caddy-made bcrypt hashes, the attempt
limit, which requests count as page views and where the form may send the visitor. Run from this folder:
    python -m pytest test_gate.py        (bcrypt needs the system's libcrypt, as in the image)"""

import time

import gate

# `caddy hash-password --plaintext right-password` (cost 14 as Caddy makes them); a test value, no real password
HASH = "$2a$14$GEpWxLShYSvmh4PGQQYWWui4yNbS4NI6iJbvoxOmO9Q.EfMta3hRa"


def test_verify_password_with_a_caddy_hash():
    assert gate.verify_password("right-password", HASH)
    assert not gate.verify_password("wrong-password", HASH)
    assert not gate.verify_password("right-password", "scrypt:abc:def")
    assert not gate.verify_password("right-password", "")


def test_cookie_signed_per_site_and_hash_and_expires():
    now = time.time()
    value = gate.make_cookie("spot", "k" * 64, HASH, now)
    assert gate.valid_cookie(value, "spot", "k" * 64, HASH, now)
    assert not gate.valid_cookie(value, "status", "k" * 64, HASH, now)  # one site's cookie does not open the other
    assert not gate.valid_cookie(value, "spot", "x" * 64, HASH, now)  # another key
    assert not gate.valid_cookie(value, "spot", "k" * 64, HASH[:-1] + "x", now)  # a new password ends the cookie
    assert not gate.valid_cookie(value, "spot", "k" * 64, HASH, now + gate.COOKIE_MAX_AGE + 1)
    expires, _, signature = value.partition(".")
    assert not gate.valid_cookie(f"{int(expires) + 1000}.{signature}", "spot", "k" * 64, HASH, now)
    for bad in (None, "", "abc", "1.2.3", f".{signature}"):
        assert not gate.valid_cookie(bad, "spot", "k" * 64, HASH, now)


def test_attempts_are_limited_per_site_and_address():
    gate._attempts.clear()
    now = 1_000_000.0
    results = [gate.attempt_allowed("spot", "10.0.0.1", now)[0] for _ in range(gate.ATTEMPTS_MAX + 1)]
    assert results == [True] * gate.ATTEMPTS_MAX + [False]
    assert gate.attempt_allowed("spot", "10.0.0.2", now)[0]
    assert gate.attempt_allowed("status", "10.0.0.1", now)[0]
    assert gate.attempt_allowed("spot", "10.0.0.1", now + gate.ATTEMPTS_WINDOW + 1)[0]


def test_page_views():
    assert gate.is_page_view("GET", "/")
    assert gate.is_page_view("GET", "/some/page?x=1")
    assert not gate.is_page_view("GET", "/api/health")
    assert not gate.is_page_view("GET", "/_next/static/x.js")
    assert not gate.is_page_view("GET", "/analytics/api/stats")
    assert not gate.is_page_view("POST", "/")
    assert gate.is_page_view("GET", "/api/auth/callback/email?token=x", "navigate")


def test_safe_next():
    assert gate.safe_next("/analytics/") == "/analytics/"
    for bad in (None, "", "https://example.org", "//example.org", "/\\example.org", "/_spot-gate/login"):
        assert gate.safe_next(bad) == "/"


def test_page_escapes_and_has_the_form():
    body = gate.page("spot", "n0nce", "wrong", '/x?"><script>').decode()
    assert "Open the demo" in body and 'nonce="n0nce"' in body
    assert "That is not the password." in body
    assert '"><script>' not in body


def test_each_site_has_its_own_mark():
    spot, status = gate.page("spot", "n").decode(), gate.page("status", "n").decode()
    assert "#5A2ED7" in spot and "#0f766e" not in spot
    assert "#0f766e" in status and "#5A2ED7" not in status
    assert b"#8100bf" in gate.ICON["spot"] and b"#0f766e" in gate.ICON["status"]
