"""e2e/speed.py: the figures and the id comparison (invented rows, no stack)."""

import json

from e2e import speed


def row(case, seconds, ids, status=200, run=1):
    return {"id": case, "category": "basic", "run": run, "status": status, "seconds": seconds,
            "error": None if status == 200 else "queryTimeout", "ids": ids if status == 200 else None}


def test_a_set_is_equal_with_the_same_ids_or_when_both_are_cut():
    assert speed.same_ids({"a": ["node/1", "node/2"]}, {"a": ["node/1", "node/2"]})
    assert not speed.same_ids({"a": ["node/1"]}, {"a": ["node/2"]})
    assert not speed.same_ids({"a": ["node/1"]}, {"a": []})
    # which 500 come back from a cut set is arbitrary: only the count is compared
    cut_a = {"a": [f"node/{i}" for i in range(500)]}
    cut_b = {"a": [f"node/{i}" for i in range(1000, 1500)]}
    assert speed.same_ids(cut_a, cut_b)
    assert not speed.same_ids(cut_a, {"a": cut_b["a"][:499]})


def test_median_p95_and_timeouts_count_a_timeout_as_twenty_seconds():
    rows = [row(f"c{i}", 0.1, {"a": []}) for i in range(19)] + [row("slow", 0, None, status=504)]
    cases = speed.per_case(rows)
    assert cases["slow"]["seconds"] == 20.0 and cases["slow"]["timeout"]
    line = speed.summary_line("x", rows)
    assert "median 0.100 s" in line and "p95 0.10 s" in line and "timeouts 1" in line


def test_compare_reports_fixed_new_and_differing_cases(tmp_path, capsys):
    from e2e.config import Settings

    settings = Settings(work=tmp_path)
    before = [row("a", 1.0, {"s": ["node/1"]}), row("b", 0, None, status=504), row("c", 0.2, {"s": ["node/1"]}),
              row("d", 0.3, {"s": ["node/1"]})]
    after = [row("a", 0.1, {"s": ["node/1"]}), row("b", 0.5, {"s": ["node/2"]}), row("c", 0, None, status=504),
             row("d", 0.2, {"s": ["node/9"]})]
    for name, rows in (("before", before), ("after", after)):
        path = speed.run_path(settings, name, "city")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(r) for r in rows))
    assert speed.compare(settings, "before", "after", "city") == 1   # a new timeout and a changed set
    out = capsys.readouterr().out
    assert "fixed 1 ['b']" in out and "new 1 ['c']" in out and "ids differ in 1 ['d']" in out
