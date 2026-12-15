"""One reading of numbers and lengths, in the code and in the SQL that reads tags.

`tests/data/length_vectors.v1.json` holds the shared test vectors: the query API owns them, and
the NLP, the frontend and the end-to-end benchmark keep byte-identical copies that run every
vector against their own reader. Here they run against `parse_length`, `parse_number` and the
SQL that reads a tag (`length_tag_sql`, `number_tag_sql`). A tag "1,000" used to read as 1.0
while a value "1,000" read as 1000; both read as 1000 now.
"""

import json
from pathlib import Path

import pytest

from lib.ctes.construct_where_clause import length_tag_sql, number_tag_sql
from lib.errors import SpotQueryError
from lib.utils import _read_number, parse_length, parse_number

VECTORS = json.loads((Path(__file__).parent / "data" / "length_vectors.v1.json").read_text("utf-8"))


def test_the_vectors_are_well_formed():
    assert VECTORS["version"] == 1
    assert all(set(v) <= {"text", "metres", "reason"} and "metres" in v for v in VECTORS["lengths"])
    assert all(v["reason"] for v in VECTORS["lengths"] if v["metres"] is None)
    assert all(set(v) == {"text", "number"} for v in VECTORS["numbers"])
    assert all(set(v) == {"tag", "metres", "number"} for v in VECTORS["tags"])
    texts = [v["text"] for v in VECTORS["lengths"]]
    assert len(texts) == len(set(texts))


@pytest.mark.parametrize("vector", VECTORS["lengths"], ids=lambda v: repr(v["text"]))
def test_a_length(vector):
    if vector["metres"] is None:
        with pytest.raises(SpotQueryError):
            parse_length(vector["text"])
    else:
        assert parse_length(vector["text"]) == pytest.approx(vector["metres"], abs=1e-9)


@pytest.mark.parametrize("vector", VECTORS["numbers"], ids=lambda v: repr(v["text"]))
def test_a_number(vector):
    assert _read_number(vector["text"]) == (None if vector["number"] is None else pytest.approx(vector["number"]))
    if vector["number"] is None:
        with pytest.raises(SpotQueryError):
            parse_number(vector["text"])
    else:
        assert parse_number(vector["text"]) == pytest.approx(vector["number"])


@pytest.mark.parametrize("vector", VECTORS["tags"], ids=lambda v: repr(v["tag"]))
def test_a_tag_in_sql(evaluate_tag_condition, vector):
    metres = evaluate_tag_condition(length_tag_sql("name"), vector["tag"])
    number = evaluate_tag_condition(number_tag_sql("name"), vector["tag"])
    assert metres == (None if vector["metres"] is None else pytest.approx(vector["metres"], abs=1e-9))
    assert number == (None if vector["number"] is None else pytest.approx(vector["number"], abs=1e-9))


@pytest.mark.parametrize("vector", [v for v in VECTORS["numbers"] if v["number"] is not None],
                         ids=lambda v: repr(v["text"]))
def test_a_tag_reads_like_a_value(evaluate_tag_condition, vector):
    """Every number a value reads is read the same from a tag, as a length and as a number."""
    assert evaluate_tag_condition(number_tag_sql("name"), vector["text"]) == pytest.approx(vector["number"])
    assert evaluate_tag_condition(length_tag_sql("name"), vector["text"]) == pytest.approx(vector["number"])
