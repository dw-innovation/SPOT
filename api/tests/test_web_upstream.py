"""The website's routes that asked another service (spot_api.web.upstream), over HTTP, signed in with next-auth's own cookies,
with the chat, the NLP, the query and the tag search replaced by stand-ins and an in-memory MongoDB."""

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from spot_api.app import create_app
from spot_api.web import WebModule, records
from spot_api.web.chatquery import TagSearcher
from web_fake_mongo import FakeMongo

TOKENS = json.loads((Path(__file__).resolve().parent / "fixtures" / "nextauth" / "tokens.json").read_text())
ANN = {"cookie": "next-auth.session-token=" + TOKENS["long"]["ann"]["plain"]}
SENTENCE = "a cafe in Bonn"
IMR = {"area": {"type": "area", "value": "Bonn"}, "edges": [], "nodes": [{"id": 0, "name": "cafe"}]}
CHAT = {"reply": "Cafes.", "query": {"area": {"type": "area", "value": "Bonn"}, "entities": [{"id": 0, "name": "cafe"}]},
        "changed": True, "history": [], "refusal": None}


class Stand:
    """What the other modules answer, and what they were asked."""

    def __init__(self):
        self.calls, self.answers, self.query = [], {}, {}

    async def dispatch(self, method, path, headers, body):
        self.calls.append({"path": path, "headers": {k.lower(): v for k, v in headers.items()},
                           "body": json.loads(body) if body else None})
        status, payload = self.answers.get(path, (200, {"imr": IMR, "status": "success"}))
        if status == "timeout":
            import asyncio
            await asyncio.sleep(5)
        return status, json.dumps(payload).encode()

    def query_run(self, path, query):
        self.calls.append({"path": path, "body": query})
        status, payload = self.query.get(path, (200, {"status": "success", "results": []}))
        return SimpleNamespace(status=status, body=json.dumps(payload).encode())


@pytest.fixture
def web(secret):
    made = []

    def make(**env):
        settings = {"NEXTAUTH_SECRET": TOKENS["secret"], "NEXTAUTH_URL": "http://localhost:3000", "APP_SALT": "pepper",
                    "MONGODB_URI": "mongodb://fake", "MONGODB_DBNAME": "spot", "LOG_PRUNE_INTERVAL_SECONDS": "0"}
        settings.update(env)
        mongo, stand = FakeMongo(), Stand()
        searcher = TagSearcher({}, call=lambda w, n: [{"imr": [{"or": [{"key": "amenity", "operator": "=", "value": w}]}]}])
        module = WebModule(env=settings, client_factory=mongo.factory, dispatch=stand.dispatch, query_run=stand.query_run,
                           searcher=searcher)
        client = TestClient(create_app([module]))
        client.__enter__()
        made.append(client)
        client.mongo, client.stand = mongo, stand
        return client

    yield make
    for client in made:
        client.__exit__(None, None, None)


def consent(c, agreed):
    uid = records.anonymize_user({"user": {"name": "Ann", "email": "ann@example.org"}}, {"APP_SALT": "pepper"})
    c.mongo.collection("consents").update_one({"_id": uid}, {"$set": {"agreed": agreed, "version": records.CONSENT_VERSION,
                                                                       "date": time.time()}}, upsert=True)


def test_the_chat_path_turns_the_chat_query_into_the_search_and_writes_one_record(web):
    c = web()
    c.stand.answers["/chat"] = (200, CHAT)
    r = c.post("/api/transformSentence", json={"sentence": SENTENCE, "country": "de"},
               headers={**ANN, "X-Request-ID": "req-12345678"})
    assert r.status_code == 200
    body = r.json()
    assert body["inputSentence"] == SENTENCE and body["imr"]["nodes"][0]["display_name"] == "cafes"
    call = c.stand.calls[0]
    assert call["body"]["country"] == "DE" and call["headers"]["x-spot-log-consent"] == "no"
    assert call["headers"]["x-request-id"] == "req-12345678" and call["headers"]["x-spot-user"]
    record = c.mongo.docs("requests")[-1]
    assert record["path"] == "chat" and record["consent"] is False and "prompt" not in record or record["prompt"] is None


def test_the_text_is_stored_only_with_the_agreement(web):
    c = web()
    c.stand.answers["/chat"] = (200, CHAT)
    consent(c, True)
    c.post("/api/transformSentence", json={"sentence": SENTENCE}, headers=ANN)
    assert c.stand.calls[-1]["headers"]["x-spot-log-consent"] == "yes"
    assert c.mongo.docs("requests")[-1]["prompt"] == SENTENCE
    consent(c, False)
    c.post("/api/transformSentence", json={"sentence": SENTENCE}, headers=ANN)
    assert c.mongo.docs("requests")[-1].get("prompt") is None


def test_a_refusal_is_not_converted_and_leaves_no_text(web):
    c = web()
    consent(c, True)
    c.stand.answers["/chat"] = (200, {**CHAT, "refusal": {"category": "self_harm", "locked": True, "rule": "r1", "matched": ["x"]}})
    r = c.post("/api/transformSentence", json={"sentence": "in distress"}, headers=ANN)
    assert r.json()["imr"]["nodes"] == []
    record = c.mongo.docs("requests")[-1]
    assert record["refusal"] == "self_harm" and record.get("prompt") is None and record["selfHarmRecord"]["rule"] == "r1"


@pytest.mark.parametrize("status,payload,expected,error", [
    (502, {"detail": "model down"}, 502, "upstreamError"), (422, {"detail": [{"loc": []}]}, 422, "upstreamRejected"),
    (401, {"detail": "key"}, 500, "upstreamError"), (429, {"detail": "slow down"}, 429, "upstreamRejected")])
def test_chat_errors_are_answered_and_recorded_as_before(web, status, payload, expected, error):
    c = web()
    c.stand.answers["/chat"] = (status, payload)
    r = c.post("/api/transformSentence", json={"sentence": SENTENCE}, headers=ANN)
    assert r.status_code == expected
    assert c.mongo.docs("requests")[-1]["errorType"] == error
    assert len(c.mongo.docs("errors")) == (1 if error == "upstreamError" else 0)


def test_checks_before_any_service_is_asked(web):
    c = web()
    assert c.post("/api/transformSentence", json={"sentence": SENTENCE}).json() == {"status": "error", "message": "unauthenticated"}
    assert c.post("/api/transformSentence", json={"sentence": " "}, headers=ANN).json()["message"] == "emptySentence"
    assert c.post("/api/transformSentence", json={"sentence": "x" * 2001}, headers=ANN).json()["message"] == "promptTooLong"
    assert c.stand.calls == []


def test_a_tag_search_that_is_down_is_a_503(web):
    c = web()
    c.stand.answers["/chat"] = (200, CHAT)
    c.app_searcher = None
    module_c = web()
    module_c.stand.answers["/chat"] = (200, {**CHAT, "query": {"area": {"type": "bbox"}, "entities": [{"id": 0, "name": "a" * 300}]}})
    r = module_c.post("/api/transformSentence", json={"sentence": SENTENCE}, headers=ANN)
    assert r.status_code == 503 and r.json()["errorType"] == "tagSearchUnavailable"


def test_the_one_shot_path_sends_the_model_and_records_an_invalid_imr(web):
    c = web(SPOT_TRANSFORM_PATH="oneshot")
    c.post("/api/transformSentence", json={"sentence": SENTENCE, "country": "de"}, headers=ANN)
    sent = c.stand.calls[0]
    assert sent["path"] == "/transform-sentence-to-imr" and sent["body"]["model"] == "llmhub" and "country" not in sent["body"]
    assert c.mongo.docs("requests")[-1]["path"] == "oneshot"
    c.stand.answers["/transform-sentence-to-imr"] = (422, {"errorType": "imrInvalid", "message": "bad"})
    r = c.post("/api/transformSentence", json={"sentence": SENTENCE}, headers=ANN)
    assert r.status_code == 422 and r.json()["errorType"] == "imrInvalid"
    assert c.mongo.docs("errors")[-1]["errorType"] == "imrInvalid"
    assert c.post("/api/transformSentence", json={"sentence": "x" * 2001}).json()["message"] == "promptTooLong"


def test_query_routes_pass_the_query_on_and_the_answer_back(web):
    c = web()
    spot = {"area": {"type": "bbox", "bbox": [1, 2, 3, 4]}, "nodes": [], "edges": []}
    assert c.post("/api/queryOSM", json={"spotQuery": spot, "prompt": "p"}).status_code == 401
    r = c.post("/api/queryOSM", json={"spotQuery": spot, "prompt": "p"}, headers=ANN)
    assert r.status_code == 200 and r.json()["status"] == "success" and c.stand.calls[-1]["body"] == spot
    c.post("/api/validateQuery", json=spot, headers=ANN)
    assert c.stand.calls[-1]["path"] == "/validate-spot-query" and c.stand.calls[-1]["body"] == spot
    c.stand.query["/run-spot-query"] = (400, {"errorType": "areaNotResolved", "message": "no"})
    r = c.post("/api/queryOSM", json={"spotQuery": spot}, headers=ANN)
    assert r.status_code == 400 and r.json()["errorType"] == "areaNotResolved" and not c.mongo.docs("errors")
    c.stand.query["/run-spot-query"] = (500, {"message": "db"})
    assert c.post("/api/queryOSM", json={"spotQuery": spot}, headers=ANN).status_code == 500
    assert c.mongo.docs("errors")[-1]["errorType"] == "upstreamError"


def test_health_is_the_websites_own_and_answers_as_before(web):
    c = web(HEALTH_TOKEN="tok")
    r = c.get("/api/health")
    body = r.json()
    assert r.status_code == 200 and body["mode"] == "shallow" and body["checks"]["database"]["ok"] and r.headers["cache-control"] == "no-store"
    assert "stores" in body
    assert c.get("/api/health?deep=1").status_code == 401
    r = c.get("/api/health?deep=1&token=tok")
    assert set(r.json()["checks"]) == {"database", "nlpApi", "osmApi"} and r.json()["checks"]["osmApi"]["ok"]
    assert r.json()["checks"]["nlpApi"]["ok"] is False  # no NLP module in this application: only that check is red
    assert r.status_code == 503


def test_chat_model_says_the_name_and_whether_photos_are_on(web, monkeypatch):
    from spot_api.chat import main as chat_main

    c = web()
    monkeypatch.setattr(chat_main, "health", lambda: {"model": "gpt-x:1"})
    r = c.get("/api/chatModel")
    assert r.json() == {"model": "gpt-x:1", "imageUpload": False} and r.headers["cache-control"] == "public, max-age=300"
    monkeypatch.setattr(chat_main, "health", lambda: {"model": "gpt-x:1", "image_upload": "on"})
    assert c.get("/api/chatModel").json() == {"model": "gpt-x:1", "imageUpload": True}
    monkeypatch.setattr(chat_main, "health", lambda: {"model": "gpt-x:1", "image_upload": "off"})
    assert c.get("/api/chatModel").json() == {"model": "gpt-x:1", "imageUpload": False}
    monkeypatch.setattr(chat_main, "health", lambda: {"model": "bad name"})
    assert c.get("/api/chatModel").json() == {"model": None, "imageUpload": False}
    one = web(SPOT_TRANSFORM_PATH="oneshot").get("/api/chatModel")
    assert one.json() == {"model": None, "imageUpload": False} and one.headers["cache-control"] == "no-store"

    def down():
        raise RuntimeError("down")

    monkeypatch.setattr(chat_main, "health", down)
    r = c.get("/api/chatModel")
    assert r.json() == {"model": None, "imageUpload": False} and r.headers["cache-control"] == "no-store"


PHOTO = {"image": "aGVsbG8=", "imageObjects": [{"name": "church", "bundle": "church", "key": True, "in_search": False}],
         "mapView": [50.6, 7.0, 50.8, 7.2]}


def test_the_photo_fields_go_to_the_chat_as_image_image_objects_and_map_view(web):
    c = web()
    c.stand.answers["/chat"] = (200, {**CHAT, "image_objects": [{"name": "church", "bundle": "church", "key": True,
                                                                  "in_search": True}], "image_status": "ok"})
    r = c.post("/api/transformSentence", json={"sentence": "a photo from Cologne", **PHOTO}, headers=ANN)
    assert r.status_code == 200
    sent = c.stand.calls[0]["body"]
    assert sent["image"] == "aGVsbG8=" and sent["map_view"] == [50.6, 7.0, 50.8, 7.2]
    assert sent["image_objects"] == [{"name": "church", "bundle": "church", "key": True, "in_search": False}]
    assert "imageObjects" not in sent and "mapView" not in sent
    answer = r.json()
    assert answer["image_objects"][0]["in_search"] is True and answer["image_status"] == "ok"


def test_a_request_without_photo_fields_sends_none_and_odd_ones_are_cleaned(web):
    c = web()
    c.stand.answers["/chat"] = (200, CHAT)
    c.post("/api/transformSentence", json={"sentence": SENTENCE}, headers=ANN)
    c.post("/api/transformSentence", json={"sentence": SENTENCE, "image": 7, "mapView": [1, 2, 3], "imageObjects": "x"},
           headers=ANN)
    c.post("/api/transformSentence", json={"sentence": SENTENCE, "imageObjects": [{"name": "church"}, {"x": 1}, None,
                                                                                    {"name": "bar", "in_search": True}]}, headers=ANN)
    first, odd, cleaned = (call["body"] for call in c.stand.calls)
    assert not {"image", "image_objects", "map_view"} & first.keys() and not {"image", "image_objects", "map_view"} & odd.keys()
    assert cleaned["image_objects"] == [{"name": "church", "bundle": "", "key": False, "in_search": False},
                                        {"name": "bar", "bundle": "", "key": False, "in_search": True}]


def test_the_photo_never_reaches_the_nlp_or_the_log(web, caplog):
    import logging

    c = web(SPOT_TRANSFORM_PATH="oneshot")
    consent(c, True)
    with caplog.at_level(logging.INFO):
        r = c.post("/api/transformSentence", json={"sentence": "cafes in Bonn", "country": "de", **PHOTO}, headers=ANN)
    assert r.status_code == 200
    sent = c.stand.calls[0]["body"]
    assert not {"image", "imageObjects", "mapView", "country"} & sent.keys() and sent["sentence"] == "cafes in Bonn"
    assert "aGVsbG8=" not in caplog.text and "aGVsbG8=" not in json.dumps(c.mongo.docs("requests"), default=str)


def test_a_photo_turn_logs_the_object_names_only_with_the_agreement(web, caplog):
    c = web()
    c.stand.answers["/chat"] = (200, {**CHAT, "image_objects": [
        {"name": "church tower", "bundle": "church", "key": True, "in_search": True},
        {"name": "x" * 200, "in_search": False}, {"not": "an object"}], "image_status": "ok"})
    consent(c, True)
    import logging

    with caplog.at_level(logging.INFO):
        c.post("/api/transformSentence", json={"sentence": "a photo from Cologne", **PHOTO}, headers=ANN)
    record = c.mongo.docs("requests")[-1]
    assert record["imageObjects"] == [{"name": "church tower", "inSearch": True}, {"name": "x" * 120, "inSearch": False}]
    assert "aGVsbG8=" not in caplog.text and "aGVsbG8=" not in json.dumps(record, default=str)
    consent(c, False)
    c.post("/api/transformSentence", json={"sentence": "a photo from Cologne", **PHOTO}, headers=ANN)
    assert "imageObjects" not in c.mongo.docs("requests")[-1]
    c.stand.answers["/chat"] = (200, CHAT)
    consent(c, True)
    c.post("/api/transformSentence", json={"sentence": SENTENCE}, headers=ANN)
    assert "imageObjects" not in c.mongo.docs("requests")[-1]


def test_the_chat_path_takes_a_body_of_a_photo_and_refuses_a_flood(web):
    c = web()
    c.stand.answers["/chat"] = (200, CHAT)
    photo = "A" * 8_000_000
    assert c.post("/api/transformSentence", json={"sentence": SENTENCE, "image": photo}, headers=ANN).status_code == 200
    r = c.post("/api/transformSentence", json={"sentence": SENTENCE, "image": "A" * 9_000_000}, headers=ANN)
    assert r.status_code == 413 and r.json() == {
        "status": "error", "errorType": "payloadTooLarge",
        "message": "payloadTooLarge: the request body is larger than 9000000 bytes"}


def test_areas_and_geocode_answer_as_before_without_a_session_or_an_address(web):
    c = web(NOMINATIM_API="http://nominatim.test/search")
    assert c.get("/api/areas?q=Bonn").status_code == 401
    assert c.get("/api/geocode").json() == {"status": "error", "message": "address parameter is required"}
    r = c.get("/api/areas?q=", headers=ANN)
    assert r.status_code == 400 and r.json()["errorType"] == "badQuery"
    assert web().get("/api/areas?q=Bonn", headers=ANN).json()["errorType"] == "geocoderNotConfigured"
