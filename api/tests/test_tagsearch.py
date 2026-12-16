"""The tag search as a module of the API (the old service's own suite runs against it: tests/legacy/run.py tagsearch)."""
import threading

import pytest
from fastapi.testclient import TestClient

from spot_api.app import create_app
from spot_api.tagsearch import main as tagsearch
from spot_api.tagsearch.utils import reset_settings


class Index:
    def __init__(self):
        self.calls = 0
        self.indices = self

    def options(self, **_):
        return self

    def ping(self):
        return True

    def exists(self, index):
        return True

    def msearch(self, searches, request_timeout):
        self.calls += 1
        hit = {"_score": 5.0, "_source": {"imr": [{"key": "amenity", "operator": "=", "value": "cafe"}],
                                         "name": "cafe", "cluster_id": "c1", "descriptors": ["cafe"]}}
        return {"responses": [{"hits": {"hits": [hit]}}, {"hits": {"hits": [{**hit, "_score": 1.9}]}},
                              {"hits": {"hits": [{**hit, "_score": 1.9}]}}]}


class Model:
    def encode(self, word):
        return [0.0] * 768


@pytest.fixture(autouse=True)
def fresh(monkeypatch, secret):
    monkeypatch.setenv("SERVICE_AUTH", "off")
    reset_settings()
    monkeypatch.setattr(tagsearch, "MODEL", None)
    monkeypatch.setattr(tagsearch, "SEARCH_ENGINE", Index())
    yield
    reset_settings()


def test_the_old_paths_are_kept():
    from spot_api.main import app
    paths = {route.path for route in app.routes}
    assert {"/search_osm_tag_v2", "/bundles", "/bundles/{bundle_id}", "/color_mapping", "/health", "/live"} <= paths


def test_the_model_is_loaded_once_and_only_when_a_search_needs_it(monkeypatch):
    loads = []

    def load():
        loads.append(1)
        return Model()

    monkeypatch.setattr(tagsearch, "load_model", load)
    client = TestClient(create_app([tagsearch.TagSearchModule()]))
    assert client.get("/health").status_code == 200 and loads == []   # a health check does not load it
    assert client.get("/search_osm_tag_v2", params={"word": "  "}).json() == [] and loads == []
    threads = [threading.Thread(target=lambda: client.get("/search_osm_tag_v2", params={"word": "cafe"}))
               for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert loads == [1]


def test_health_keeps_the_old_flat_checks_and_adds_the_module(monkeypatch):
    monkeypatch.setattr(tagsearch, "MODEL", Model())
    body = TestClient(create_app([tagsearch.TagSearchModule()])).get("/health").json()
    assert set(body["checks"]) == {"elasticsearch", "model"} and set(body["modules"]["tagsearch"]["checks"]) == set(body["checks"])


def test_a_bad_setting_stops_the_start_and_is_named(monkeypatch):
    monkeypatch.setenv("SEARCH_FUSION_WEIGHT", "7")
    reset_settings()
    with pytest.raises(RuntimeError, match="SEARCH_FUSION_WEIGHT"):
        with TestClient(create_app([tagsearch.TagSearchModule()])):
            pass


def test_other_modules_call_it_as_a_function(monkeypatch):
    import spot_api.tagsearch as package
    monkeypatch.setattr(tagsearch, "MODEL", Model())
    hits = package.search("cafe", limit=1)
    assert hits and hits[0]["name"] == "cafe"
    assert package.search("   ") == []
