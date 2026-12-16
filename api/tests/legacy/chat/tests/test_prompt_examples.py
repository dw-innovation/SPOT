"""The prompt's examples are not taken from the gold standard (RM pkg3).

Examples copied from the gold sentences flatter the official benchmark. The first test runs
everywhere and keeps out the phrases that once came from the gold; the second compares the
whole prompt with the gold sentences when the (git-ignored) gold file is there.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from spot_chat.prompts import get_system_prompt
from spot_chat.tools import tool_specs

GOLD = Path(__file__).resolve().parents[1] / "data" / "goldstandard_testing_dataset.xlsx"
GOLD_SHEET = "descriptor_updates_13052026"

# Phrases of gold sentences that the prompt held until November 2026.
FROM_THE_GOLD = [
    "lockable bike parking", "irish bar", "pv farm", "japanese teahouse", "war memorials",
    "eight pubs", "fifty-two thousand", "ملك الفلافل", "伊鲁埃洛斯", "Evangelischer Kindergarten",
    "Perugia", "Berlin Wedding", "Esso", "nepalese", "lift gate", "public toilet", "wi-fi zone",
    "within 900 m", "all within 500 meters", "three benches", "2 diners", "0.25 mi", "50.50 m",
    "a fountain in a park", "on the grounds of", "the city center of", "H&M", "McDonald's",
    "two hundred yards",
]

# Four-word runs the prompt may share with gold sentences: plain wording and SPOT's own
# vocabulary (spatial terms, property names), not examples.
GENERIC = {
    "that are at least", "a train station in", "in close distance to", "running through a cutting",
    "whose name starts with", "with more than two", "lanes in each direction", "m from each other",
    "1 2 km away",
}


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+(?:'[^\W_]+)?", text.lower())


def _model_text() -> str:
    return get_system_prompt() + json.dumps(tool_specs(), ensure_ascii=False)


def test_no_phrase_from_the_gold():
    text = _model_text().lower()
    assert [p for p in FROM_THE_GOLD if p.lower() in text] == []


@pytest.mark.skipif(not GOLD.exists(), reason="gold standard file not present")
def test_no_four_words_from_a_gold_sentence():
    pd = pytest.importorskip("pandas")
    gold = pd.read_excel(GOLD, sheet_name=GOLD_SHEET)
    column = next(c for c in gold.columns if "sentence" in c.lower())
    words = _words(_model_text())
    prompt = {" ".join(words[i:i + 4]) for i in range(len(words) - 3)}
    shared = set()
    for sentence in gold[column].astype(str):
        sentence_words = _words(sentence)
        shared |= {" ".join(sentence_words[i:i + 4]) for i in range(len(sentence_words) - 3)} & prompt
    assert sorted(shared - GENERIC) == []
