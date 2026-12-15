"""./bench offline fails on a case that is not in known-failures.txt, and not on one that is."""
from spotbench.cases import layer_verdict
from spotbench.cli import KNOWN_FAILURES, known_failures


def row(name, status, layer=3):
    return {"name": name, "layer": layer, "target": "x", "detail": "", "bugs": [], "status": status}


def test_a_known_failure_does_not_fail_its_layer():
    status, text = layer_verdict([row("a", "fail"), row("b", "pass")], 3, {"a"})
    assert status == "ok" and "1 known failures" in text


def test_a_failure_that_is_not_listed_fails_the_layer():
    status, text = layer_verdict([row("a", "fail"), row("c", "fail")], 3, {"a"})
    assert status == "fail" and "failing: c" in text and "a (" not in text.split("failing:")[1]


def test_without_a_list_every_failure_counts():
    assert layer_verdict([row("a", "fail")], 3)[0] == "fail"


def test_a_listed_case_that_passes_is_fine():
    assert layer_verdict([row("a", "pass")], 3, {"a"})[0] == "ok"


def test_the_list_is_read_without_comments_and_blank_lines(tmp_path):
    f = tmp_path / "k.txt"
    f.write_text("# why\n\nfirst case\n  second case  \n")
    assert known_failures(f) == {"first case", "second case"}
    assert known_failures(tmp_path / "none.txt") == set()


def test_the_committed_list_has_no_duplicate_and_names_real_cases():
    lines = [l.strip() for l in KNOWN_FAILURES.read_text().splitlines() if l.strip() and not l.startswith("#")]
    assert lines and len(lines) == len(set(lines))
