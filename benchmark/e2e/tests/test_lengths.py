"""One reading of numbers: the shared vectors against this benchmark's reader (e2e/lengths.py)
and the scorer's metres().

The scorer's metres() read "1,100 m" as 1.1 m, where the query API reads 1100 m;
e2e/tests/data/length_vectors.v1.json is the query API's file (test_schema.py checks the copy).
"""

from __future__ import annotations

import json

import pytest

from e2e import lengths, schema, score

VECTORS = json.loads(schema.VECTORS_COPY.read_text("utf-8"))


@pytest.mark.parametrize("vector", VECTORS["lengths"], ids=lambda v: repr(v["text"]))
def test_a_length(vector):
    found = lengths.parse_length(vector["text"])
    assert found == (None if vector["metres"] is None else pytest.approx(vector["metres"], abs=1e-9))


@pytest.mark.parametrize("vector", VECTORS["numbers"], ids=lambda v: repr(v["text"]))
def test_a_number(vector):
    expected = None if vector["number"] is None else pytest.approx(vector["number"])
    assert lengths.read_number(vector["text"]) == expected
    assert lengths.parse_number(vector["text"]) == expected


@pytest.mark.parametrize("vector", [v for v in VECTORS["lengths"] if v["metres"] is not None],
                         ids=lambda v: repr(v["text"]))
def test_the_scorer_reads_a_distance_by_the_same_rules(vector):
    assert score.metres(vector["text"]) == pytest.approx(vector["metres"], abs=1e-9)


def test_the_scorer_reads_thousands():
    assert score.metres("1,100 m") == 1100.0      # 1.1 before
    assert score.metres(250) == 250.0
    assert score.metres("5 minutes") is None



# The gold reads values and tags by the same rules (a tag "1,000" was 1.0 in the gold's SQL).


@pytest.mark.parametrize("vector", VECTORS["tags"], ids=lambda v: repr(v["tag"]))
def test_the_gold_reads_a_tag_in_python_by_the_same_rules(vector):
    from e2e import gold
    metres, number = gold._py_metres(vector["tag"]), gold._py_number(vector["tag"])
    assert metres == (None if vector["metres"] is None else pytest.approx(vector["metres"], abs=1e-9))
    assert number == (None if vector["number"] is None else pytest.approx(vector["number"], abs=1e-9))


def _stack_db() -> bool:
    import subprocess
    try:
        out = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", "spot-lodestar-db"],
                             capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return out.stdout.strip() == "true"


@pytest.mark.skipif(not _stack_db(), reason="the local stack's PostGIS (spot-lodestar-db) is not running")
def test_the_gold_reads_a_tag_in_sql_by_the_same_rules():
    from e2e import gold
    rows = ",".join("(" + str(n) + ", " + gold._lit(v["tag"]) + ")" for n, v in enumerate(VECTORS["tags"]))
    output = gold.psql("osm_prod", gold.FUNCTIONS + "SELECT json_agg(json_build_array(n, pg_temp.metres(t), "
                       f"pg_temp.num(t)) ORDER BY n) FROM (VALUES {rows}) AS v(n, t);")
    found = json.loads(output.strip().splitlines()[-1])
    for (n, metres, number), vector in zip(found, VECTORS["tags"]):
        assert metres == (None if vector["metres"] is None else pytest.approx(vector["metres"], abs=1e-9)), vector
        assert number == (None if vector["number"] is None else pytest.approx(vector["number"], abs=1e-9)), vector
