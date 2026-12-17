"""./bench's own logic on invented rows: kinds, hops, regions, verdicts, the summary and the tables."""

import json

import pytest

from spotbench import cli
from spotbench.e2e_layer import (Regions, SetRun, answerable_of, broke_at, by_answerable, by_hop, by_kind,
                                 compact_query, hop_of, kind_of, script_of)
from spotbench.summary import Report, compare, judge_e2e, judge_official, worst


def fig(mean, low=None, high=None):
    return {"mean": mean, "min": mean if low is None else low, "max": mean if high is None else high}


def runs(n, **figures):
    return {"runs": n, **figures}


# -- kinds, hops, scripts, regions --------------------------------------------------------------

def test_a_case_that_expects_a_limit_is_a_limit_case_whatever_its_category():
    assert kind_of({"category": "several_areas", "gold": {"expect": "limit"}}) == "limit cases"
    assert kind_of({"category": "several_areas", "gold": {"expect": "query"}}) == "areas"
    assert kind_of({"category": "height_compare"}) == "heights and measurements"
    assert kind_of({"category": "invented"}) == "other"


@pytest.mark.parametrize("failure, hop", [
    ("limit answered with a query (noted)", "LLM"), ("chat: no query", "LLM"), ("nlp: area but no objects", "LLM"),
    ("validate: duplicateNodeNames", "schema validate"), ("geocode: noLocations", "geocode"),
    ("run: queryTimeout", "query API"), ("convert: no answer from the frontend code within 90 s", "frontend code"),
    ("nlp: tagSearchUnavailable after 3 attempts", "tag search"), ("harness error: area not recorded", "harness"),
    ("something: else", "other"), (None, None)])
def test_each_failure_line_points_at_a_part_of_the_pipeline(failure, hop):
    assert hop_of(failure) == hop


def test_a_row_that_ran_tells_a_wrong_reading_from_wrong_ids():
    base = {"scored": True, "success": True, "expect": "query"}
    assert broke_at({**base, "result": {"f1": 1.0}, "imr": {"perfect": True}}) is None
    assert broke_at({**base, "result": {"f1": 0.5}, "imr": {"perfect": True}}) == "ran: IMR right, ids differ"
    assert broke_at({**base, "result": {"f1": 0.5}, "imr": {"perfect": False}}) == "ran: IMR differs from the gold"
    assert broke_at({"scored": False, "success": None, "failure": None}) is None


def test_the_script_of_a_sentence_or_a_dialogue():
    assert script_of({"sentence": "аптеки во Скопје"}) == "Cyrillic"
    assert script_of({"turns": ["cafes in Bonn", "near Кафе"]}) == "Cyrillic"
    assert script_of({"sentence": "Cafés in Köln"}) == "Latin"


class FakeArea:
    def __init__(self, lon):
        self.geometry = {"type": "Polygon", "coordinates": [[[lon, 41.9], [lon + 0.1, 42.0], [lon, 41.9]]]}


class FakeGeocoder:
    def lookup(self, name):
        return {"Skopje": FakeArea(21.4), "Bonn": FakeArea(7.1)}.get(name)


def test_the_region_comes_from_the_recorded_outline():
    regions = Regions(FakeGeocoder())
    assert regions.of({"areas": ["Skopje"]}) == "North Macedonia"
    assert regions.of({"areas": ["Bonn"]}) == "Köln, Bonn, Aachen"
    assert regions.of({"areas": ["Atlantis"]}) == "unknown"
    assert regions.of({}) == "map view"


def test_a_query_in_a_few_words():
    text = compact_query({"area": {"type": "area", "value": "Bonn"},
                          "entities": [{"id": 0, "name": "cafe", "properties": [{"name": "height", "operator": ">", "value": "20 m"}]},
                                       {"id": 1, "name": "bench", "type": "cluster", "minPoints": 3, "maxDistance": "50 m"}],
                          "relations": [{"source": 0, "target": 1, "type": "distance", "value": "100 m"}]})
    assert text == ("area Bonn; objects: cafe [height > 20 m], bench (cluster 3 within 50 m); "
                    "relations: 0-1 distance 100 m")
    assert compact_query(None) == "(no search)"


# -- verdicts -----------------------------------------------------------------------------------

def test_a_drop_beyond_the_noise_band_fails_and_one_within_it_passes():
    assert compare(fig(0.90, 0.88, 0.92), fig(0.95, 0.94, 0.96))[0] == "beyond"
    assert compare(fig(0.93, 0.92, 0.94), fig(0.95, 0.93, 0.97))[0] == "worse"
    assert compare(fig(0.96), fig(0.95))[0] == "better"
    assert compare(fig(0.90), fig(0.95))[0] == "beyond"          # three equal runs: a band of 0
    assert compare(fig(0.90), fig(0.95), single=True)[0] == "worse"
    base = runs(3, pipeline_success=fig(0.95, 0.94, 0.96), result_f1=fig(0.9, 0.89, 0.91))
    assert judge_e2e(runs(1, pipeline_success=fig(0.90), result_f1=fig(0.9)), base)[0] == "fail"
    assert judge_e2e(runs(1, pipeline_success=fig(0.95), result_f1=fig(0.9)), base)[0] == "ok"


def test_one_run_on_each_side_has_no_band_so_a_drop_only_warns():
    status, notes = judge_e2e(runs(1, pipeline_success=fig(0.90), result_f1=fig(0.9)),
                              runs(1, pipeline_success=fig(0.95), result_f1=fig(0.9)))
    assert status == "warn" and "no noise band" in notes[0]


def test_a_run_with_nothing_scored_fails():
    # every row a harness error: no figure, which compared as "the same" (review of M5)
    base = runs(3, pipeline_success=fig(0.95, 0.94, 0.96), result_f1=fig(0.9, 0.89, 0.91))
    status, notes = judge_e2e(runs(1, pipeline_success=fig(None), result_f1=fig(None), harness_errors=fig(40)), base)
    assert status == "fail" and "pipeline success not scored" in notes


def test_timeouts_and_harness_errors_warn():
    mine = {"pipeline_success": fig(0.95), "result_f1": fig(0.9), "timeouts": fig(1), "harness_errors": fig(0)}
    assert judge_e2e(mine, None) == ("warn", ["1 timeouts per run", "no baseline"])
    assert judge_e2e({}, None)[0] == "none"
    assert worst(["ok", "warn", "none"]) == "warn" and worst(["ok", "fail"]) == "fail" and worst([]) == "none"


def test_the_official_layer_is_judged_on_the_perfect_match():
    def official(mean, low, high):
        return {"runs": 3, "parts": {"all": {"perfect match": {"group": "all", "mean": mean, "min": low, "max": high}}}}
    assert judge_official(official(70.0, 69.5, 70.5), official(74.6, 74.0, 75.0))[0] == "fail"
    assert judge_official(official(74.0, 73.0, 75.0), official(74.6, 74.0, 75.0))[0] == "ok"
    assert judge_official({}, None)[0] == "none"


# -- the summary and the tables on invented rows ----------------------------------------------

CASES = {
    "c1": {"id": "c1", "sentence": "cafes in Bonn", "areas": ["Bonn"], "category": "basic",
           "gold": {"expect": "query", "query": {"area": {"type": "area", "value": "Bonn"}, "entities": [{"id": 0, "name": "cafe"}]}}},
    "c2": {"id": "c2", "sentence": "аптеки во Скопје", "areas": ["Skopje"], "category": "name_nonlatin",
           "gold": {"expect": "query", "query": {"area": {"type": "area", "value": "Skopje"}, "entities": [{"id": 0, "name": "pharmacy"}]}}},
    "c3": {"id": "c3", "sentence": "concerts tonight in Köln", "areas": ["Köln"], "category": "limit",
           "gold": {"expect": "limit"}},
}


class FakeScorer:
    def __init__(self):
        self.regions = Regions(FakeGeocoder())

    def case(self, case_id):
        return CASES.get(case_id, {})


def scored(case_id, path, run_index, success, f1=None, failure=None, perfect=True):
    case = CASES[case_id]
    row = {"case_id": case_id, "path": path, "run_index": run_index, "scored": True, "success": success,
           "failure": failure, "expect": case["gold"]["expect"], "status": "ok" if success else "failed",
           "category": case["category"], "split": "dev", "seconds": 2.0, "timeout": None,
           "llm_seconds": 1.0, "llm_calls": [1.0], "route_calls": [2.0]}
    if row["expect"] == "query":
        row["imr"] = {"perfect": perfect, **{f: perfect for f in ("area", "nodes", "names", "types", "tags",
                                                                    "properties", "cluster", "edges")}, "node_tags": [perfect]}
        row["result"] = {"f1": f1 if f1 is not None else (1.0 if success else 0.0), "precision": 1.0, "recall": 1.0,
                         "exact": f1 == 1.0}
        row["empty"] = False
        row["unexpected_cut"] = False
    return row


def setrun(name, rows, runs=1):
    raw = [{"case_id": r["case_id"], "path": r["path"], "run_index": r["run_index"], "hops": [], "final": None}
           for r in rows]
    return SetRun(name=name, run=f"run-{name}", db="osm_full", runs=runs, rows=raw, scored=rows)


def test_the_summary_and_the_tables_name_the_failing_cases_and_the_hop():
    now = setrun("quick", [scored("c1", "oneshot", 0, True, 1.0), scored("c2", "oneshot", 0, False,
                                                                       failure="validate: duplicateNodeNames"),
                           scored("c3", "oneshot", 0, False, failure="limit answered with a query"),
                           scored("c1", "chat", 0, True, 0.5, perfect=False), scored("c2", "chat", 0, True, 1.0),
                           scored("c3", "chat", 0, True)])
    before = setrun("dev", [scored("c1", "oneshot", i, True, 1.0) for i in range(3)] +
                    [scored("c2", "oneshot", i, True, 1.0) for i in range(3)] +
                    [scored("c3", "oneshot", i, False, failure="limit answered with a query") for i in range(3)], runs=3)
    report = Report("try", "quick", "osm_full", {"quick": now}, {"quick": before}, None, None, "base", scorer=FakeScorer())
    statuses = report.layer_status()
    assert statuses[5][0] == "fail"          # one-shot success 33% against 67% with no spread
    assert statuses[1][0] == statuses[3][0] == "none"
    text = report.summary()
    assert "| 5 end to end | ❌ |" in text
    assert "`c2` quick one-shot, 1 of 1 runs, at **schema validate**: validate: duplicateNodeNames" in text
    assert "Worse than the baseline: `c2` (quick one-shot)" in text
    tables = report.tables()
    assert "| names, non-Latin | 1 | 0.0% | 0.000 | 0 / 1 (c2) |" in tables
    assert "| schema validate | 1: c2 | - |" in tables
    assert "| ran: IMR differs from the gold | - | 1: c1 |" in tables
    assert "| North Macedonia | Cyrillic |" in tables
    assert "| quick | one-shot | c2 | names, non-Latin | 1 of 1 | schema validate |" in tables
    kinds = by_kind(now, FakeScorer(), before)
    assert kinds["limit cases"]["chat"]["success"] == 1.0
    assert by_hop(now)["LLM"]["oneshot"]["cases"] == ["c3"]


# -- resuming -----------------------------------------------------------------------------------

def test_a_run_counts_as_done_only_when_every_path_has_every_row(tmp_path):
    folder = tmp_path / "r"
    folder.mkdir()
    assert not cli.complete(folder)
    meta = {"cases": ["a", "b"], "runs": 3, "paths": ["oneshot", "chat"],
            "totals": {"oneshot": {"rows": 6}, "chat": {"rows": 6}}}
    (folder / "meta.json").write_text(json.dumps(meta))
    assert cli.complete(folder)
    meta["totals"]["chat"]["rows"] = 4
    (folder / "meta.json").write_text(json.dumps(meta))
    assert not cli.complete(folder)


def test_the_official_chat_signs_its_tag_search_calls_and_a_run_without_it_fails(tmp_path, monkeypatch):
    """M8 review: the chat's evaluate.py got the tag search's address but not the secret, so since
    session 19 every official chat run fell back to the local table and still counted."""
    from types import SimpleNamespace

    from e2e import net
    from spotbench import official

    env = official.chat_env()
    assert env["SERVICE_TOKEN_SECRET"] == net.service_secret() and len(env["SERVICE_TOKEN_SECRET"]) >= 16
    assert env["SPOT_TAG_SEARCH_URL"] == official.TAG_SEARCH

    settings = SimpleNamespace(gold=tmp_path / "gold.xlsx", gold_sheet="s", workers=1, chatbot=tmp_path)

    def fake_run(cmd, cwd, env, log):  # the chat answered, but on its local table
        log.write_text("Tag search unavailable (ValueError('x')); using the local descriptor check.\n")
        (tmp_path / "chat0.partial.jsonl").write_text("{}\n")
        return 0

    monkeypatch.setattr(official, "_run", fake_run)
    with pytest.raises(RuntimeError, match="without the stack's tag search"):
        official.predict_chat(settings, tmp_path, 0)
    assert not (tmp_path / "chat0.jsonl").exists()


# -- G4: answerable, partly answerable, unanswerable --------------------------------------------

def test_g4_a_case_is_answerable_partly_answerable_or_unanswerable():
    assert answerable_of({"gold": {"expect": "query"}}) == "answerable"
    assert answerable_of({"gold": {"expect": "query", "limits": ["good reviews"]}}) == "partly answerable"
    assert answerable_of({"gold": {"expect": "limit"}}) == "unanswerable"
    assert answerable_of({}) == "answerable"


def test_g4_the_split_scores_each_group_apart_and_counts_the_stated_limits():
    CASES["c4"] = {"id": "c4", "sentence": "cafes with good reviews in Bonn", "areas": ["Bonn"], "category": "basic",
                   "gold": {"expect": "query", "limits": ["good reviews"],
                            "query": {"area": {"type": "area", "value": "Bonn"}, "entities": [{"id": 0, "name": "cafe"}]}}}
    try:
        stated, lost = scored("c4", "chat", 0, True, 1.0), scored("c4", "chat", 1, True, 1.0)
        stated["imr"]["conditions"] = {"lost": []}
        lost["imr"]["conditions"] = {"lost": ["limit good reviews"]}
        run = setrun("dev", [scored("c1", "chat", 0, True, 1.0), scored("c3", "chat", 0, False,
                                                                       failure="limit answered with a query"),
                             stated, lost], runs=2)
        groups = by_answerable(run, FakeScorer())
        assert groups["answerable"]["chat"]["success"] == 1.0
        assert groups["unanswerable"]["chat"]["success"] == 0.0
        assert groups["partly answerable"]["chat"]["limit_stated"] == 0.5
        assert groups["answerable"]["chat"]["limit_stated"] is None
        tables = Report("try", "full", "osm_full", {"dev": run}, {}, None, None, None, scorer=FakeScorer()).tables()
        assert "### Answerable, partly answerable, unanswerable (G4)" in tables
        assert "| partly answerable | 1 | 100.0% | 1.000 | 50.0% |" in tables
        assert "| unanswerable | 1 | 0.0% | - | - |" in tables
    finally:
        CASES.pop("c4", None)
