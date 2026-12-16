"""The website's routes in the API (spot_api.web): the cases of the website's own tests of those routes, run against the
API over HTTP, signed in with session cookies that next-auth itself minted (fixtures/nextauth/tokens.json), with an
in-memory MongoDB (web_fake_mongo.py, the twin of the website's tests/unit/helpers/fakeMongo.ts)."""

import datetime as dt
import json
import re
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_api.app import create_app
from spot_api.web import WebModule, records, store
from spot_api.web.jsjson import stringify
from web_fake_mongo import FakeMongo

HERE = Path(__file__).resolve().parent
FRONTEND = HERE.parents[1] / "frontend"
TOKENS = json.loads((HERE / "fixtures" / "nextauth" / "tokens.json").read_text())
DAY = 86_400


def cookie(user="ann", kind="plain"):
    return {"cookie": "next-auth.session-token=" + TOKENS["long"][user][kind]}


ANN, BOB, DEE, NO_ACCOUNT = cookie("ann"), cookie("bob"), cookie("dw"), cookie("noaccount")
UNSIGNED = {}


class Clock:
    def __init__(self):
        self.now = time.time()

    def __call__(self):
        return self.now


@pytest.fixture
def web(secret):
    """`web(**env)`: a client of the API with the web module only, and its fake database."""
    made = []

    def make(**env):
        settings = {"NEXTAUTH_SECRET": TOKENS["secret"], "NEXTAUTH_URL": "http://localhost:3000", "APP_SALT": "pepper",
                    "MONGODB_URI": "mongodb://fake", "MONGODB_DBNAME": "spot", "LOG_PRUNE_INTERVAL_SECONDS": "0"}
        settings.update({k: v for k, v in env.items() if v is not None})
        for k in [k for k, v in env.items() if v is None]:
            settings.pop(k, None)
        mongo, clock = FakeMongo(), Clock()
        client = TestClient(create_app([WebModule(env=settings, client_factory=mongo.factory, clock=clock)]))
        client.__enter__()
        made.append(client)
        client.mongo, client.clock = mongo, clock
        return client

    yield make
    for client in made:
        client.__exit__(None, None, None)


def body(response):
    return json.loads(response.content)


def settle():
    """Waits for the disk limit's background checks."""
    for thread in threading.enumerate():
        if thread.name.startswith("disk-limit-"):
            thread.join(5)


# --- the sign-in, as the routes see it ---------------------------------------------------------------------------------

def test_every_route_answers_401_without_a_session_and_stores_nothing(web):
    c = web()
    error = {"status": "error", "errorType": "unauthenticated", "message": "unauthenticated"}
    plain = {"status": "error", "message": "unauthenticated"}
    for method, path, payload, expected in (
        ("GET", "/api/consent", None, error), ("POST", "/api/consent", {"agreed": True}, error),
        ("POST", "/api/saveSession", {"data": {}}, plain), ("POST", "/api/saveFeedback", {"data": {}}, plain),
        ("POST", "/api/signal", {"name": "undo"}, plain), ("POST", "/api/reportFlag", {"message": "x"}, plain),
        ("POST", "/api/trackError", {"errorType": "x"}, plain),
    ):
        for headers in (UNSIGNED, cookie("ann", "expired"), cookie("ann", "wrongSecret"),
                        {"cookie": "__Secure-next-auth.session-token=" + TOKENS["long"]["ann"]["plain"]},
                        {"authorization": "Bearer " + TOKENS["long"]["ann"]["plain"]}):
            r = c.request(method, path, json=payload, headers=headers)
            assert (r.status_code, body(r)) == (401, expected), (path, headers)
            assert r.headers["content-type"] == "application/json"
    assert c.mongo._docs == {} or all(not docs for docs in c.mongo._docs.values())


def test_a_session_without_a_name_is_signed_in_for_some_routes_only(web):
    """`{user: {}}` (a token without name and email): a session, but no user id and no name."""
    c = web()
    assert c.post("/api/saveSession", json={"data": {"a": 1}}, headers=NO_ACCOUNT).status_code == 200
    assert c.mongo.docs("sessions")[0]["userId"] is None
    assert c.post("/api/saveFeedback", json={"data": {"feedback": True}}, headers=NO_ACCOUNT).status_code == 200
    assert c.post("/api/signal", json={"name": "undo"}, headers=NO_ACCOUNT).status_code == 401
    assert c.post("/api/reportFlag", json={"message": "x"}, headers=NO_ACCOUNT).status_code == 401
    assert c.post("/api/trackError", json={"errorType": "x"}, headers=NO_ACCOUNT).status_code == 401
    assert c.get("/api/consent", headers=NO_ACCOUNT).status_code == 401


def test_without_a_secret_the_routes_that_read_the_session_fail_as_the_website_s_did(web):
    c = web(NEXTAUTH_SECRET=None)
    for method, path in (("GET", "/api/consent"), ("POST", "/api/saveSession"), ("POST", "/api/trackError")):
        r = c.request(method, path, json={}, headers=ANN)
        assert (r.status_code, r.content) == (500, b"")
        r = c.request(method, path, json={})
        assert (r.status_code, r.content) == (500, b"")
    assert c.get("/api/getSession?id=x").status_code == 404  # needs no session


def test_the_routes_need_no_service_token_and_unknown_paths_under_api_are_404(web):
    c = web()  # SERVICE_TOKEN_SECRET is set: the API's other routes want a token
    assert c.get("/api/consent", headers=ANN).status_code == 200
    assert c.get("/api/nothing-here", headers=ANN).status_code == 404
    assert c.get("/api/auth/session").status_code == 404  # next-auth's stay in the website


# --- /api/consent (the website's logConsent and consentLooseEnds tests) -----------------------------------------------

def test_consent_is_kept_per_user_with_its_time_and_version(web):
    c = web()
    assert body(c.get("/api/consent", headers=ANN)) == {"agreed": None, "version": None, "date": None,
                                                          "wordingChanged": False}
    c.clock.now = dt.datetime(2026, 12, 16, 12, 0, 0, 123000, tzinfo=dt.timezone.utc).timestamp()
    r = c.post("/api/consent", json={"agreed": True}, headers=ANN)
    assert r.status_code == 200
    assert r.content == (b'{"agreed":true,"version":"%s","date":"2026-12-16T12:00:00.123Z"}'
                         % records.CONSENT_VERSION.encode())
    assert body(c.get("/api/consent", headers=ANN)) == {"agreed": True, "version": records.CONSENT_VERSION,
                                                          "date": "2026-12-16T12:00:00.123Z", "wordingChanged": False}
    [stored] = c.mongo.docs("consents")
    assert stored["agreed"] is True and stored["version"] == records.CONSENT_VERSION
    assert isinstance(stored["date"], dt.datetime)
    assert re.fullmatch(r"[0-9a-f]{16}", stored["_id"]) and "ann@example.org" not in stringify(stored)
    assert c.get("/api/consent", headers=BOB).json()["agreed"] is None  # another user


def test_consent_refuses_a_non_boolean_and_a_large_body(web):
    c = web()
    r = c.post("/api/consent", json={"agreed": "yes"}, headers=ANN)
    assert (r.status_code, body(r)) == (400, {"status": "error", "errorType": "badRequest", "message": "badRequest"})
    r = c.post("/api/consent", content=b"[true]", headers=ANN)
    assert (r.status_code, body(r)) == (400, {"status": "error", "errorType": "badRequest",
                                              "message": "badRequest: the request body must be a JSON object"})
    r = c.post("/api/consent", json={"agreed": True, "pad": "x" * 1100}, headers=ANN)
    assert (r.status_code, body(r)) == (413, {"status": "error", "errorType": "payloadTooLarge",
                                              "message": "payloadTooLarge: the request body is larger than 1024 bytes"})
    assert c.mongo.docs("consents") == []


def test_consent_withdrawn_and_given_again_keeps_a_history_of_50(web):
    c = web()
    for i in range(60):
        c.post("/api/consent", json={"agreed": i % 2 == 0}, headers=ANN)
    [stored] = c.mongo.docs("consents")
    assert stored["agreed"] is False and len(stored["history"]) == 50
    assert body(c.get("/api/consent", headers=ANN))["agreed"] is False


def test_an_agreement_to_an_older_wording_is_asked_again(web):
    c = web()
    c.post("/api/consent", json={"agreed": True}, headers=ANN)
    c.mongo.docs("consents")[0]["version"] = "draft-older"
    assert body(c.get("/api/consent", headers=ANN)) | {"date": None} == {
        "agreed": None, "version": "draft-older", "date": None, "wordingChanged": True}
    c.post("/api/consent", json={"agreed": True}, headers=ANN)
    assert body(c.get("/api/consent", headers=ANN))["wordingChanged"] is False


def test_a_consent_that_cannot_be_saved_is_a_503_and_an_unreadable_one_counts_as_none(web):
    c = web()
    c.mongo.fail = "connection refused"
    r = c.post("/api/consent", json={"agreed": True}, headers=ANN)
    assert (r.status_code, body(r)) == (503, {"status": "error", "errorType": "consentNotSaved",
                                              "message": "consentNotSaved"})
    assert body(c.get("/api/consent", headers=ANN))["agreed"] is None


# --- /api/saveSession, /api/getSession (shareLink, shareLinkExpiry, errorReportSize, diskLimit) -----------------------

def test_a_saved_session_has_a_pseudonymous_owner_and_an_expired_link_is_gone(web):
    c = web()
    r = c.post("/api/saveSession", json={"data": {"useSpotQueryStore": {}}}, headers=ANN)
    assert r.status_code == 200
    answer = body(r)
    assert list(answer) == ["status", "message", "id"]
    assert answer["status"] == "success" and answer["message"] == "sessionSuccessfullySaved"
    assert re.fullmatch(r"[1-9a-km-zA-HJ-NP-Z]{22}", answer["id"])
    [doc] = c.mongo.docs("sessions")
    assert list(doc)[:4] == ["id", "settings", "date", "userId"]
    assert re.fullmatch(r"[0-9a-f]{16}", doc["userId"]) and "ann@example.org" not in stringify(doc)

    get = lambda: c.get("/api/getSession", params={"id": answer["id"]})  # noqa: E731 - no sign-in needed
    r = get()
    assert (r.status_code, r.content) == (200, b'{"status":"success","message":"sessionFound","data":{"useSpotQueryStore":{}}}')
    doc["date"] = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=31)
    r = get()
    assert (r.status_code, body(r)) == (404, {"status": "error", "errorType": "sessionNotFound",
                                              "message": "sessionNotFound"})


def test_a_kept_session_never_expires(web):
    c = web(SESSION_TTL_DAYS="keep")
    saved = body(c.post("/api/saveSession", json={"data": {"x": 1}}, headers=ANN))
    c.mongo.docs("sessions")[0]["date"] = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=400)
    assert c.get("/api/getSession", params={"id": saved["id"]}).status_code == 200


def test_get_session_without_an_id_or_an_unknown_one(web):
    c = web()
    r = c.get("/api/getSession")
    assert (r.status_code, r.content) == (400, b'{"message":"missingSessionId","status":"error"}')
    assert c.get("/api/getSession?id=").status_code == 400
    assert c.get("/api/getSession?id=doesnotexist").status_code == 404
    c.mongo.docs("sessions").append({"id": "nodata", "settings": {"x": 1}, "date": dt.datetime.now(dt.timezone.utc)})
    assert c.get("/api/getSession?id=nodata").status_code == 404


def test_a_session_over_1_mb_is_a_413_and_nothing_is_stored(web):
    c = web()
    r = c.post("/api/saveSession", json={"data": {"big": "x" * 1_100_000}}, headers=ANN)
    assert r.status_code == 413 and body(r)["errorType"] == "payloadTooLarge"
    assert c.mongo.docs("sessions") == []


def test_a_stored_session_gets_the_ttl_index_of_session_ttl_days(web):
    c = web(SESSION_TTL_DAYS="180")
    assert c.post("/api/saveSession", json={"data": {"useSpotQueryStore": {}}}, headers=ANN).status_code == 200
    assert {"collection": "sessions", "options": {"name": "date_ttl", "expireAfterSeconds": 180 * DAY}} in c.mongo.ttl


def test_a_database_that_is_down_is_a_500_with_the_driver_s_message(web):
    c = web()
    c.mongo.fail = "connection refused"
    r = c.post("/api/saveSession", json={"data": {}}, headers=ANN)
    assert (r.status_code, body(r)) == (500, {"status": "error", "message": "errorAddingData",
                                              "error": "connection refused"})
    r = c.get("/api/getSession?id=abc")
    assert (r.status_code, body(r)) == (500, {"status": "error", "message": "errorFindingSession",
                                              "error": "connection refused"})


@pytest.mark.parametrize("collection,path,payload", [
    ("sessions", "/api/saveSession", {"data": {}}),
    ("feedback", "/api/saveFeedback", {"rating": "up"}),
    ("signals", "/api/signal", {"name": "undo"}),
    ("flag_reports", "/api/reportFlag", {"message": "x"}),
    ("errors", "/api/trackError", {"errorType": "x"}),
])
def test_a_write_prunes_the_oldest_records_of_its_store(web, collection, path, payload):
    c = web(LOG_DISK_LIMIT="3000")
    docs = c.mongo.docs(collection)
    t0 = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
    for i in range(100):
        docs.append({"_id": "old-%d" % i, "n": i, "date": t0 + dt.timedelta(minutes=i), "pad": "x" * 200})
    assert c.post(path, json=payload, headers=ANN).status_code == 200
    settle()
    assert len(docs) < 20
    assert not any(d.get("n") == 0 for d in docs)
    assert any("n" not in d for d in docs)  # the new one stays


def test_consent_answers_prune_the_consents(web):
    c = web(LOG_DISK_LIMIT="3000")
    docs = c.mongo.docs("consents")
    t0 = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
    docs.extend({"_id": "user-%d" % i, "date": t0 + dt.timedelta(minutes=i), "pad": "x" * 200} for i in range(100))
    c.post("/api/consent", json={"agreed": True}, headers=ANN)
    settle()
    assert len(docs) < 20 and not any(d["_id"] == "user-0" for d in docs)


# --- /api/saveFeedback (consentLooseEnds, interface36) ----------------------------------------------------------------

COMMENT = "the map was slow near the river"
FEEDBACK = {"data": {"sessionLink": "abc123", "feedback": False, "text": COMMENT, "feedbackId": "f1",
                     "reasons": ["place", "nonsense", "distance"]}}


def test_feedback_without_the_agreement_keeps_the_thumbs_only(web):
    c = web()
    c.post("/api/consent", json={"agreed": False}, headers=ANN)
    r = c.post("/api/saveFeedback", json=FEEDBACK, headers=ANN)
    assert r.status_code == 200 and body(r)["message"] == "sessionSuccessfullySaved"
    [record] = c.mongo.docs("feedback")
    assert list(record)[:5] == ["id", "feedback", "consent", "consentVersion", "date"]
    assert record["feedback"] == {"data": {"feedback": False, "feedbackId": "f1", "reasons": ["place", "distance"]}}
    assert record["consent"] is False and record["consentVersion"] == records.CONSENT_VERSION
    assert COMMENT not in stringify(record) and "abc123" not in stringify(record)


def test_feedback_with_the_agreement_keeps_the_link_and_the_comment_unless_the_page_says_no(web):
    c = web()
    c.post("/api/consent", json={"agreed": True}, headers=ANN)
    c.post("/api/saveFeedback", json=FEEDBACK, headers=ANN)
    [record] = c.mongo.docs("feedback")
    assert record["consent"] is True and record["consentVersion"] == records.CONSENT_VERSION
    assert record["feedback"] == {"data": {"sessionLink": "abc123", "feedback": False, "text": COMMENT,
                                           "feedbackId": "f1", "reasons": ["place", "distance"]}}
    c.post("/api/saveFeedback", json=FEEDBACK, headers={**ANN, "X-Spot-Log-Consent": " No "})
    assert COMMENT not in stringify(c.mongo.docs("feedback")[-1])


def test_feedback_without_any_answer_has_no_consent_version(web):
    c = web()
    c.post("/api/saveFeedback", json={"data": {"feedback": True}}, headers=DEE)
    [record] = c.mongo.docs("feedback")
    assert record["consent"] is False and record["consentVersion"] is None
    assert c.post("/api/saveFeedback", content=b"null", headers=DEE).status_code == 400


# --- /api/signal (interface36) ----------------------------------------------------------------------------------------

def test_signals_are_a_name_and_a_time_and_only_the_two_known_names(web):
    c = web()
    r = c.post("/api/signal", json={"name": "undo", "text": "my private words"}, headers=ANN)
    assert (r.status_code, r.content) == (200, b'{"status":"success"}')
    [doc] = c.mongo.docs("signals")
    assert sorted(k for k in doc if k != "_id") == ["date", "name", "userId"] and doc["name"] == "undo"
    r = c.post("/api/signal", json={"name": "anything"}, headers=ANN)
    assert (r.status_code, body(r)) == (400, {"status": "error", "message": "unknownSignal"})
    assert c.post("/api/signal", json={}, headers=ANN).status_code == 400
    assert c.post("/api/signal", json={"name": "handEdit"}).status_code == 401
    assert len(c.mongo.docs("signals")) == 1


def test_one_signal_per_user_and_name_in_five_seconds(web):
    c = web()
    assert c.post("/api/signal", json={"name": "undo"}, headers=ANN).status_code == 200
    r = c.post("/api/signal", json={"name": "undo"}, headers=ANN)
    assert (r.status_code, body(r)) == (429, {"status": "error", "message": "rateLimited"})
    assert c.post("/api/signal", json={"name": "handEdit"}, headers=ANN).status_code == 200
    assert c.post("/api/signal", json={"name": "undo"}, headers=BOB).status_code == 200
    c.mongo.docs("signals")[0]["date"] -= dt.timedelta(seconds=6)
    assert c.post("/api/signal", json={"name": "undo"}, headers=ANN).status_code == 200
    assert len(c.mongo.docs("signals")) == 4
    c.mongo.fail = "down"
    r = c.post("/api/signal", json={"name": "undo"}, headers=DEE)
    assert (r.status_code, body(r)) == (500, {"status": "error", "message": "errorAddingData"})


# --- /api/reportFlag (notices35a) -------------------------------------------------------------------------------------

def test_a_flag_report_is_stored_only_when_sent_and_not_empty(web):
    c = web()
    r = c.post("/api/reportFlag", json={"message": " an invented message ", "rule": "code", "matched": ["bridge", 3],
                                        "language": "en"}, headers=ANN)
    assert (r.status_code, r.content) == (200, b'{"status":"success"}')
    [doc] = c.mongo.docs("flag_reports")
    assert {k: doc[k] for k in ("message", "rule", "matched", "language")} == {
        "message": "an invented message", "rule": "code", "matched": ["bridge"], "language": "en"}
    assert doc["userId"]
    r = c.post("/api/reportFlag", json={"message": "  "}, headers=ANN)
    assert (r.status_code, body(r)) == (400, {"status": "error", "message": "emptyMessage"})
    assert c.post("/api/reportFlag", json={"message": "x"}).status_code == 401
    assert len(c.mongo.docs("flag_reports")) == 1
    c.post("/api/reportFlag", json={"message": "m" * 3000, "rule": "r" * 30, "language": "english-long",
                                    "matched": ["w" * 50] * 10}, headers=ANN)
    doc = c.mongo.docs("flag_reports")[-1]
    assert (len(doc["message"]), doc["rule"], doc["language"], doc["matched"]) == (2000, "r" * 20, "english-", ["w" * 40] * 8)
    assert doc["date"].tzinfo is not None


# --- /api/trackError (errorRecord) ------------------------------------------------------------------------------------

AREA = {"area": {"type": "polygon", "value": "Bonn", "geometry": {
    "type": "Polygon", "coordinates": [[[7 + i / 1e6, 50.7 + i / 1e6] for i in range(200)]]}}, "nodes": [], "edges": []}


def test_an_error_record_of_a_signed_in_user_is_stored_with_its_query_summarised(web):
    c = web(REQUEST_LOG="full", VERCEL_GIT_COMMIT_SHA="0123456789abcdef")
    r = c.post("/api/trackError", json={"errorType": "noResults", "spotQuery": AREA, "requestId": "req-12345678",
                                        "route": "app", "message": "m", "params": {"sessionLink": "s1"}},
               headers={**BOB, "user-agent": "test"})
    assert r.status_code == 200
    answer = body(r)
    assert list(answer) == ["status", "message", "id"] and answer["message"] == "errorLogged"
    [doc] = c.mongo.docs("errors")
    assert list(doc)[:20] == ["id", "date", "errorType", "severity", "source", "route", "message", "stack", "status",
                              "sessionLink", "userId", "prompt", "spotQuery", "consent", "consentVersion", "userAgent",
                              "requestId", "commit", "error", "_id"]
    assert doc["id"] == answer["id"] and doc["source"] == "client" and doc["severity"] == "error"
    assert re.fullmatch(r"[0-9a-f]{16}", doc["userId"])
    assert doc["spotQuery"]["area"]["geometry"]["summarised"] is True
    assert doc["spotQuery"]["area"]["geometry"]["points"] == 200
    assert (doc["commit"], doc["requestId"], doc["userAgent"], doc["sessionLink"]) == ("0123456", "req-12345678", "test", "s1")
    assert doc["error"] == {"params": {"errorType": "noResults", "sessionLink": "s1"}}


def test_an_error_record_without_the_agreement_keeps_no_text(web):
    c = web()  # REQUEST_LOG=consent, the default
    c.post("/api/trackError", json={"errorType": "x" * 150, "message": "private", "prompt": "private", "stack": "s"},
           headers=ANN)
    [doc] = c.mongo.docs("errors")
    assert doc["message"] is None and doc["prompt"] is None and doc["stack"] is None
    assert doc["errorType"] == "x" * 100 and doc["consent"] is False and doc["consentVersion"] is None
    c.post("/api/consent", json={"agreed": True}, headers=ANN)
    c.post("/api/trackError", json={"message": "kept", "severity": "info"}, headers=ANN)
    doc = c.mongo.docs("errors")[-1]
    assert (doc["message"], doc["consent"], doc["severity"], doc["errorType"]) == (
        "kept", True, "info", "Unknown error occurred")
    c.post("/api/trackError", json={"message": "said no"}, headers={**ANN, "x-spot-log-consent": "no"})
    assert c.mongo.docs("errors")[-1]["message"] is None


def test_an_error_record_over_16_kb_counted_in_bytes_is_a_413(web):
    c = web()
    r = c.post("/api/trackError", json={"errorType": "x", "message": "m" * 17_000}, headers=ANN)
    assert (r.status_code, body(r)) == (413, {"status": "error", "message": "payloadTooLarge"})
    r = c.post("/api/trackError", content=json.dumps({"errorType": "x", "message": "ü" * 9_000},
                                                     ensure_ascii=False).encode(), headers=DEE)
    assert r.status_code == 413
    assert c.mongo.docs("errors") == []


def test_an_error_record_that_is_not_a_json_object_is_a_400(web):
    c = web()
    for raw in (b"{", b"[]", b"null", b"3", b""):
        r = c.post("/api/trackError", content=raw, headers=ANN)
        assert (r.status_code, body(r)) == (400, {"status": "error", "message": "invalidJson"}), raw


def test_error_records_are_limited_to_30_a_minute_per_user(web):
    c = web()
    for _ in range(30):
        assert c.post("/api/trackError", json={"errorType": "x"}, headers=ANN).status_code == 200
    r = c.post("/api/trackError", json={"errorType": "x"}, headers=ANN)
    assert (r.status_code, body(r)) == (429, {"status": "error", "message": "rateLimited"})
    assert c.post("/api/trackError", json={"errorType": "x"}, headers=BOB).status_code == 200
    c.clock.now += 61
    assert c.post("/api/trackError", json={"errorType": "x"}, headers=ANN).status_code == 200


def test_error_records_counted_in_the_database_are_limited_too(web):
    c = web()
    user = records.anonymize_user({"user": {"name": "Dee", "email": "dee@dw.com"}}, {"APP_SALT": "pepper"})
    assert user.startswith("DW-")
    now = dt.datetime.fromtimestamp(c.clock.now, dt.timezone.utc)
    c.mongo.docs("errors").extend({"userId": user, "source": "client", "date": now} for _ in range(30))
    assert c.post("/api/trackError", json={"errorType": "x"}, headers=DEE).status_code == 429
    c.mongo.fail = "down"
    r = c.post("/api/trackError", json={"errorType": "x"}, headers=BOB)
    assert (r.status_code, body(r)) == (500, {"status": "error", "message": "errorAddingData"})


# --- the same settings and constants as the website -------------------------------------------------------------------

def _frontend(path):
    return (FRONTEND / path).read_text()


def test_the_constants_are_the_website_s():
    consent = _frontend("src/lib/consent.ts")
    assert 'CONSENT_VERSION = "%s";' % records.CONSENT_VERSION in consent
    assert 'CONSENT_HEADER = "X-Spot-Log-Consent";' in consent and records.CONSENT_HEADER == "x-spot-log-consent"
    interface = _frontend("src/lib/interface36.ts")
    block = interface[interface.index("FEEDBACK_REASONS = ["):interface.index("] as const;", interface.index("FEEDBACK_REASONS"))]
    assert tuple(re.findall(r'id: "(\w+)"', block)) == records.FEEDBACK_REASONS
    assert 'SIGNALS = [%s] as const;' % ", ".join('"%s"' % s for s in records.SIGNALS) in interface
    disk = _frontend("src/lib/diskLimit.ts")
    block = disk[disk.index("export const STORES = ["):disk.index("] as const;", disk.index("export const STORES"))]
    assert dict(re.findall(r'collection: "(\w+)", field: "(\w+)"', block)) == store.STORES
    db = _frontend("src/lib/db.ts")
    block = db[db.index("export const RETENTION = ["):db.index("] as const;", db.index("export const RETENTION"))]
    assert tuple(re.findall(r'setting: "(\w+)", collection: "(\w+)", field: "(\w+)"', block)) == store.RETENTION


def test_the_moved_routes_are_gone_from_the_website_and_the_rewrite_sends_them_here():
    api = FRONTEND / "src" / "app" / "api"
    for route in ("consent", "saveSession", "getSession", "saveFeedback", "signal", "reportFlag", "trackError"):
        assert not (api / route).exists(), route
    assert (api / "auth" / "[...nextauth]" / "route.ts").exists()
    config = _frontend("next.config.js")
    assert 'source: "/api/:path((?!auth(?:/|$)).*)", destination: `${SPOT_API_URL}/api/:path`' in config


def test_ids_are_short_uuid_s():
    import uuid

    # what short-uuid 6 (the website's) makes of the same UUIDs: createTranslator().fromUUID(...)
    assert records.short_uuid(uuid.UUID(int=0)) == "1" * 22
    assert records.short_uuid(uuid.UUID("ffffffff-ffff-ffff-ffff-ffffffffffff")) == "xBuEXKpA6iqZQK5Kf2TnkV"
    assert records.short_uuid(uuid.UUID("0123e456-7890-4abc-8def-0123456789ab")) == "19aDd11XuBahdRHJQu3t4z"
    ids = {records.short_uuid() for _ in range(200)}
    assert len(ids) == 200 and all(re.fullmatch(r"[1-9a-km-zA-HJ-NP-Z]{22}", i) for i in ids)


def test_a_junk_setting_stops_the_start(secret):
    for env in ({"LOG_DISK_LIMIT": "5 parsecs"}, {"SESSION_TTL_DAYS": "0"}, {"MONGODB_MAX_POOL_SIZE": "ten"}):
        app = create_app([WebModule(env=env, client_factory=FakeMongo().factory)])
        with pytest.raises(RuntimeError, match=list(env)[0]):
            with TestClient(app):
                pass


def test_every_answer_under_api_has_the_website_s_security_headers(web):
    from spot_api.web.module import SECURITY_HEADERS

    config = _frontend("next.config.js")
    block = config[config.index("const SECURITY_HEADERS = ["):config.index("];", config.index("const SECURITY_HEADERS"))]
    pairs = re.findall(r'key: "([^"]+)",\s*(?://[^\n]*\n\s*)?value: "([^"]+)"', block)
    assert tuple(pairs) == SECURITY_HEADERS
    c = web()
    for r in (c.get("/api/consent"), c.get("/api/consent", headers=ANN), c.get("/api/nothing"), c.put("/api/signal"),
              c.post("/api/saveSession", content=b"[", headers=ANN)):
        assert all(r.headers.get(name) == value for name, value in SECURITY_HEADERS), r.status_code
    assert "X-Frame-Options" not in c.get("/live").headers


def test_the_other_methods_are_answered_as_next_answered_them(web):
    """Measured on the website before the move: HEAD runs the GET without a body, OPTIONS is a 204 with Allow, any
    other method a 405 without a body."""
    c = web()
    r = c.head("/api/consent", headers=ANN)
    assert (r.status_code, r.content, r.headers["content-type"]) == (200, b"", "application/json")
    assert c.head("/api/getSession?id=x").status_code == 404
    assert c.head("/api/signal").status_code == 405
    for path, allow in (("/api/consent", "GET, HEAD, OPTIONS, POST"), ("/api/getSession", "GET, HEAD, OPTIONS"),
                        ("/api/signal", "OPTIONS, POST"), ("/api/trackError", "OPTIONS, POST")):
        r = c.options(path)
        assert (r.status_code, r.content, r.headers["allow"]) == (204, b"", allow)
    for method, path in (("PUT", "/api/consent"), ("DELETE", "/api/getSession"), ("PATCH", "/api/saveSession"),
                         ("GET", "/api/signal"), ("POST", "/api/getSession")):
        r = c.request(method, path, headers=ANN)
        assert (r.status_code, r.content, "content-type" in r.headers, "allow" in r.headers) == (405, b"", False, False)


def test_numbers_are_stored_and_answered_as_node_did(web):
    """Compared with the website: 1.0 is stored as an int32, -0 as a double with its sign, 1e21 as a double; the
    answer writes them as JSON.stringify does."""
    import math

    c = web()
    saved = body(c.post("/api/saveSession", content=b'{"data":{"n":[1.0,-0.0,-0,1e21,2147483648,0.1]}}', headers=ANN))
    n = c.mongo.docs("sessions")[0]["settings"]["data"]["n"]
    assert [type(v).__name__ for v in n] == ["int", "float", "float", "float", "float", "float"]
    assert math.copysign(1, n[1]) < 0
    r = c.get("/api/getSession", params={"id": saved["id"]})
    assert r.content.endswith(b'"data":{"n":[1,0,0,1e+21,2147483648,0.1]}}')
