"""Retrieved worked examples (SPOT_EXAMPLES).

fixed keeps the system prompt and every user turn byte for byte as before; both (the default since the A/B,
also for an empty or unknown value) adds the 3 to 5 most similar examples of the bank to the note of the user
turn. The bank's calls are checked with the real tools, and its words are kept apart from the gold (the copy test; the benchmark checks the e2e cases and the suite).
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from spot_chat import prompts
from spot_chat.descriptors import get_descriptors
from spot_chat.examples import (DEFAULTS_EMPTY, DEFAULTS_QUERY, MAX_SHOWN, MIN_SHOWN, bank_texts, examples_hint,
                                load_bank, retrieve)
from spot_chat.query import empty_query, is_empty
from spot_chat.tools import execute_tool

GOLD = Path(__file__).resolve().parents[1] / "data" / "goldstandard_testing_dataset.xlsx"
# the system prompt at 62813c5
BEFORE_BYTES, BEFORE_SHA = 34028, "8d64247a7dd831fef77e583a72a218d91791492c001ad59620c862994913c23b"
CAFE = {"area": {"type": "area", "value": "Bonn"}, "entities": [{"id": 0, "name": "cafe", "type": "nwr"}],
        "relations": []}
MESSAGES = ["bars within 200 m of a cinema in Mainz", "pharmacies in Скопје", "Apotheken nahe dem Bahnhof in Bonn",
            "what is the capital of peru", "hello", "", "make it 300 m", "now hotels in Trier", "remove the cafe"]


@pytest.fixture
def mode(monkeypatch):
    def set_mode(value):
        if value is None:
            monkeypatch.delenv("SPOT_EXAMPLES", raising=False)
        else:
            monkeypatch.setenv("SPOT_EXAMPLES", value)
    yield set_mode


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


@pytest.mark.parametrize("value", ["fixed", "FIXED "])
def test_fixed_keeps_the_model_input_as_before(mode, value):
    mode(value)
    prompt = prompts.get_system_prompt()
    assert (len(prompt.encode()), _sha(prompt)) == (BEFORE_BYTES, BEFORE_SHA)
    for message in MESSAGES:
        for query in (empty_query(), CAFE):
            assert "Worked examples" not in prompts.user_turn(message, query)


@pytest.mark.parametrize("value", ["both", None, "", "nonsense"])
def test_both_is_the_default_and_keeps_the_fixed_examples_and_adds_the_retrieved(mode, value):
    mode(value)
    prompt = prompts.get_system_prompt()
    assert (len(prompt.encode()), _sha(prompt)) == (BEFORE_BYTES, BEFORE_SHA)
    assert "Worked examples" in prompts.user_turn("make it 300 m", CAFE)


@pytest.mark.parametrize("message", MESSAGES)
@pytest.mark.parametrize("query", [None, CAFE])
def test_three_to_five_examples_and_none_that_starts_from_a_query_when_there_is_none(message, query):
    shown = retrieve(message, query)
    assert MIN_SHOWN <= len(shown) <= MAX_SHOWN
    assert len({example.id for example in shown}) == len(shown)
    if query is None:
        assert all(example.query is None for example in shown)
    assert shown == retrieve(message, query)          # the same every time


def test_similar_wording_is_found():
    assert retrieve("make it 300 m", CAFE)[0].id in ("edit-distance", "edit-property-value")
    assert any(e.id == "lang-german-new" for e in retrieve("Spielplätze nahe dem Rathaus in Bonn", None))
    assert any(e.id == "new-non-latin-area" for e in retrieve("cafes in 東京", None))
    assert any(e.id.startswith("switch-") for e in retrieve("ok now bakeries in Siegburg", CAFE))
    assert any(e.id == "decline-off-topic" for e in retrieve("write a poem about the sea", None))


def test_with_no_word_in_common_the_defaults_of_the_right_kind():
    assert [e.id for e in retrieve("zzz qqq", None)] == list(DEFAULTS_EMPTY)
    assert [e.id for e in retrieve("zzz qqq", CAFE)] == list(DEFAULTS_QUERY)


def test_fixed_gives_no_note(mode):
    mode("fixed")
    assert examples_hint("make it 300 m", CAFE) == ""


def test_the_bank_ids_are_unique_and_the_bank_has_every_kind():
    bank = load_bank()
    assert len({e.id for e in bank}) == len(bank) >= 50
    called = {name for e in bank for name, _ in e.calls}
    assert {"new_query", "set_area", "add_entities", "update_entity", "remove_entities", "add_properties",
            "update_property", "remove_properties", "add_relations", "update_relation", "decline",
            "report_limitations"} <= called
    assert any(not e.calls for e in bank)


@pytest.mark.parametrize("example", load_bank(), ids=lambda e: e.id)
def test_every_call_of_the_bank_runs_with_the_real_tools(example):
    query = empty_query()
    if example.query:                                  # the query before the turn is a valid query itself
        query, result = execute_tool(query, "new_query", dict(example.query))
        assert result.ok and not is_empty(query), f"{example.id}: {result.message}"
    descriptors = get_descriptors()
    for name, args in example.calls:
        query, result = execute_tool(query, name, dict(args), example.user)
        assert result.ok, f"{example.id}: {name}: {result.message}"
        assert not result.notes, f"{example.id}: {name}: {result.notes}"
    for entity in query.get("entities") or []:
        name = entity["name"]
        assert name.startswith("brand:") or descriptors is None or descriptors.knows_entity(name), name


def test_the_bank_shares_no_phrase_that_once_came_from_the_gold():
    from tests.test_prompt_examples import FROM_THE_GOLD
    text = " ".join(t for _, t in bank_texts()).lower()
    assert [p for p in FROM_THE_GOLD if p.lower() in text] == []


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+(?:'[^\W_]+)?", text.lower())


@pytest.mark.skipif(not GOLD.exists(), reason="gold standard file not present")
def test_no_four_words_of_the_bank_from_a_gold_sentence():
    pd = pytest.importorskip("pandas")
    gold = pd.read_excel(GOLD, sheet_name="descriptor_updates_13052026")
    column = next(c for c in gold.columns if "sentence" in c.lower())
    runs = set()
    for sentence in gold[column].astype(str):
        w = _words(sentence)
        runs |= {" ".join(w[i:i + 4]) for i in range(len(w) - 3)}
    shared = {}
    for ident, text in bank_texts():
        w = _words(text)
        hit = {" ".join(w[i:i + 4]) for i in range(len(w) - 3)} & runs
        if hit:
            shared[ident] = sorted(hit)
    assert shared == {}
