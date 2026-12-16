"""The system prompt (data/prompt.txt) against its own rules.

The examples teach the model more than the rules do, so every example is read with the NLP's own
parser and checked against the sentence it answers. No service is called.
"""

import re
import sys
from pathlib import Path

import pytest

API = Path(__file__).resolve().parents[4]
ROOT = API / "data" / "nlp"   # the prompt and the schema (the old service's folder held them beside app/)
sys.path.insert(0, str(ROOT / "app"))
from yaml_parser import parse_model_output  # noqa: E402

PROMPT = (ROOT / "data" / "prompt.txt").read_text(encoding="utf-8")
EXAMPLE = re.compile(r"EXAMPLE (\d+):\s*\n\s*SENTENCE: (.+?)\n\s*OUTPUT:\n(.*?)(?=\n\s*EXAMPLE \d+:|\n\s*Now extract)",
                     re.DOTALL)


def examples():
    found = [(int(n), sentence.strip(), parse_model_output(output)) for n, sentence, output in EXAMPLE.findall(PROMPT)]
    assert len(found) >= 11
    return found


def test_every_example_reads():
    for number, sentence, output in examples():
        assert output["area"]["type"] in ("area", "bbox"), number
        assert isinstance(output.get("entities"), list), number


# the sentence is sent in the user message; the prompt had an unfilled placeholder and
# rules that contradict each other.

def test_no_unfilled_placeholder():
    assert "<INPUT_SENTENCE>" not in PROMPT
    assert "SENTENCE above" not in PROMPT
    assert "user message" in PROMPT


def test_outdoor_seating_is_a_property_not_a_name():
    # The names list said "outdoor seating" (NOT "seating area") is a name, the property list
    # that it is a boolean property.
    assert '"outdoor seating" (NOT' not in PROMPT
    assert '- boolean features: "outdoor seating",' in PROMPT


def test_material_rule_matches_its_example():
    # A shelter → building material, but the rule said "not building material unless it's a
    # building".
    assert "brick bus shelter\" → name: \"bus shelter\", property: building material" in PROMPT
    assert "unless it's a building" not in PROMPT


# the "standard keys" the prompt lists are descriptors the tag index knows. 31 of the 67
# were not, so a property under such a key matched whatever the tag search found nearest.

REMOVED_KEYS = {"width", "capacity", "seats", "drive-through", "takeaway", "delivery", "covered", "lit",
                "heated", "air conditioning", "wheelchair accessible", "tactile paving", "organic",
                "gluten-free", "speed limit", "one-way", "paved", "unpaved", "lockable", "surveillance",
                "gated", "in a cutting", "through a cutting", "fee", "free", "24 hours", "seasonal",
                "smoking", "non-smoking", "dog-friendly", "family-friendly"}


def standard_keys():
    block = PROMPT[PROMPT.index("      Identity:"):PROMPT.index("If none of the standard keys")]
    return re.findall(r'"([^"]+)"', block)


def test_no_key_the_tag_index_lacks():
    keys = standard_keys()
    assert len(keys) >= 30
    assert not REMOVED_KEYS & set(keys)


def tag_index_descriptors():
    """Descriptors of the tag index file named by TAG_INDEX_FILE (JSONL with `key` and
    `descriptors`, as the tag search indexes it), else None."""
    import json
    import os
    path = os.environ.get("TAG_INDEX_FILE")
    if not path or not Path(path).exists():
        return None
    names = set()
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            names.add(str(row.get("key", "")).strip().lower())
            names.update(str(d).strip().lower() for d in row.get("descriptors") or [])
    return names


def test_every_key_is_in_the_tag_index():
    names = tag_index_descriptors()
    if names is None:
        pytest.skip("TAG_INDEX_FILE not set")
    assert [key for key in standard_keys() if key.lower() not in names] == []


# numbers compare with "=" (the prompt said "~" for exact heights), and the four operators.

def test_numbers_use_equals_and_the_four_operators():
    assert 'use "~" for exact values' not in PROMPT
    assert 'use "=" for exact values (never "~")' in PROMPT
    assert "10 floors or more\" → > 9" in PROMPT
    assert '"at most 5 m" is "< 5 m"' in PROMPT  # a measure does not move by one
    numeric = re.compile(r"^\d+(\.\d+)?(\s*[a-z]+)?$")
    for number, sentence, output in examples():
        for entity in output["entities"]:
            for prop in entity.get("properties") or []:
                if prop["name"] in ("house number", "building number"):
                    continue
                if numeric.match(str(prop.get("value", ""))):
                    assert prop.get("operator") in ("=", ">", "<"), (number, prop)


# rules for vague counts, "or", negation, other languages and what cannot be searched.

def test_vague_counts_have_a_number():
    assert '"a few" / "several" = 3' in PROMPT
    assert '"a couple of" / "a pair of" = 2' in PROMPT


def test_rules_for_or_negation_and_other_scripts():
    assert 'Alternatives with "or"' in PROMPT
    assert "NEVER turn it into a positive filter" in PROMPT
    assert "not more than 300 m" in PROMPT  # a limit is not a negation
    assert "Never translate or transliterate a name" in PROMPT


def test_a_request_map_data_cannot_answer_has_no_entities():
    assert "WHAT CANNOT BE SEARCHED" in PROMPT
    refusals = [(n, s, o) for n, s, o in examples() if o["entities"] == []]
    assert refusals, "an example of a request that cannot be searched"
    for number, sentence, output in refusals:
        assert "minute walk" in sentence and not output.get("relations")


# examples that taught wrong output ("near" as 300 m and as 100 m, an invented building
# number, a renamed object, "10 or more" as > 10, "named X" as a brand name).

PARAPHRASES = {"very near": "very close"}  # example 1: "very close by"


def distance_table():
    table = {}
    for metres, terms in re.findall(r"^- (\d+) m: (.+)$", PROMPT, re.MULTILINE):
        for term in re.findall(r'"([^"]+)"', terms):
            table[term] = f"{metres} m"
    return table


def numbers_in(text):
    return {float(n.replace(",", "")) for n in re.findall(r"\d+(?:[.,]\d+)?", text)}


def test_distances_follow_the_table_or_the_sentence():
    table = distance_table()
    for number, sentence, output in examples():
        lowered = sentence.lower()
        for rel in output.get("relations") or []:
            if rel["type"] != "distance":
                continue
            term = rel.get("spatial_term")
            if term:
                assert term in lowered or PARAPHRASES.get(term, "\0") in lowered, (number, term)
                assert rel["value"] == table[term], (number, term, rel["value"])
            else:
                assert numbers_in(rel["value"]) <= numbers_in(sentence), (number, rel)


def test_entity_names_come_from_the_sentence():
    for number, sentence, output in examples():
        for entity in output["entities"]:
            name = entity["name"].removeprefix("brand:").lower()
            assert name in sentence.lower(), (number, name)


def test_property_values_come_from_the_sentence():
    for number, sentence, output in examples():
        lowered = sentence.lower()
        for entity in output["entities"]:
            for prop in entity.get("properties") or []:
                value = str(prop.get("value") or "")
                if not value:
                    continue
                found = numbers_in(value)
                if found:
                    sentence_numbers = numbers_in(sentence)
                    if "or more" in lowered or "at least" in lowered:
                        sentence_numbers |= {n - 1 for n in sentence_numbers}
                        assert found <= sentence_numbers and prop["operator"] == ">", (number, prop)
                        assert found.isdisjoint(numbers_in(sentence)), (number, prop)  # not > N
                    assert found <= sentence_numbers, (number, prop)
                else:
                    assert value.lower() in lowered, (number, prop)


def test_named_means_the_name_property():
    for number, sentence, output in examples():
        named = re.search(r"\b(?:named|called) ([A-Z][\w' ]+?)(?= next| near| in |,|$)", sentence)
        if not named:
            continue
        props = [p for e in output["entities"] for p in e.get("properties") or []]
        assert {"name": "name", "operator": "~", "value": named.group(1)} in props, number
