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

