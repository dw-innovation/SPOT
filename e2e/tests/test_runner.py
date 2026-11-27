"""The runner with stubbed hops: hop order, recording, stop rules, harness errors."""

import json

import pytest

from e2e.geocode import Area, GeocodeCacheMiss
from e2e.hops import HopResult
from e2e.runner import Case, run_case, run_cases

POLYGON = {"type": "Polygon", "coordinates": [[[7.0, 50.7], [7.2, 50.7], [7.2, 50.8], [7.0, 50.7]]]}
CAFE = [{"and": [{"key": "amenity", "operator": "=", "value": "cafe"}]}]


def run_output(count=3, set_name="cafe"):
    features = [{"osm_ids": [f"node/{i}"], "set_name": set_name, "geometry_type": "Point"} for i in range(count)]
    return {"features": features, "count": count, "sets": {"stats": {set_name: count}}, "warnings": []}


class StubHops:
    """Answers like the stack; `fail` names a hop that answers with an error."""

    def __init__(self, fail=None, area="known", chat_answers=None):
        self.fail, self.area, self.calls = fail, area, []
        self.chat_answers = list(chat_answers or [])

    def _result(self, hop, output, status=200):
        self.calls.append(hop)
        if self.fail == hop:
            return HopResult(False, 500, {"detail": "invented failure"}, 0.1, f"500: {hop} failed")
        return HopResult(True, status, output, 0.1)

    def nlp(self, sentence, request_id):
        return self._result("nlp", {"imr": {"area": {"type": "area", "value": "bonn"},
                                            "nodes": [{"id": 0, "type": "nwr", "name": "cafe", "filters": CAFE}],
                                            "edges": []}, "rawOutput": "area: bonn"})

    def chat(self, message, query, history, request_id):
        answer = self.chat_answers.pop(0)
        return self._result("chat", {"reply": "ok", "query": answer["query"], "changed": answer["changed"],
                                     "history": history + [{"role": "user", "content": message},
                                                           {"role": "assistant", "content": "ok"}]})

    def convert(self, chat_query, request_id):
        nodes = [{"id": e["id"], "name": e["name"], "type": "nwr", "filters": CAFE} for e in chat_query["entities"]]
        result = self._result("convert", {"area": dict(chat_query["area"]), "nodes": nodes,
                                          "edges": chat_query.get("relations", [])})
        result.fetches = [{"url": "http://127.0.0.1:5810/search_osm_tag_v2?word=cafe", "status": 200}]
        return result

    def sync(self, chat_query, spot_query, request_id):
        return self._result("sync", dict(chat_query))

    def merge(self, current, sent, received, imr, request_id):
        area = current.get("area") or {}
        picked = area.get("geometry") if area.get("type") == "area" else len(area.get("bbox") or []) == 4
        area_changed = sent["area"] != received["area"] or not picked
        return self._result("merge", {"spotQuery": {**imr, "area": imr["area"] if area_changed else current["area"]},
                                      "areaChanged": area_changed})

    def geocode(self, name):
        self.calls.append("geocode")
        if self.area == "missing":
            raise GeocodeCacheMiss(f"area '{name}' is not in the geocode cache")
        if self.area == "none":
            return None
        return Area(key="k" + name, display_name=f"{name.title()}, Germany", geometry=POLYGON,
                    osm="relation/1", candidates=2)

    def validate(self, spot_query, request_id):
        return self._result("validate", {"status": "success"})

    def run(self, spot_query, request_id):
        assert spot_query["area"].get("geometry") == POLYGON or spot_query["area"]["type"] == "bbox"
        return self._result("run", run_output(len(spot_query["nodes"]) + 2))


ONE = Case.from_dict({"id": "c1", "sentence": "cafes in Bonn"})
BONN = {"type": "area", "value": "Bonn"}


def test_oneshot_hops_in_frontend_order_with_one_request_id():
    hops = StubHops()
    row = run_case(ONE, "oneshot", hops, request_id="rid1")
    assert row["status"] == "ok" and row["failed_hop"] is None
    assert [h["hop"] for h in row["hops"]] == ["nlp", "validate", "geocode", "run"]
    assert {h["request_id"] for h in row["hops"]} == {"rid1"}
    run_hop = row["hops"][-1]
    # the area outline is referenced, not copied; the value is Nominatim's display name
    assert run_hop["input"]["area"] == {"type": "area", "value": "Bonn, Germany", "geometry": {"$geocode": "kbonn"}}
    assert row["final"]["result"]["count"] == 3
    assert row["hops"][0]["input"] == {"sentence": "cafes in Bonn"}
    json.dumps(row)  # a JSONL row


@pytest.mark.parametrize("hop", ["nlp", "validate", "run"])
def test_oneshot_stops_at_the_first_failing_hop(hop):
    row = run_case(ONE, "oneshot", StubHops(fail=hop))
    assert row["status"] == "failed" and row["failed_hop"] == hop
    assert row["hops"][-1]["hop"] == hop and row["hops"][-1]["error"] == f"500: {hop} failed"
    assert row["final"] is None


def test_oneshot_stops_after_an_answer_with_nothing_to_search():
    # the frontend (NaturalLanguageTransformationStep) shows the NLP's message and stops
    class EmptyHops(StubHops):
        def nlp(self, sentence, request_id):
            result = super().nlp(sentence, request_id)
            result.output["imr"]["nodes"] = []
            return result

    row = run_case(ONE, "oneshot", EmptyHops())
    assert [h["hop"] for h in row["hops"]] == ["nlp"]
    assert row["status"] == "ok" and row["final"] is None


def test_area_missing_from_the_cache_is_a_harness_error():
    row = run_case(ONE, "oneshot", StubHops(area="missing"))
    assert row["status"] == "harness_error"
    assert row["hops"][-1]["hop"] == "geocode" and row["hops"][-1]["harness_error"]
    assert "not in the geocode cache" in row["error"]


def test_no_area_found_is_a_pipeline_failure():
    row = run_case(ONE, "oneshot", StubHops(area="none"))
    assert row["status"] == "failed" and row["failed_hop"] == "geocode"
    assert row["error"].startswith("noLocations")


def test_bbox_uses_the_case_bbox_or_fails():
    class BboxHops(StubHops):
        def nlp(self, sentence, request_id):
            result = super().nlp(sentence, request_id)
            result.output["imr"]["area"] = {"type": "bbox"}
            return result

    with_box = Case.from_dict({"id": "b", "sentence": "cafes here", "bbox": [7.0, 50.7, 7.2, 50.8]})
    row = run_case(with_box, "oneshot", BboxHops())
    assert row["status"] == "ok" and row["hops"][-1]["input"]["area"] == {"type": "bbox", "bbox": [7.0, 50.7, 7.2, 50.8]}
    row = run_case(Case.from_dict({"id": "b2", "sentence": "cafes here"}), "oneshot", BboxHops())
    assert row["status"] == "failed" and row["failed_hop"] == "geocode"


def test_chat_dialogue_follows_the_chat_panel():
    first = {"area": BONN, "entities": [{"id": 0, "name": "bar"}]}
    second = {"area": BONN, "entities": [{"id": 0, "name": "bar"}, {"id": 1, "name": "river"}],
              "relations": [{"source": 0, "target": 1, "type": "distance", "value": "100 m"}]}
    hops = StubHops(chat_answers=[{"query": first, "changed": True}, {"query": second, "changed": True},
                                  {"query": second, "changed": False}])
    case = Case.from_dict({"id": "d", "turns": ["bars in Bonn", "near a river", "what is a bar?"]})
    assert case.paths == ("chat",)
    row = run_case(case, "chat", hops)
    assert row["status"] == "ok"
    assert [(h["hop"], h["turn"]) for h in row["hops"]] == [
        ("chat", 0), ("convert", 0), ("validate", 0), ("geocode", 0), ("run", 0),
        # area unchanged: no new geocoding, the selected outline stays
        ("sync", 1), ("chat", 1), ("convert", 1), ("merge", 1), ("validate", 1), ("run", 1),
        # changed: false keeps the search and the map
        ("sync", 2), ("chat", 2), ("convert", 2)]
    assert row["final"]["turn"] == 1 and row["final"]["result"]["count"] == 4
    assert row["hops"][1]["fetches"][0]["status"] == 200
    assert row["hops"][6]["input"]["history_messages"] == 2


def test_chat_new_area_is_geocoded_again():
    first = {"area": BONN, "entities": [{"id": 0, "name": "bar"}]}
    moved = {"area": {"type": "area", "value": "Aachen"}, "entities": [{"id": 0, "name": "bar"}]}
    hops = StubHops(chat_answers=[{"query": first, "changed": True}, {"query": moved, "changed": True}])
    row = run_case(Case.from_dict({"id": "d", "turns": ["bars in Bonn", "and in Aachen?"]}), "chat", hops)
    assert [h["hop"] for h in row["hops"]][-3:] == ["validate", "geocode", "run"]
    assert row["final"]["query"]["area"]["value"] == "Aachen, Germany"


def test_chat_empty_first_answer_waits_for_the_next_message():
    question = {"area": BONN, "entities": []}
    then = {"area": BONN, "entities": [{"id": 0, "name": "bar"}]}
    hops = StubHops(chat_answers=[{"query": question, "changed": False}, {"query": then, "changed": True}])
    row = run_case(Case.from_dict({"id": "d", "turns": ["something nice in Bonn", "bars"]}), "chat", hops)
    # no validate and no search of the empty query; the second message picks the area
    assert [(h["hop"], h["turn"]) for h in row["hops"]] == [
        ("chat", 0), ("convert", 0),
        ("sync", 1), ("chat", 1), ("convert", 1), ("merge", 1), ("validate", 1), ("geocode", 1), ("run", 1)]
    assert row["status"] == "ok" and row["final"]["query"]["area"]["value"] == "Bonn, Germany"


def test_chat_empty_answer_alone_has_no_result():
    hops = StubHops(chat_answers=[{"query": {"area": BONN, "entities": []}, "changed": False}])
    row = run_case(Case.from_dict({"id": "c", "sentence": "something nice in Bonn"}), "chat", hops)
    assert hops.calls == ["chat", "convert"] and row["final"] is None


def test_chat_conversion_failure_stops_the_case():
    hops = StubHops(fail="convert", chat_answers=[{"query": {"area": BONN, "entities": [{"id": 0, "name": "x"}]},
                                                   "changed": True}])
    row = run_case(Case.from_dict({"id": "c", "sentence": "x in Bonn"}), "chat", hops)
    assert row["status"] == "failed" and row["failed_hop"] == "convert" and hops.calls == ["chat", "convert"]


def test_cases_and_paths():
    assert ONE.paths == ("oneshot", "chat")
    with pytest.raises(ValueError):
        Case.from_dict({"id": "x", "turns": ["a", "b"], "paths": ["oneshot"]})
    with pytest.raises(ValueError):
        Case.from_dict({"id": "x", "turns": []})
    case = Case.from_dict({"id": 7, "sentence": "a", "category": "cluster", "gold": {"ids": [1]}})
    assert case.id == "7" and case.info == {"category": "cluster", "gold": {"ids": [1]}}


def test_run_cases_writes_one_row_per_case_and_run(tmp_path):
    out = tmp_path / "rows.jsonl"
    dialogue = Case.from_dict({"id": "d", "turns": ["a", "b"]})
    totals = run_cases([ONE, dialogue], "oneshot", StubHops(), out, runs=2, extra={"run_id": "r"}, log=lambda _: None)
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert totals == {"cases": 1, "rows": 2, "ok": 2, "failed": 0, "harness_error": 0}
    assert [(r["case_id"], r["run_index"], r["run_id"]) for r in rows] == [("c1", 0, "r"), ("c1", 1, "r")]
    assert rows[0]["request_id"] != rows[1]["request_id"]
