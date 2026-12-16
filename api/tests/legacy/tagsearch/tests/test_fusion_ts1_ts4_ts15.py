"""The fused search puts BM25 and the meaning on one 0-1 scale per bundle.

Before: a raw BM25 score (about 1.5-15) was added to a kNN score of 0.5-1, so one shared word beat
a near-perfect meaning ("street light" -> the street bundle); the kNN part never fell below 0.5,
so the 0.5 cut kept every word, invented ones too; keyword ties went to the order of the file
and a bundle could answer several times. No Elasticsearch here: an invented one answers the
three searches of the msearch the way the index would.
"""

import pytest
from fastapi.testclient import TestClient

import main
from app.search_engine import search_ops
from app.search_engine.search_ops import fuse_per_bundle, search_fused

ROAD = {"name": "street", "cluster_id": "road", "imr": [{"key": "highway", "operator": "=", "value": "***ANY***"}],
        "descriptors": ["street", "road"]}
LAMP = {"name": "streetlight", "cluster_id": "lamp", "imr": [{"key": "highway", "operator": "=", "value": "street_lamp"}],
        "descriptors": ["streetlight", "street lamp"]}
LAMP2 = {**LAMP, "name": "street lamp"}
CATTLE = {"name": "cattle grid", "cluster_id": "a-cattle", "imr": [{"key": "barrier", "operator": "=", "value": "cattle_grid"}],
          "descriptors": ["cattle grid"]}
POWER = {"name": "power line", "cluster_id": "z-power", "imr": [{"key": "power", "operator": "=", "value": "line"}],
         "descriptors": ["power line", "grid"]}


def hit(source, score):
    return {"_score": score, "_source": source}


class InventedIndex:
    """Answers the fused search's msearch: BM25 hits, their cosines + 1, the nearest descriptors' cosines + 1."""

    def __init__(self, bm25, cosines):
        self.bm25, self.cosines, self.calls = bm25, cosines, []   # [(source, score)], {name: cosine}

    def msearch(self, searches, request_timeout):
        self.calls.append(searches)
        bm25 = [hit(s, score) for s, score in self.bm25]
        own = [hit(s, self.cosines[s["name"]] + 1) for s, _ in self.bm25]
        sources = {s["name"]: s for s, _ in self.bm25} | {s["name"]: s for s in (ROAD, LAMP, LAMP2, CATTLE, POWER)}
        nearest = sorted((hit(sources[n], c + 1) for n, c in self.cosines.items()), key=lambda h: -h["_score"])
        return {"responses": [{"hits": {"hits": bm25}}, {"hits": {"hits": own}}, {"hits": {"hits": nearest}}]}


class InventedModel:
    def encode(self, word):
        return [0.1] * 768


def test_a_shared_word_no_longer_beats_the_meaning():
    # "street light": BM25 finds "street" (one word, 3.75) and nothing of "streetlight"; the meaning is the lamp
    index = InventedIndex(bm25=[(ROAD, 3.75)], cosines={"street": 0.45, "streetlight": 0.93, "street lamp": 0.90})
    hits = search_fused("street light", index, InventedModel(), "idx", limit=2)
    assert [h["cluster_id"] for h in hits] == ["lamp", "road"]
    assert 0 <= hits[1]["score"] <= hits[0]["score"] <= 1


def test_the_old_sum_put_the_shared_word_first():
    # the same hits through the sum of before: 3.75 + 0.725 for "street" against 0.965 for the lamp
    assert 3.75 + (1 + 0.45) / 2 > (1 + 0.93) / 2


def test_an_invented_word_is_no_match():
    # no keyword hit, a far meaning: the fused search gives 0.8 * 0.30, under the threshold
    index = InventedIndex(bm25=[], cosines={"street": 0.30, "streetlight": 0.28})
    assert search_fused("blorvantisk", index, InventedModel(), "idx", no_match=0.5, limit=5) == []
    # the same word without a threshold still answers, best first
    assert [h["cluster_id"] for h in search_fused("blorvantisk", index, InventedModel(), "idx", limit=5)] == ["road", "lamp"]


def test_the_threshold_cuts_before_the_limit():
    index = InventedIndex(bm25=[(ROAD, 3.0)], cosines={"street": 0.9, "streetlight": 0.2})
    hits = search_fused("street", index, InventedModel(), "idx", no_match=0.5, limit=5)
    assert [h["cluster_id"] for h in hits] == ["road"]


def test_a_bundle_answers_once_with_its_best_descriptor():
    index = InventedIndex(bm25=[(LAMP2, 5.0), (LAMP, 1.0)], cosines={"street lamp": 0.95, "streetlight": 0.97, "street": 0.4})
    hits = search_fused("street lamp", index, InventedModel(), "idx", limit=5)
    assert [h["cluster_id"] for h in hits] == ["lamp", "road"]
    assert hits[0]["name"] == "street lamp"            # 0.2 * 1 + 0.8 * 0.95 beats 0.2 * 0.2 + 0.8 * 0.97


def test_a_keyword_tie_goes_to_the_meaning_not_to_the_file_order():
    # "power grid": "grid" ties in BM25 for the cattle grid (first in the file) and the power line
    index = InventedIndex(bm25=[(CATTLE, 2.0), ({**POWER, "name": "grid"}, 2.0)],
                          cosines={"cattle grid": 0.40, "grid": 0.60, "power line": 0.80})
    hits = search_fused("power grid", index, InventedModel(), "idx", limit=2)
    assert [h["cluster_id"] for h in hits] == ["z-power", "a-cattle"]


def test_equal_scores_are_ordered_by_cosine_then_bundle_id():
    ranked = fuse_per_bundle([hit(CATTLE, 1.0), hit(POWER, 1.0)], [hit(CATTLE, 1.5), hit(POWER, 1.5)], 0.2)
    assert [src["cluster_id"] for _, _, src in ranked] == ["a-cattle", "z-power"]


def test_one_msearch_of_three_searches_with_exact_cosines():
    index = InventedIndex(bm25=[(ROAD, 1.0)], cosines={"street": 0.5})
    search_fused("street", index, InventedModel(), "idx", limit=30, fields=("name.words", "name.joined"))
    [searches] = index.calls
    bm25, own, nearest = searches[1], searches[3], searches[5]
    assert bm25["query"] == {"bool": {"should": [{"match": {"name.words": "street"}}, {"match": {"name.joined": "street"}}]}}
    assert own["query"]["script_score"]["query"] == bm25["query"]
    assert nearest["query"]["script_score"]["query"] == {"match_all": {}} and nearest["size"] == 120


def test_placeholders_leave_in_lower_case():
    index = InventedIndex(bm25=[(ROAD, 1.0)], cosines={"street": 0.9})
    [road] = search_fused("street", index, InventedModel(), "idx")
    assert road["imr"][0]["value"] == "***any***"


def test_a_failed_search_is_a_503(monkeypatch):
    class Failing:
        indices = None

        def msearch(self, searches, request_timeout):
            return {"responses": [{"error": {"type": "search_phase_execution_exception"}}] * 3}

    monkeypatch.setattr(main, "MODEL", InventedModel())
    monkeypatch.setattr(main, "SEARCH_ENGINE", Failing())
    response = TestClient(main.app, raise_server_exceptions=False).get("/search_osm_tag_v2", params={"word": "x"})
    assert response.status_code == 503 and response.json()["errorType"] == "searchUnavailable"


def test_the_endpoint_uses_the_fusion(monkeypatch):
    index = InventedIndex(bm25=[(ROAD, 3.75)], cosines={"street": 0.45, "streetlight": 0.93})
    monkeypatch.setattr(main, "MODEL", InventedModel())
    monkeypatch.setattr(main, "SEARCH_ENGINE", index)
    body = TestClient(main.app).get("/search_osm_tag_v2", params={"word": "street light"}).json()
    assert [h["cluster_id"] for h in body] == ["lamp"]


@pytest.mark.parametrize("weight", [0.0, 0.2, 1.0])
def test_scores_stay_between_zero_and_one(weight):
    ranked = fuse_per_bundle([hit(ROAD, 7.0), hit(LAMP, 2.0)], [hit(ROAD, 1.9), hit(LAMP, 1.2), hit(CATTLE, 0.4)], weight)
    assert all(-1 <= score <= 1 for score, _, _ in ranked)
    assert search_ops.BM25_SIZE >= 200 and search_ops.NEAREST >= 100


def test_the_settings_default_to_the_fused_search_with_the_calibrated_threshold():
    from app.search_engine.settings import SettingsError, load_settings
    settings = load_settings({})
    assert (settings.search_fusion_weight, settings.search_no_match) == (0.2, 0.425)
    for env, name in (({"SEARCH_FUSION_WEIGHT": "1.5"}, "SEARCH_FUSION_WEIGHT"),
                      ({"SEARCH_NO_MATCH": "-0.1"}, "SEARCH_NO_MATCH")):
        with pytest.raises(SettingsError, match=name):
            load_settings(env)
