"""The checks and regression cases of layers 1, 2 and 4 (spotbench/cases), on invented input: the
runner and its verdicts, the stand-in hub, the data comparison rules, the unit-test registry and its
JUnit reading, and the summary's naming of a bug that came back."""

import json
import urllib.request

import pytest

from spotbench import cases as framework
from spotbench.cases import CaseSkipped, Result, check, data, layer_verdict, run, unit
from spotbench.e2e_layer import guards
from spotbench.fakehub import FakeHub
from spotbench.summary import Report


class FakeCtx:
    def __init__(self, missing=None):
        self._missing = missing or {}

    def missing(self, need):
        return self._missing.get(need)


def make(name, fn, layer=4, bugs=(), needs=()):
    return framework.Case(name, layer, "query API", name, fn, tuple(bugs), tuple(needs))


# -- the runner -------------------------------------------------------------------------------

def test_a_case_passes_fails_skips_or_crashes_with_its_reason():
    def passes(ctx):
        return "fine"

    def fails(ctx):
        check(False, "height = 30 m found 0")

    def skips(ctx):
        raise CaseSkipped("no object with length=1,128")

    def crashes(ctx):
        return {}["x"]

    results = run([make("a", passes), make("b", fails, bugs=("QA1",)), make("c", skips), make("d", crashes),
                   make("e", passes, needs=("stack",))], FakeCtx({"stack": "no stack: the query API does not answer"}))
    assert [r.status for r in results] == ["pass", "fail", "skip", "fail", "skip"]
    assert results[0].detail == "fine" and results[1].detail == "height = 30 m found 0"
    assert results[3].detail.startswith("KeyError") and "test_cases.py" in results[3].detail
    assert results[4].detail.startswith("no stack")


def test_a_layer_fails_on_one_failing_case_and_names_its_bug():
    rows = [Result("a", 4, "t", "", (), "pass").as_dict(), Result("b", 4, "t", "", ("QA1", "QA9"), "fail", "x").as_dict(),
            Result("c", 4, "t", "", (), "skip", "no stack").as_dict(), Result("d", 1, "t", "", (), "skip", "no stack").as_dict()]
    status, text = layer_verdict(rows, 4)
    assert status == "fail" and "1 of 2 cases pass, 1 not run" in text and "b (QA1/QA9)" in text
    assert layer_verdict(rows, 1) == ("none", "1 cases not run: no stack")
    assert layer_verdict(rows, 2) == ("none", "no cases")
    assert layer_verdict([rows[0]], 4) == ("ok", "1 of 1 cases pass")


def test_every_registered_case_has_a_unique_name_a_layer_and_a_title():
    every = framework.all_cases()
    assert len({c.name for c in every}) == len(every) >= 50
    assert {c.layer for c in every} == {1, 2, 4}
    assert all(c.title and c.title != c.name for c in every)
    assert all(need in ("stack", "db", "es", "pbf", "nlp-fake", "node") for c in every for need in c.needs)


def test_select_by_bug_layer_target_and_name():
    every = framework.all_cases()
    assert {c.name for c in framework.select(every, bugs=["QA1"])} >= {"query-api-height-equals-in-metres"}
    assert all(c.layer == 1 for c in framework.select(every, layers=[1]))
    assert all(c.target == "NLP" for c in framework.select(every, targets=["NLP"]))
    assert [c.name for c in framework.select(every, names=["row-counts"])] == ["data-row-counts"]


# -- the stand-in hub -------------------------------------------------------------------------

def post(url, body):
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_the_stand_in_hub_answers_by_the_sentence_and_keeps_what_it_was_sent():
    hub = FakeHub().start()
    try:
        hub.set("Cafés in İstanbul", "area: x")
        hub.set("Cafés in İstanbul near a park", "area: y")
        hub.set("a failing one", FakeHub.FAIL)
        url = hub.url + "/chat/completions"
        message = lambda text: {"model": "m", "messages": [{"role": "system", "content": "rules"},
                                                           {"role": "user", "content": f"SENTENCE: {text}\n\nOUTPUT:"}]}
        status, body = post(url, message("cafés in  İstanbul"))
        assert status == 200 and body["choices"][0]["message"]["content"] == "area: x"
        status, body = post(url, message("Cafés in İstanbul near a park"))
        assert body["choices"][0]["message"]["content"] == "area: y"   # the longer sentence wins
        assert post(url, message("a failing one"))[0] == 500
        assert post(url, message("never registered"))[0] == 500
        assert hub.sent_for("Cafés in İstanbul near a park") == ["SENTENCE: Cafés in İstanbul near a park\n\nOUTPUT:"]
        with urllib.request.urlopen(hub.url + "/models", timeout=5) as response:
            assert json.loads(response.read())["data"][0]["id"]
    finally:
        hub.stop()


# -- layer 1: the data rules ------------------------------------------------------------------

def test_osm_full_leaves_out_no_key():
    original = {"amenity": "cafe", "name": "Café", "source": "survey", "note:de": "x", "opening_hours": "Mo-Fr"}
    assert data.tag_problems("osm_full", dict(original), original, None) == []
    problems = data.tag_problems("osm_full", {"amenity": "cafe", "name": "Cafe"}, original, None)
    assert "name='Cafe' (extract: 'Café')" in problems and "opening_hours left out" in problems
    assert "source left out" in problems and "note:de left out" in problems


def test_osm_prod_keeps_its_allowed_keys():
    original = {"amenity": "cafe", "name": "Café", "opening_hours": "Mo-Fr"}
    assert data.tag_problems("osm_prod", {"amenity": "cafe", "name": "Café"}, original, {"amenity", "name"}) == []
    assert data.tag_problems("osm_prod", {"amenity": "cafe"}, original, {"amenity", "name"}) == ["name left out (an allowed key)"]


def test_rows_against_the_extract():
    node = {"id": 1, "tags": {"a": "b"}, "lon": 7.1, "lat": 50.7}
    assert data.row_problems("osm_full", "node", node, {"tags": {"a": "b"}, "lon": 7.1, "lat": 50.7}, None) == []
    assert data.row_problems("osm_full", "node", node, {"tags": {"a": "b"}, "lon": 7.2, "lat": 50.7}, None)
    assert data.row_problems("osm_full", "node", node, None, None) == ["not in the extracts"]
    way = {"id": 2, "tags": {"highway": "footway"}, "g": "POLYGON", "points": 5}
    problems = data.row_problems("osm_full", "way", way, {"tags": {"highway": "footway"}, "refs": 5, "closed": False}, None)
    assert "an open way stored as POLYGON" in problems
    relation = {"id": 3, "tags": {"type": "route"}, "g": "MULTIPOLYGON"}
    assert data.row_problems("osm_full", "relation", relation, {"tags": {"type": "route"}, "members": 4}, None) == \
        ["type=route stored as MULTIPOLYGON"]


def test_osm_full_keeps_every_key_and_other_relations_keep_their_members():
    original = {"amenity": "cafe", "created_by": "JOSM", "source": "survey"}
    assert data.tag_problems("osm_full", dict(original), original, None) == []
    assert data.tag_problems("osm_full", {"amenity": "cafe"}, original, None) == ["created_by left out", "source left out"]
    site = {"id": 4, "tags": {"type": "site"}, "g": "GEOMETRYCOLLECTION"}
    assert data.row_problems("osm_full", "relation", site, {"tags": {"type": "site"}}, None) == []
    assert data.row_problems("osm_prod", "relation", site, {"tags": {"type": "site"}}, None) == \
        ["type=site stored as GEOMETRYCOLLECTION"]
    broken = {"id": 5, "tags": {"type": "multipolygon"}, "g": "GEOMETRYCOLLECTION"}
    assert data.row_problems("osm_full", "relation", broken, {"tags": {"type": "multipolygon"}}, None) == []


def test_the_loader_version_is_the_hash_load_sh_stamps():
    import re
    import subprocess
    stack_sh = (data.LOADER.parents[1] / "e2e" / "stack.sh").read_text()
    load_sh = (data.LOADER / "load.sh").read_text()
    # the shell function of e2e/stack.sh and of load.sh, run as they are, give the version the case compares
    for text, var in ((stack_sh, "LOADER_DIR"), (load_sh, "HERE")):
        fn = re.search(r"^loader_version\(\) \{.*\}$", text, re.M).group(0)
        out = subprocess.run(["bash", "-c", fn + "; loader_version"], capture_output=True, text=True, check=True,
                             env={"PATH": "/usr/bin:/bin", var: str(data.LOADER)}).stdout.strip()
        assert out == data.loader_version()
    assert 'FILES="load.sh spot_loader.lua sql/speed.sql"' in load_sh


def test_a_comment_edit_of_the_speed_sql_keeps_the_loader_version(tmp_path, monkeypatch):
    for f in ("load.sh", "spot_loader.lua", "sql/speed.sql"):
        (tmp_path / f).parent.mkdir(exist_ok=True)
        (tmp_path / f).write_bytes((data.LOADER / f).read_bytes())
    monkeypatch.setattr(data, "LOADER", tmp_path)
    data.loader_version.cache_clear()
    before = data.loader_version()
    sql = tmp_path / "sql" / "speed.sql"
    sql.write_text("-- a new comment line\n" + sql.read_text().replace("\n--", "\n  -- edited:", 1))
    data.loader_version.cache_clear()
    assert data.loader_version() == before
    sql.write_text(sql.read_text() + "SELECT 1;\n")
    data.loader_version.cache_clear()
    assert data.loader_version() != before
    data.loader_version.cache_clear()


# -- the unit-test registry ------------------------------------------------------------------

def test_the_registry_names_a_repository_a_file_and_ids_for_every_fix():
    entries = unit.entries()
    assert len(entries) >= 150
    for entry in entries:
        assert entry["bugs"] and all(b and " " not in b for b in entry["bugs"]), entry
        assert entry["repo"] and entry["file"] and isinstance(entry["tests"], list) and entry["commits"]
    ids = {b for e in entries for b in e["bugs"]}
    assert {"QA1", "NLP1", "CAP-bug1", "FE5", "INF7", "RM-hand.17", "Scorer-same-name", "E2E-metres"} <= ids


def write_junit(path, cases):
    parts = []
    for file, name, outcome in cases:
        inner = {"fail": "<failure message='x'/>", "skip": "<skipped/>", "pass": ""}[outcome]
        parts.append(f'<testcase classname="{file}" name="{name}">{inner}</testcase>')
    path.write_text(f"<testsuites><testsuite>{''.join(parts)}</testsuite></testsuites>")


def test_a_fix_fails_when_its_own_test_fails_or_is_gone(tmp_path):
    report = tmp_path / "r.xml"
    write_junit(report, [("tests.test_lengths_qa1", "test_equals_in_metres[30 m]", "pass"),
                         ("tests.test_lengths_qa1", "test_any_value_is_not_a_length", "fail"),
                         ("tests/unit/spotQuery.test.ts", "editor > renames the object with that id", "pass"),
                         ("tests.test_mongo", "test_insert", "skip")])
    cases = unit.junit(report)
    entry = {"bugs": ["QA1"], "file": "tests/test_lengths_qa1.py", "tests": ["test_equals_in_metres"]}
    assert unit.verdict(entry, cases, True, "")[0] == "pass"
    assert unit.verdict({**entry, "tests": []}, cases, True, "")[0] == "fail"          # the whole file
    assert unit.verdict({**entry, "tests": ["test_renamed"]}, cases, True, "")[1].endswith("test gone (test_renamed)")
    # a suite that did not start is named as such, not as a test gone
    assert unit.verdict({**entry, "tests": ["test_renamed"]}, [], True, "the tests did not run (exit 1)")[1] \
        == "tests/test_lengths_qa1.py: the tests did not run (exit 1)"
    # one named test gone while another still runs: the fix lost part of its guard (review of M5)
    both = {**entry, "tests": ["test_equals_in_metres", "test_renamed"]}
    assert unit.verdict(both, cases, True, "") == ("fail", "tests/test_lengths_qa1.py: test gone (test_renamed)")
    fe5 = {"bugs": ["FE5"], "file": "tests/unit/spotQuery.test.ts", "tests": ["renames the object with that id"]}
    assert unit.verdict(fe5, cases, True, "")[0] == "pass"
    mongo = {"bugs": ["NLP31"], "file": "tests/test_mongo.py", "tests": []}
    assert unit.verdict(mongo, cases, True, "")[0] == "skip"
    assert unit.verdict(entry, [], False, "no checkout of x")[0] == "skip"
    # a file skipped as a whole at collection (a module-level importorskip) skips its named tests
    write_junit(report, [("", "tests.test_import", "skip")])
    whole = {"bugs": ["CAP-speed1"], "file": "tests/test_import.py", "tests": ["test_cap_speed_tokens"]}
    assert unit.verdict(whole, unit.junit(report), True, "")[0] == "skip"
    assert unit.verdict(entry, [], True, "exit 2")[0] == "fail"


# -- the summary ------------------------------------------------------------------------------

def test_the_summary_names_the_bug_that_came_back():
    rows = [Result("query-api-height-equals-in-metres", 4, "query API", "", ("QA1",), "fail", "heights found: [0.03]").as_dict(),
            Result("nlp-cluster-keeps-minpoints", 4, "NLP", "", ("NLP1",), "pass").as_dict(),
            Result("unit x", 4, "kid2-spot-frontend", "", ("FE5",), "skip", "no checkout of kid2-spot-frontend").as_dict()]
    text = Report("x", "offline", None, {}, {}, None, None, None, regressions=rows).offline_text()
    assert "**Came back: QA1.**" in text and "heights found" in text
    assert "1 pass, 1 fail, 1 not run here" in text and "1 × no checkout of kid2-spot-frontend" in text


def test_a_failing_e2e_case_names_the_bugs_its_kind_guards():
    assert guards({"category": "cluster"}) == ("NLP1", "CAP-bug3")
    assert guards({"category": "basic"}) == ()


def test_contract_copies_count_only_the_repositories_checked_out(tmp_path):
    from spotbench.cli import contract_copies
    from spotbench.config import BenchSettings
    (tmp_path / "kid2-spot-osm-query-api").mkdir()
    (tmp_path / "kid2-spot-frontend").mkdir()
    settings = BenchSettings(root=tmp_path, chatbot=tmp_path / "Spot-Chatbot")
    out = ("source   kid2-spot-osm-query-api      /x/app/schemas/imr.v2.json\n"
           "missing  kid2-spot-central-nlp-api    /x/nlp/app/schemas/imr.v2.json\n"
           "same     kid2-spot-benchmark          /x/e2e/schemas/imr.v2.json\n")
    assert contract_copies(out, 1, settings)[0] == "ok"
    assert contract_copies(out + "missing  kid2-spot-frontend  /x/schemas/imr.v2.json\n", 1, settings)[0] == "fail"
    assert contract_copies(out.replace("same ", "differs"), 1, settings)[0] == "fail"
    assert contract_copies("missing  kid2-spot-osm-query-api  /x\n", 1, settings)[0] == "none"


def test_the_nlp_tests_get_pandas_for_the_gold_four_word_test():
    """The NLP's four-word test reads GOLD_FILE with pandas, which its requirements lack: without it the test
    skipped itself and RM-pkg3's guard counted as run (N1 review of the one-shot plan)."""
    from pathlib import Path
    from types import SimpleNamespace
    ctx = FakeCtx()
    ctx.e2e = SimpleNamespace(root="/nowhere")
    ctx.settings = SimpleNamespace(gold=Path("/nowhere/gold.xlsx"))
    _, cmd, _, _ = unit.pytest_run(ctx, "kid2-spot-central-nlp-api", ["tests/test_prompt_examples.py"])
    assert "pandas" in [cmd[i + 1] for i, part in enumerate(cmd) if part == "--with"]
