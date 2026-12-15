"""The search endpoint checks its input, answers errors as JSON and logs its hits.

A negative limit cut the last results off, a limit above 10 was cut to 10 without a word, any
length of text was embedded, an Elasticsearch failure was a bare 500, and the only log was a
print. No Elasticsearch and no model here: invented ones answer like the index does.
"""

import pytest
from elasticsearch import ConnectionError as SearchConnectionError
from fastapi.testclient import TestClient
from loguru import logger

import main

HITS = [{"_score": 39.5 - n, "_source": {"imr": [{"key": "amenity", "operator": "=", "value": f"v{n}"}],
                                       "name": f"thing {n}", "cluster_id": f"c{n}", "descriptors": [f"thing {n}"]}}
        for n in range(30)]


class InventedIndex:
    """Answers the fused search's msearch: the BM25 hits, then their cosines and the nearest ones (+ 1)."""

    def __init__(self, error=None):
        self.calls, self.error = [], error

    def msearch(self, searches, request_timeout):
        self.calls.append(searches)
        if self.error:
            raise self.error
        cosines = [{**hit, "_score": 1.9 - n / 100} for n, hit in enumerate(HITS)]
        return {"responses": [{"hits": {"hits": HITS}}, {"hits": {"hits": cosines}}, {"hits": {"hits": cosines}}]}


class InventedModel:
    def encode(self, word):
        return [0.0] * 768


@pytest.fixture
def service(monkeypatch):
    index = InventedIndex()
    monkeypatch.setattr(main, "MODEL", InventedModel())
    monkeypatch.setattr(main, "SEARCH_ENGINE", index)
    # These checks are of the endpoint (the fused search itself: test_fusion_ts1_ts4_ts15.py)
    # Not `with TestClient(...)`: the start would load the real model.
    return TestClient(main.app, raise_server_exceptions=False), index


def search(client, **params):
    return client.get("/search_osm_tag_v2", params=params)


@pytest.mark.parametrize("params,field", [
    ({"word": "cafe", "limit": 0}, "limit"),
    ({"word": "cafe", "limit": -1}, "limit"),
    ({"word": "cafe", "limit": 51}, "limit"),
    ({"word": "cafe", "limit": "five"}, "limit"),
    ({"word": "x" * 201, "limit": 1}, "word"),
    ({"limit": 1}, "word"),
])
def test_input_that_does_not_fit_is_a_422_that_names_the_field(service, params, field):
    client, index = service
    response = search(client, **params)
    assert response.status_code == 422
    body = response.json()
    assert body["status"] == "error" and body["errorType"] == "invalidInput"
    assert body["message"].startswith("invalidInput: ") and field in body["message"]
    assert index.calls == []


def test_a_blank_word_is_no_match(service):
    client, index = service
    response = search(client, word="   ", limit=1)
    assert response.status_code == 200 and response.json() == []
    assert index.calls == []


def test_the_limit_defaults_to_one(service):
    client, _ = service
    assert len(search(client, word="cafe").json()) == 1


def test_more_than_ten_results_are_answered(service):
    client, _ = service
    assert len(search(client, word="cafe", limit=20).json()) == 20


def test_elasticsearch_failing_is_a_503(service, monkeypatch):
    client, _ = service
    monkeypatch.setattr(main, "SEARCH_ENGINE", InventedIndex(error=SearchConnectionError("refused")))
    response = search(client, word="cafe", limit=1)
    assert response.status_code == 503
    assert response.json()["errorType"] == "searchUnavailable"


def test_an_unexpected_error_is_a_json_500(service, monkeypatch):
    client, _ = service
    monkeypatch.setattr(main, "SEARCH_ENGINE", InventedIndex(error=KeyError("hits")))
    response = search(client, word="cafe", limit=1)
    assert response.status_code == 500
    assert response.json()["errorType"] == "internalError"


def test_the_log_has_names_and_scores_and_the_word_only_at_debug(service):
    client, _ = service
    lines = []
    sink = logger.add(lambda message: lines.append(message.record), level="DEBUG")
    try:
        search(client, word="secret cafe", limit=2)
    finally:
        logger.remove(sink)
    info = [r["message"] for r in lines if r["level"].name == "INFO" and "search_osm_tag_v2" in r["message"]]
    assert info and "thing 0" in info[0] and "0.92" in info[0] and "hits=2" in info[0]
    assert all("secret" not in r["message"] for r in lines if r["level"].no >= 20)
    assert any("secret cafe" in r["message"] for r in lines if r["level"].name == "DEBUG")
