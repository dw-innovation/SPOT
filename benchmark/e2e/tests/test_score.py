"""The scorer and the report on invented runs; the private real-prompt run's sampling and counts."""

import json

import pytest

from e2e import real, score
from e2e.geocode import Area, GeocodeCacheMiss

CAFE = [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"}, {"key": "shop", "operator": "=", "value": "coffee"}]}]
BAKERY = [{"or": [{"key": "shop", "operator": "=", "value": "bakery"}]}]
PARK = [{"or": [{"key": "leisure", "operator": "=", "value": "park"}]}]
TALL = [{"and": [{"or": [{"key": "building", "operator": "=", "value": "***any***"}]},
                 {"key": "height", "operator": ">", "value": "20 m"}]}]


def node(i, name, filters, **extra):
    return {"id": i, "type": "nwr", "name": name, "filters": filters, **extra}


class StubGeocoder:
    """"Köln" and "Cologne" are the same OSM area; anything else is not recorded."""

    def lookup(self, name):
        osm = {"köln": "relation/62578", "cologne": "relation/62578", "bonn": "relation/62508"}.get(name.casefold())
        if osm is None:
            raise GeocodeCacheMiss(name)
        return Area("k", name, {}, osm, 1)


def gold_case(case_id, imr, query, expect="query", split="dev", category="basic", over_cut_on=()):
    return {"id": case_id, "split": split, "category": category,
            "gold": {"expect": expect, "imr": imr, "query": query, "over_cut_on": list(over_cut_on)}}


CASES = {
    "c1": gold_case("c1", {"area": {"type": "area", "value": "Köln"},
                           "nodes": [node(0, "cafe", CAFE), node(1, "bakery", BAKERY)],
                           "edges": [{"source": 0, "target": 1, "type": "distance", "value": "100 m"}]},
                    {"entities": [{"id": 0, "name": "cafe"}, {"id": 1, "name": "bakery"}]}),
    "c2": gold_case("c2", {"area": {"type": "area", "value": "Bonn"},
                           "nodes": [node(0, "park", PARK), node(1, "cafe", CAFE)],
                           "edges": [{"source": 0, "target": 1, "type": "contains"}]},
                    {"entities": [{"id": 0, "name": "park"}, {"id": 1, "name": "cafe"}]}, split="heldout"),
    "big": gold_case("big", {"area": {"type": "area", "value": "Köln"}, "nodes": [node(0, "cafe", CAFE)], "edges": []},
                     {"entities": [{"id": 0, "name": "cafe"}]}, over_cut_on=["osm_prod"]),
    "lim": {"id": "lim", "split": "dev", "category": "limit", "gold": {"expect": "limit", "limit": "routing"}},
}
IDS = {"osm_prod": {
    "c1": {"id": "c1", "ids": {"0": ["node/1", "node/2"], "1": ["node/3"]}},
    "c2": {"id": "c2", "ids": {"0": ["way/9"], "1": ["node/4"]}},
    "big": {"id": "big", "ids": {"0": [f"node/{i}" for i in range(600)]}},
}}


def ctx(index=None):
    return score.Context(CASES, ids={db: dict(rows) for db, rows in IDS.items()}, index=index,
                         geocoder=StubGeocoder())


def hop(name, output, ok=True, turn=0, status=200, error=None, seconds=0.5):
    return {"hop": name, "turn": turn, "ok": ok, "status": status, "error": error, "output": output,
            "seconds": seconds, "input": {}}


def features(ids, set_name="cafe", warnings=()):
    return {"features": [{"osm_ids": [i], "set_name": set_name} for i in ids], "warnings": list(warnings)}


def oneshot_row(case_id, imr, ids, osm="relation/62578", status="ok", run_index=0, seconds=2.0, warnings=()):
    hops = [hop("nlp", {"imr": imr}), hop("validate", {}), hop("geocode", {"osm": osm}),
            hop("run", features(ids, warnings=warnings))]
    final = {"turn": 0, "query": imr, "result": features(ids, warnings=warnings)} if status == "ok" else None
    return {"case_id": case_id, "path": "oneshot", "db": "osm_prod", "run_index": run_index, "status": status,
            "failed_hop": None, "error": None, "seconds": seconds, "hops": hops, "final": final}


def chat_row(case_id, chat_output, later_hops=(), status="failed", failed_hop="geocode", error=None, final=None):
    return {"case_id": case_id, "path": "chat", "db": "osm_prod", "run_index": 0, "status": status,
            "failed_hop": failed_hop, "error": error, "seconds": 3.0,
            "hops": [hop("chat", chat_output), *later_hops], "final": final}


# ---------------------------------------------------------------------------------------------
# readers


@pytest.mark.parametrize("text, expected", [("100 m", 100), ("1.5 km", 1500), ("1,5 km", 1500),
                                            ("250 yards", 228.6), ("30", 30), (30, 30), ("2 miles", 3218.688)])
def test_metres(text, expected):
    assert score.metres(text) == pytest.approx(expected)


def test_metres_unreadable():
    assert score.metres("near") is None and score.metres("5 parsecs") is None


def test_canon_ignores_order_case_and_units():
    a = [{"or": [{"key": "shop", "operator": "=", "value": "Coffee"}, {"key": "amenity", "operator": "=", "value": "cafe"}]}]
    assert score.canon(a) == score.canon(CAFE)
    assert score.canon([{"key": "height", "operator": ">", "value": "0.02 km"}]) == \
        score.canon([{"key": "height", "operator": ">", "value": "20 m"}])


def test_split_filters_bundle_and_properties():
    tag, props = score.split_filters(TALL)
    assert tag == score.canon([{"key": "building", "operator": "=", "value": "***any***"}])
    assert props == (score.canon({"key": "height", "operator": ">", "value": "20 m"}),)
    assert score.split_filters(CAFE) == (score.canon(CAFE), ())
    plain = [{"and": [{"key": "building", "operator": "=", "value": "***any***"},
                      {"key": "building:levels", "operator": ">", "value": "10"}]}]
    assert score.split_filters(plain)[1] == ()


# ---------------------------------------------------------------------------------------------
# IMR match


def test_nodes_paired_by_filters_not_by_id_or_name():
    gold = [node(0, "park", PARK), node(1, "cafe", CAFE)]
    pred = [node(0, "coffee house", CAFE), node(1, "green space", PARK)]
    assert score.pair_nodes(pred, gold) == {0: 1, 1: 0}


def test_ids_break_ties_when_filters_say_nothing():
    gold = [node(0, "a", CAFE), node(1, "b", CAFE)]
    pred = [node(0, "a", CAFE), node(1, "b", CAFE)]
    assert score.pair_nodes(pred, gold) == {0: 0, 1: 1}


def test_contains_direction_follows_the_pairing():
    c = ctx()
    gold = CASES["c2"]["gold"]
    swapped = {"area": {"type": "area", "value": "Bonn"}, "nodes": [node(0, "cafe", CAFE), node(1, "park", PARK)],
               "edges": [{"source": 1, "target": 0, "type": "contains"}]}
    assert score.match_imr(swapped, gold["imr"], gold["query"], c, None)["perfect"] is True
    wrong = {**swapped, "edges": [{"source": 0, "target": 1, "type": "contains"}]}
    fields = score.match_imr(wrong, gold["imr"], gold["query"], c, None)
    assert fields["edges"] is False and fields["tags"] is True and fields["perfect"] is False


def test_area_by_osm_id_and_distance_in_any_unit():
    c = ctx()
    gold = CASES["c1"]["gold"]
    pred = {"area": {"type": "area", "value": "Cologne"}, "nodes": [node(5, "bakery", BAKERY), node(7, "cafe", CAFE)],
            "edges": [{"source": 5, "target": 7, "type": "dist", "value": "0.1 km"}]}
    fields = score.match_imr(pred, gold["imr"], gold["query"], c, None)
    assert fields["area"] is True and fields["edges"] is True and fields["perfect"] is True
    pred["area"]["value"] = "Bonn"
    assert score.match_imr(pred, gold["imr"], gold["query"], c, None)["area"] is False


def test_names_as_the_official_benchmark_pairs_them():
    c = ctx(index={"cafe": CAFE, "coffee shop": CAFE, "bakery": BAKERY})
    assert c.same_bundle("Coffee Shop", "cafe")
    assert c.same_bundle("fast food place", "fast food") and c.same_bundle("ruin", "ruins")
    assert not c.same_bundle("bakery", "cafe")


def test_cluster_fields():
    c = ctx()
    gold = {"area": {"type": "bbox"}, "nodes": [node(0, "bench", CAFE, type="cluster", minPoints=3, maxDistance="20 m")],
            "edges": []}
    lost = {"area": {"type": "bbox"}, "nodes": [node(0, "bench", CAFE)], "edges": []}
    fields = score.match_imr(lost, gold, {"entities": [{"id": 0, "name": "bench"}]}, c, None)
    assert fields["types"] is False and fields["cluster"] is False and fields["tags"] is True
    kept = {"area": {"type": "bbox"}, "nodes": [node(0, "bench", CAFE, type="cluster", minPoints=3, maxDistance="0.02 km")],
            "edges": []}
    assert score.match_imr(kept, gold, {"entities": [{"id": 0, "name": "bench"}]}, c, None)["perfect"] is True
    assert score.match_imr(lost, CASES["c2"]["gold"]["imr"], {}, c, None)["cluster"] is None


def test_lost_property_is_a_property_miss():
    c = ctx()
    gold = {"area": {"type": "bbox"}, "nodes": [node(0, "building", TALL)], "edges": []}
    pred = {"area": {"type": "bbox"}, "nodes": [node(0, "building", [{"or": [{"key": "building", "operator": "=",
                                                                              "value": "***any***"}]}])], "edges": []}
    fields = score.match_imr(pred, gold, {"entities": [{"id": 0, "name": "building"}]}, c, None)
    assert fields["tags"] is True and fields["properties"] is False


def test_no_imr_fails_every_field():
    fields = score.match_imr(None, CASES["c1"]["gold"]["imr"], {}, ctx(), None)
    assert not fields["perfect"] and fields["node_tags"] == [False, False] and fields["cluster"] is None


def test_conditions_kept_counts_each_condition_on_its_own():
    """CAP-c2: area, objects, properties, clusters and relations, each kept or lost."""
    c = ctx()
    gold = {"area": {"type": "area", "value": "Köln"},
            "nodes": [node(0, "building", TALL), node(1, "cafe", CAFE, type="cluster", minPoints=3, maxDistance="100 m")],
            "edges": [{"source": 0, "target": 1, "type": "distance", "value": "200 m"}]}
    query = {"entities": [{"id": 0, "name": "building"}, {"id": 1, "name": "cafe"}]}
    same = score.match_imr(gold, gold, query, c, None)["conditions"]
    assert same == {"total": 6, "kept": 6, "lost": []}       # area, 2 objects, 1 property, 1 cluster, 1 relation
    plain = {"area": {"type": "area", "value": "Köln"},
             "nodes": [node(0, "building", [{"or": [{"key": "building", "operator": "=", "value": "***any***"}]}]),
                       node(1, "cafe", CAFE)], "edges": []}
    lost = score.match_imr(plain, gold, query, c, None)["conditions"]
    assert lost["kept"] == 3 and sorted(lost["lost"]) == ["cluster of cafe", "property of building", "relation distance"]
    # kept in another form: a bundle that holds the property ("italian restaurant") or a wider colour list
    italian = [{"and": [{"key": "amenity", "operator": "=", "value": "***any***"},
                        {"key": "cuisine", "operator": "=", "value": "italian"}]}]
    restaurant = [{"and": [{"or": [{"key": "amenity", "operator": "=", "value": "restaurant"}]},
                           {"key": "cuisine", "operator": "=", "value": "italian"}]}]
    other = score.match_imr({"area": {"type": "bbox"}, "nodes": [node(0, "italian restaurant", italian)], "edges": []},
                            {"area": {"type": "bbox"}, "nodes": [node(0, "restaurant", restaurant)], "edges": []},
                            {"entities": [{"id": 0, "name": "restaurant"}]}, c, None)
    assert other["conditions"]["lost"] == [] and other["tags"] is False
    missing = score.match_imr(None, gold, query, c, None)["conditions"]
    assert missing["kept"] == 0 and missing["total"] == 6


def test_a_stated_limit_keeps_the_condition_spot_cannot_express():
    case = gold_case("lim2", CASES["c1"]["gold"]["imr"], CASES["c1"]["gold"]["query"], category="all_conditions")
    case["gold"]["limits"] = ["good reviews"]
    c = score.Context({"lim2": case}, ids={}, geocoder=StubGeocoder())
    imr = CASES["c1"]["gold"]["imr"]
    chat = {"area": {"type": "area", "value": "Köln"}, "entities": [{"id": 0, "name": "cafe"}]}

    def row(limitations):
        return {"case_id": "lim2", "path": "chat", "run_index": 0, "status": "ok", "seconds": 1.0, "db": "osm_prod",
                "hops": [hop("chat", {"query": chat, "limitations": limitations}), hop("convert", imr),
                         hop("run", features([]))], "final": {"query": imr, "result": features([])}}

    stated = score.score_row(row([{"category": "external_data", "detail": "good reviews"}]), c)["imr"]["conditions"]
    assert stated["lost"] == [] and stated["total"] == 5        # area, 2 objects, 1 relation, 1 limit
    silent = score.score_row(row([]), c)["imr"]["conditions"]
    assert silent["lost"] == ["limit good reviews"] and silent["kept"] == 4
    figures = score.aggregate([score.score_row(row([]), c), score.score_row(row([{"detail": "x"}]), c)])
    assert figures["all_conditions_kept"] == 0.5 and figures["conditions_kept"] == pytest.approx(9 / 10)


# ---------------------------------------------------------------------------------------------
# result


def test_result_precision_recall():
    found = score.score_result({"node/1", "node/3", "node/8"}, IDS["osm_prod"]["c1"], False)
    assert found["precision"] == pytest.approx(2 / 3) and found["recall"] == pytest.approx(2 / 3)
    assert found["exact"] is False
    assert score.score_result({"node/1", "node/2", "node/3"}, IDS["osm_prod"]["c1"], False)["exact"] is True


def test_empty_answers():
    empty_gold = {"ids": {"0": []}}
    assert score.score_result(set(), empty_gold, False)["f1"] == 1.0
    assert score.score_result({"node/1"}, empty_gold, False)["f1"] == 0.0
    assert score.score_result(set(), IDS["osm_prod"]["c1"], False)["f1"] == 0.0
    assert score.score_result(None, IDS["osm_prod"]["c1"], False)["ran"] is False


def test_over_the_cut_counts_at_most_500():
    gold = IDS["osm_prod"]["big"]
    kept = {f"node/{i}" for i in range(100, 600)}
    found = score.score_result(kept, gold, True)
    assert found["recall"] == 1.0 and found["precision"] == 1.0 and found["exact"] is True
    assert found["expected"] == 500
    mixed = {f"node/{i}" for i in range(400)} | {f"way/{i}" for i in range(100)}
    found = score.score_result(mixed, gold, True)
    assert found["precision"] == pytest.approx(0.8) and found["recall"] == pytest.approx(0.8)
    # without the rule the same answer would lose recall for a cut the API makes on purpose
    assert score.score_result(kept, gold, False)["recall"] == pytest.approx(500 / 600)


# ---------------------------------------------------------------------------------------------
# rows


def test_query_row_scored():
    imr = CASES["c1"]["gold"]["imr"]
    out = score.score_row(oneshot_row("c1", imr, ["node/1", "node/2", "node/3"]), ctx())
    assert out["success"] and out["imr"]["perfect"] and out["result"]["f1"] == 1.0 and out["failure"] is None


def test_unexpected_cut_reported():
    imr = CASES["c1"]["gold"]["imr"]
    row = oneshot_row("c1", imr, ["node/1"], warnings=[{"type": "maxNodesExceeded", "sets": ["cafe"]}])
    assert score.score_row(row, ctx())["unexpected_cut"] is True
    big = oneshot_row("big", CASES["big"]["gold"]["imr"], [f"node/{i}" for i in range(500)],
                      warnings=[{"type": "maxNodesExceeded", "sets": ["cafe"]}])
    scored = score.score_row(big, ctx())
    assert scored["unexpected_cut"] is False and scored["result"]["recall"] == 1.0


def test_limit_refused_counts_as_success_even_if_the_harness_stops_at_geocode():
    refusal = {"reply": "routes are not possible", "query": {"area": {"type": "bbox"}, "entities": []},
               "changed": False, "refusal": {"category": "off_topic"}}
    row = chat_row("lim", refusal, [hop("convert", {"nodes": []}), hop("validate", {}),
                                    hop("geocode", {"type": "bbox"}, ok=False, status=0)],
                   error="the query uses the map view (bbox) and the case gives no bbox")
    out = score.score_row(row, ctx())
    assert out["success"] is True and out["failure"] is None


def test_limit_answered_with_a_query_is_a_miss():
    answer = {"reply": "here", "query": {"area": {"type": "area", "value": "Köln"},
                                         "entities": [{"id": 0, "name": "route"}]}, "changed": True}
    out = score.score_row(chat_row("lim", answer, status="ok", failed_hop=None, final={"result": features([])}), ctx())
    assert out["success"] is False and out["failure"] == "limit answered with a query"
    noted = dict(answer, limitations=["routing"])
    out = score.score_row(chat_row("lim", noted, status="ok", failed_hop=None, final={"result": features([])}), ctx())
    assert out["failure"] == "limit answered with a query (noted)"


def test_limit_scored_on_the_answer_when_a_later_hop_has_a_harness_error():
    row = oneshot_row("lim", {"area": {"type": "area", "value": "A, B"}, "nodes": [node(0, "cafe", CAFE)]}, [],
                      status="harness_error")
    out = score.score_row(row, ctx())
    assert out["scored"] and out["failure"] == "limit answered with a query"


def test_query_case_answered_with_an_empty_query():
    empty = {"reply": "Which place?", "query": {"area": {"type": "bbox"}, "entities": []}, "changed": False}
    row = chat_row("c1", empty, [hop("convert", {"area": {"type": "bbox"}, "nodes": []})],
                   error="the query uses the map view (bbox) and the case gives no bbox")
    out = score.score_row(row, ctx())
    assert out["success"] is False and out["failure"] == "chat: no query" and out["imr"]["perfect"] is False


def test_failed_hop_reason_and_harness_error():
    imr = CASES["c1"]["gold"]["imr"]
    row = {**oneshot_row("c1", imr, [], status="failed"), "failed_hop": "validate", "error": "400: duplicateNodeNames"}
    assert score.score_row(row, ctx())["failure"] == "validate: duplicateNodeNames"
    row = {**oneshot_row("c1", imr, [], status="harness_error"), "error": "area 'X' is not in the geocode cache"}
    assert score.score_row(row, ctx())["scored"] is False
    timeout = {**oneshot_row("c1", imr, [], status="failed"), "failed_hop": "run", "error": "408: queryTimeout"}
    timeout["hops"][-1].update(ok=False, status=408, error="408: queryTimeout")
    out = score.score_row(timeout, ctx())
    assert out["timeout"] == "run" and out["failure"] == "run: timeout"


def test_final_imr_after_a_merge():
    first = {"area": {"type": "area", "value": "Köln"}, "nodes": [node(0, "cafe", CAFE)], "edges": []}
    merged = {**first, "nodes": [node(0, "cafe", CAFE), node(1, "bakery", BAKERY)]}
    row = {"hops": [hop("chat", {}), hop("convert", first), hop("sync", {}, turn=1), hop("chat", {}, turn=1),
                    hop("convert", {"nodes": []}, turn=1), hop("merge", {"spotQuery": merged}, turn=1)]}
    assert score.final_imr(row) == merged


# ---------------------------------------------------------------------------------------------
# the report


def write_run(folder, rows, name):
    folder.mkdir(parents=True)
    (folder / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (folder / "meta.json").write_text(json.dumps({"run_id": name, "set": "invented", "db": "osm_prod", "runs": 2}))


def invented_run(seconds_b=2.0, f1_hit=True):
    c1 = CASES["c1"]["gold"]["imr"]
    c2 = CASES["c2"]["gold"]["imr"]
    rows = []
    for run_index in (0, 1):
        rows.append(oneshot_row("c1", c1, ["node/1", "node/2", "node/3"] if f1_hit else ["node/1"],
                                run_index=run_index, seconds=2.0 + run_index))
        rows.append(oneshot_row("c2", c2, ["way/9", "node/4"], osm="relation/62508", run_index=run_index,
                                seconds=seconds_b))
    return rows


def test_report_is_the_same_twice_and_splits_dev_and_heldout(tmp_path):
    write_run(tmp_path / "a", invented_run(), "a")
    first = score.build_report(tmp_path / "a", ctx())
    second = score.build_report(tmp_path / "a", ctx())
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    groups = first["paths"]["oneshot"]["groups"]
    assert set(groups) == {"all", "dev", "heldout"}
    assert groups["all"]["runs"] == 2
    assert groups["all"]["result_f1"]["mean"] == 1.0
    assert groups["all"]["latency_median"] == {"mean": 2.25, "min": 2.0, "max": 2.5}
    assert groups["dev"]["query_cases"]["mean"] == 1


def test_report_vs_marks_changes_beyond_the_noise_band(tmp_path):
    write_run(tmp_path / "a", invented_run(), "a")
    write_run(tmp_path / "b", invented_run(f1_hit=False), "b")
    a, b = score.build_report(tmp_path / "a", ctx()), score.build_report(tmp_path / "b", ctx())
    text = score.render(a, b, categories=True)
    line = next(l for l in text.splitlines() if l.strip().startswith("result F1") and "/ all" not in l)
    assert "beyond noise" in line
    assert "1 better, 0 worse than b" in text
    assert "by category" in text


def test_report_command_writes_report_json(tmp_path):
    write_run(tmp_path / "a", invented_run(), "a")

    class Settings:
        geocode_dir = tmp_path / "geocode"

    lines = []
    score.report_command(tmp_path / "a", None, Settings(), None, log=lines.append)
    assert (tmp_path / "a" / "report.json").exists() and "pipeline success" in lines[0]


# ---------------------------------------------------------------------------------------------
# e2e real


def test_real_sample_is_distinct_and_seeded():
    prompts = ["Cafes in Bonn", "cafes  in bonn", "bars", "parks", "  ", "museums"]
    first = real.sample(prompts, 3, seed=1)
    assert [real.normalise(p) for p in first] == [real.normalise(p) for p in real.sample(list(reversed(prompts)), 3, seed=1)]
    assert len({real.normalise(p) for p in first}) == 3
    assert len(real.sample(prompts, 10)) == 4


def test_real_load_prompts_text_and_jsonl(tmp_path):
    (tmp_path / "p.txt").write_text("a\nb\n")
    (tmp_path / "p.jsonl").write_text('{"inputSentence": "x"}\n{"sentence": "y"}\n{"other": 1}\n')
    assert real.load_prompts(tmp_path / "p.txt") == ["a", "b"]
    assert real.load_prompts(tmp_path / "p.jsonl") == ["x", "y"]


def test_real_summary_counts_only():
    secret = "a very private prompt"
    rows = [
        {"path": "oneshot", "status": "ok", "seconds": 2.0, "hops": [hop("nlp", {"imr": {"nodes": [1]}})], "failed_hop": None},
        {"path": "oneshot", "status": "harness_error", "seconds": 1.0, "failed_hop": "geocode",
         "hops": [hop("nlp", {"imr": {"nodes": [1]}}), {**hop("geocode", None, ok=False), "harness_error": True,
                                                        "error": f"area '{secret}' is not in the geocode cache"}]},
        {"path": "oneshot", "status": "failed", "seconds": 70.0, "failed_hop": "validate",
         "hops": [hop("nlp", {"imr": {"nodes": [1]}}), hop("validate", None, ok=False, status=400, error=secret)]},
        {"path": "chat", "status": "failed", "seconds": 3.0, "failed_hop": "geocode",
         "hops": [hop("chat", {"query": {"entities": []}, "reply": secret})]},
    ]
    summary = real.summarise(rows)
    assert summary["oneshot"]["outcomes"] == {"area not recorded": 1, "ok": 1, "validate failed": 1}
    assert summary["oneshot"]["failure_rate"] == 0.5 and summary["oneshot"]["over_budget"] == 0.5
    assert summary["chat"]["outcomes"] == {"no query (refusal or question back)": 1}
    text = real.render(summary) + json.dumps(summary)
    assert secret not in text


def test_report_figures_when_a_case_that_ran_has_no_gold_ids():
    # a case built for another database only (or not built yet): scored without a result, no crash
    imr = CASES["c1"]["gold"]["imr"]
    context = ctx()
    del context.ids["osm_prod"]["c1"]
    rows = [score.score_row(oneshot_row("c1", imr, ["node/1"]), context),
            score.score_row(oneshot_row("c2", CASES["c2"]["gold"]["imr"], ["way/9", "node/4"], osm="relation/62508"),
                            context)]
    figures = score.aggregate(rows)
    assert figures["result_f1_ran"] == 1.0 and figures["result_f1"] == 1.0


def test_a_bare_length_value_is_metres():
    """For a length key, "10" is "10 m" (the query API reads both as 10 m); other keys keep the text."""
    bare = {"key": "height", "operator": ">", "value": "10"}
    assert score.canon(bare) == score.canon({**bare, "value": "10 m"}) == score.canon({**bare, "value": "0,01 km"})
    assert score.canon(bare) != score.canon({**bare, "value": "11 m"})
    levels = {"key": "building:levels", "operator": ">", "value": "10"}
    assert score.canon(levels) != score.canon({**levels, "value": "10 m"})
    assert score.canon({"key": "name", "operator": "=", "value": "1,100 m"}) == \
        score.canon({"key": "name", "operator": "=", "value": "1100 m"})


def test_a_timeout_of_the_frontend_code_is_a_timeout_not_a_harness_error():
    answer = {"reply": "ok", "query": {"area": {"type": "area", "value": "Köln"}, "entities": [{"id": 0, "name": "cafe"}]}}
    slow = hop("convert", None, ok=False, status=0, seconds=90.0,
               error="BridgeError: no answer from the frontend code within 90 s")
    slow["harness_error"] = True
    row = chat_row("c1", answer, [slow], status="harness_error", failed_hop=None,
                   error="no answer from the frontend code within 90 s")
    out = score.score_row(row, ctx())
    assert out["scored"] is True and out["success"] is False
    assert out["timeout"] == "convert" and out["failure"] == "convert: timeout" and out["status"] == "failed"
    figures = score.aggregate([out])
    assert figures["timeouts"] == 1 and figures["harness_errors"] == 0 and figures["pipeline_success"] == 0.0
    # a harness error of another kind stays unscored
    other = {**row, "hops": [row["hops"][0], {**slow, "error": "BridgeError: the frontend code exited (code 1)"}]}
    assert score.score_row(other, ctx())["scored"] is False


def test_the_60_s_and_the_llm_median_per_route_call():
    """A dialogue of two turns: each turn's chat and convert are one call of /api/transformSentence."""
    hops = [hop("chat", {}, seconds=40.0), hop("convert", {}, seconds=25.0), hop("validate", {}, seconds=0.1),
            hop("geocode", {}, seconds=0.0), hop("run", {}, seconds=1.0),
            hop("sync", {}, turn=1, seconds=0.01), hop("chat", {}, turn=1, seconds=20.0),
            hop("convert", {}, turn=1, seconds=1.0), hop("merge", {}, turn=1, seconds=0.01),
            hop("validate", {}, turn=1, seconds=0.1), hop("run", {}, turn=1, seconds=2.0)]
    assert sorted(score.route_calls({"hops": hops})) == [0.1, 0.1, 1.0, 2.0, 21.0, 65.0]
    row = {"case_id": "c1", "path": "chat", "db": "osm_prod", "run_index": 0, "status": "ok", "failed_hop": None,
           "error": None, "seconds": 89.2, "hops": hops, "final": {"turn": 1, "result": features(["node/1"])}}
    figures = score.aggregate([score.score_row(row, ctx())])
    assert figures["over_budget"] == 1.0                       # the case took 89 s
    assert figures["route_calls"] == 6 and figures["route_over_budget"] == pytest.approx(1 / 6)
    assert figures["llm_median"] == 60.0 and figures["llm_call_median"] == 30.0


def test_an_area_without_objects_is_no_success():
    nothing = {"reply": "Here is Köln.", "query": {"area": {"type": "area", "value": "Köln"}, "entities": []},
               "changed": True}
    later = [hop("convert", {"area": {"type": "area", "value": "Köln"}, "nodes": []}), hop("validate", {}),
             hop("geocode", {"osm": "relation/62578"}), hop("run", features([]))]
    final = {"turn": 0, "query": {"area": {"type": "area", "value": "Köln"}, "nodes": []}, "result": features([])}
    out = score.score_row(chat_row("c1", nothing, later, status="ok", failed_hop=None, final=final), ctx())
    assert out["success"] is False and out["failure"] == "chat: area but no objects"
    # the same final query with a node is a success
    something = {**nothing, "query": {**nothing["query"], "entities": [{"id": 0, "name": "cafe"}]}}
    final_ok = {**final, "query": {**final["query"], "nodes": [node(0, "cafe", CAFE)]},
                "result": features(["node/1"])}
    out = score.score_row(chat_row("c1", something, later, status="ok", failed_hop=None, final=final_ok), ctx())
    assert out["success"] is True and out["failure"] is None


def test_a_failed_last_geocode_is_not_read_from_the_turn_before():
    first = hop("geocode", {"osm": "relation/62578"})
    failed = hop("geocode", {"name": "Atlantis", "areas": 0}, ok=False, turn=1, status=404,
                 error="noLocations: no area for 'Atlantis'")
    assert score.final_osm_area({"hops": [first]}) == "relation/62578"
    assert score.final_osm_area({"hops": [first, failed]}) is None
    # the merged search names Atlantis: its area is no longer Köln's
    imr = {"area": {"type": "area", "value": "Atlantis"}, "nodes": [node(0, "cafe", CAFE), node(1, "bakery", BAKERY)],
           "edges": [{"source": 0, "target": 1, "type": "distance", "value": "100 m"}]}
    gold = CASES["c1"]["gold"]
    fields = score.match_imr(imr, gold["imr"], gold["query"], ctx(), score.final_osm_area({"hops": [first, failed]}))
    assert fields["area"] is False


def test_names_are_casefolded_on_both_sides():
    """The tag index is keyed in lower case ("straße"); the names are casefolded ("strasse")."""
    index = {"straße": [{"or": [{"key": "highway", "operator": "=", "value": "residential"}]}],
             "wohnstrasse": [{"or": [{"key": "highway", "operator": "=", "value": "residential"}]}]}
    c = ctx(index)
    assert c.same_bundle("STRASSE", "Straße") and c.same_bundle("Straße", "Wohnstrasse")
    assert score.canon({"key": "name", "operator": "=", "value": "Hauptstraße"}) == \
        score.canon({"key": "Name", "operator": "=", "value": "HAUPTSTRASSE"})


def test_a_node_too_many_fails_nodes_not_every_field():
    gold = CASES["c1"]["gold"]
    extra = {"area": {"type": "area", "value": "Köln"},
             "nodes": [node(0, "cafe", CAFE), node(1, "bakery", BAKERY), node(2, "park", PARK)],
             "edges": [{"source": 0, "target": 1, "type": "distance", "value": "100 m"}]}
    fields = score.match_imr(extra, gold["imr"], gold["query"], ctx(), "relation/62578")
    assert fields["nodes"] is False and fields["perfect"] is False
    assert fields["tags"] and fields["names"] and fields["types"] and fields["properties"] and fields["edges"]
    missing = {**extra, "nodes": [node(0, "cafe", CAFE)], "edges": []}
    fields = score.match_imr(missing, gold["imr"], gold["query"], ctx(), "relation/62578")
    assert fields["nodes"] is False and fields["edges"] is False and fields["tags"] is True
    assert fields["node_tags"] == [True, False]
    nothing = {**extra, "nodes": [], "edges": []}
    fields = score.match_imr(nothing, gold["imr"], gold["query"], ctx(), "relation/62578")
    assert not any(fields[f] for f in ("nodes", "names", "types", "tags", "properties"))


def test_the_finer_terms_must_match_the_gold():
    # CAP-c8 to CAP-c14: a relation that points from the source to the target, an area's part, a node's size and top
    c = ctx()
    gold = CASES["c2"]["gold"]["imr"]
    query = CASES["c2"]["gold"]["query"]
    negated = {**gold, "edges": [{"source": 0, "target": 1, "type": "contains", "negate": True}]}
    plain = {**gold, "edges": [{"source": 0, "target": 1, "type": "contains"}]}
    assert score.match_imr(plain, negated, query, c, None)["edges"] is False
    assert score.match_imr(negated, negated, query, c, None)["edges"] is True
    north = {**gold, "area": {**gold["area"], "part": "north"}}
    assert score.match_imr(north, gold, query, c, None)["area"] is False
    sized = {**gold, "nodes": [{**gold["nodes"][0], "size": {"min_area": "1 ha"}}, *gold["nodes"][1:]]}
    again = {**gold, "nodes": [{**gold["nodes"][0], "size": {"min_area": "10000 m2"}}, *gold["nodes"][1:]]}
    assert score.match_imr(again, sized, query, c, None)["properties"] is True
    assert score.match_imr(gold, sized, query, c, None)["properties"] is False
