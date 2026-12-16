"""Reading the model's answer: app/yaml_parser.py, with invented answers."""

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from yaml_parser import ModelOutputError, parse_model_output, validate_and_fix_yaml  # noqa: E402

ANSWER = """area:
  type: area
  value: Bonn
entities:
  - id: 0
    type: nwr
    name: cafe
    properties:
      - name: opening hours
        operator: '~'
        value: 24:7
  - id: 1
    type: cluster
    name: bench
    minPoints: 3
    maxDistance: 50 m
relations:
  - source: 0
    target: 1
    type: distance
    value: 50 m
    spatial_term: on
"""


def prop(result, entity=0, index=0):
    return result["entities"][entity]["properties"][index]


# no YAML 1.1 type guessing

@pytest.mark.parametrize("written, read", [("on", "on"), ("On", "On"), ("NO", "NO"), ("yes", "yes"),
                                           ("010", "010"), ("24:7", "24:7"), ("1e3", "1e3"),
                                           ("3.10", "3.10"), ("2026-11-27", "2026-11-27")])
def test_values_stay_as_written(written, read):
    text = ANSWER.replace("value: 24:7", f"value: {written}")
    assert prop(parse_model_output(text))["value"] == read


def test_spatial_term_on_stays_a_word():
    assert parse_model_output(ANSWER)["relations"][0]["spatial_term"] == "on"


def test_the_imrs_numbers_are_numbers():
    result = parse_model_output(ANSWER)
    assert [e["id"] for e in result["entities"]] == [0, 1]
    assert result["entities"][1]["minPoints"] == 3
    assert (result["relations"][0]["source"], result["relations"][0]["target"]) == (0, 1)
    assert result["entities"][1]["maxDistance"] == "50 m"


def test_an_unquoted_tilde_is_the_operator():
    text = ANSWER.replace("operator: '~'", "operator: ~")
    assert prop(parse_model_output(text))["operator"] == "~"


def test_null_and_empty_are_none():
    text = ANSWER.replace("value: 24:7", "value: null")
    assert prop(parse_model_output(text))["value"] is None
    text = ANSWER.replace("value: 24:7", "value:")
    assert prop(parse_model_output(text))["value"] is None


# one repair, no recursion, fences and JSON

def test_code_fences_and_end_token_are_removed():
    for text in (f"```yaml\n{ANSWER}```", f"```\n{ANSWER}\n```\n", f"{ANSWER}</s>", f"yaml\n{ANSWER}",
                 f"Here is the YAML:\n\n{ANSWER}"):
        assert parse_model_output(text)["area"]["value"] == "Bonn"


@pytest.mark.parametrize("value", ["Café: Bar", "Bar # 1", "&Co", "@home", "100% Bio", "*star*", "it's",
                                   "Tom's: Grill #2"])
def test_values_with_yaml_signs_are_kept_whole(value):
    text = ANSWER.replace("value: 24:7", f"value: {value}")
    assert prop(parse_model_output(text))["value"] == value


def test_a_name_with_a_colon_is_kept_whole():
    text = ANSWER.replace("name: cafe", "name: cafe: bistro")
    assert parse_model_output(text)["entities"][0]["name"] == "cafe: bistro"


def test_a_json_answer_is_read():
    text = '```json\n{"area": {"type": "bbox"}, "entities": [{"id": 0, "type": "nwr", "name": "bar"}]}\n```'
    assert parse_model_output(text) == {"area": {"type": "bbox"}, "entities": [{"id": 0, "type": "nwr", "name": "bar"}]}


@pytest.mark.parametrize("text", ["", "   ", None, "just some words", "- a\n- b", "{not json",
                                  "area:\n  type: [bbox\nentities: {"])
def test_unreadable_answers_raise_with_a_reason(text):
    started = time.monotonic()
    with pytest.raises(ModelOutputError):
        parse_model_output(text)
    assert time.monotonic() - started < 1  # the old repair recursed about 970 times


def test_the_old_name_still_works():
    assert validate_and_fix_yaml(ANSWER) == parse_model_output(ANSWER)


def test_an_unquoted_comparison_operator_is_kept():
    text = ANSWER.replace("operator: '~'", "operator: >")
    assert prop(parse_model_output(text))["operator"] == ">"


def test_control_characters_are_removed():
    # seen on the official benchmark: an answer ending in a NUL character
    assert parse_model_output(ANSWER + "\x00")["area"]["value"] == "Bonn"
    assert parse_model_output(ANSWER.replace("Bonn", "Bo\x07nn"))["area"]["value"] == "Bonn"


def test_a_null_operator_is_no_operator():
    # read as the text "null" it reached the IMR as an operator and failed the final check
    for written in ("null", "Null", "''"):
        text = ANSWER.replace("operator: '~'", f"operator: {written}")
        assert prop(parse_model_output(text))["operator"] is None


# parser edge cases

@pytest.mark.parametrize("written, read", [("5  # metres", "5"), ("5\t# metres", "5"), ("5 # metres", "5"),
                                           ("1,5 km # about", "1,5 km"), ("'Bar'  # a name", "Bar"),
                                           ('"Bar # 1"  # a name', "Bar # 1"), ("Bar # 1", "Bar # 1"),
                                           ("Bar  # 1", "Bar")])
def test_a_comment_after_a_value_is_left_out(written, read):
    text = ANSWER.replace("value: 24:7", f"value: {written}")
    assert prop(parse_model_output(text))["value"] == read


def test_a_comment_after_an_operator_or_name_is_left_out():
    text = ANSWER.replace("operator: '~'", "operator: > # greater").replace("name: cafe", "name: cafe  # coffee")
    result = parse_model_output(text)
    assert prop(result)["operator"] == ">" and result["entities"][0]["name"] == "cafe"


@pytest.mark.parametrize("written, read", [("'Ben & Jerry's'", "Ben & Jerry's"), ("'Ben & Jerry''s'", "Ben & Jerry's"),
                                           ('"The "Best" Bar"', 'The "Best" Bar'), ("'it''s'  # x", "it's")])
def test_a_quote_inside_a_quoted_value_reads(written, read):
    text = ANSWER.replace("name: cafe", f"name: {written}")
    assert parse_model_output(text)["entities"][0]["name"] == read


def test_an_unquoted_tilde_elsewhere_is_null():
    text = ANSWER.replace("value: 24:7", "value: ~").replace("minPoints: 3", "minPoints: ~")
    result = parse_model_output(text)
    assert prop(result)["value"] is None and result["entities"][1]["minPoints"] is None
    assert prop(result)["operator"] == "~"


def test_a_quoted_tilde_stays_text():
    text = ANSWER.replace("value: 24:7", "value: '~'")
    assert prop(parse_model_output(text))["value"] == "~"
