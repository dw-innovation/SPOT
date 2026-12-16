"""The NLP reads distances by the query API's rules, checked against its test vectors.

`app/distances.py` copies the number and length rules of the query API's `parse_length`. The
query API owns the shared test vectors (`app/tests/data/length_vectors.v1.json`); this repository
keeps a byte-identical copy in `tests/data/length_vectors.v1.json`. The drift test compares the
two (skipped when the query API is not checked out next to this one and LENGTH_VECTORS_SOURCE is
not set); the other tests run every vector against the NLP's reader, and check that a distance
the NLP writes back reads as the same length.
"""

import json
import os
from pathlib import Path

import pytest

from app.distances import clean_distance, length_in_metres, read_number

ROOT = Path(__file__).resolve().parents[1]
COPY = ROOT / "tests" / "data" / "length_vectors.v1.json"
VECTORS = json.loads(COPY.read_text("utf-8"))


def test_the_copy_is_the_query_apis_vectors():
    source = os.getenv("LENGTH_VECTORS_SOURCE")
    source = Path(source) if source else (Path(__file__).resolve().parents[4] / "tests" / "legacy" / "query" / "tests" / "data"
                                          / "length_vectors.v1.json")
    if not source.exists():
        pytest.skip(f"the query API's vectors are not checked out at {source} (set LENGTH_VECTORS_SOURCE)")
    assert COPY.read_bytes() == source.read_bytes(), f"{COPY} differs from {source}: copy the query API's file"


@pytest.mark.parametrize("vector", VECTORS["lengths"], ids=lambda v: repr(v["text"]))
def test_a_length_reads_as_the_query_api_reads_it(vector):
    expected = vector["metres"]
    assert length_in_metres(vector["text"]) == (None if expected is None else pytest.approx(expected, abs=1e-9))


@pytest.mark.parametrize("vector", VECTORS["lengths"], ids=lambda v: repr(v["text"]))
def test_a_cleaned_distance_keeps_its_length(vector):
    cleaned = clean_distance(vector["text"])
    if vector["metres"] is None:
        assert cleaned == vector["text"]          # left for the query API to refuse
    else:
        assert length_in_metres(cleaned) == pytest.approx(vector["metres"], abs=1e-9)


@pytest.mark.parametrize("vector", VECTORS["numbers"], ids=lambda v: repr(v["text"]))
def test_a_number(vector):
    assert read_number(vector["text"]) == (None if vector["number"] is None else pytest.approx(vector["number"]))


@pytest.mark.parametrize("given, expected", [
    ("1,2345678 km", "1.2345678 km"),   # 1234.5678 m as written; six decimals in km gave 1234.568 m
    ("6'5\"", "6.416667 ft"),           # 1.9558 m, to the micrometre
    ("+5 m", "5 m"),
    (0.000012, "0.000012 m"),            # no exponent
])
def test_as_many_decimals_as_the_length_needs(given, expected):
    assert clean_distance(given) == expected
