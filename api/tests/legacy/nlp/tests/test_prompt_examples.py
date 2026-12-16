"""The prompt's examples are not taken from the gold standards (a rule the project
set itself).

Examples copied from the official benchmark's gold sentences flatter its score (in the chat they
were worth about 1.7 points of perfect match, all on the held-out part). The first test runs
everywhere and keeps out the phrases that once came from the gold; the second compares the whole
prompt with the gold sentences when the gold file is given (`GOLD_FILE`, the official benchmark's
.xlsx, sheet `GOLD_SHEET`, default `descriptor_updates_13052026`; not in this repository); the
third does the same for the end-to-end benchmark's cases when `E2E_CASES` names its
`cases.jsonl`.
"""

import json
import os
import re
from pathlib import Path

import pytest

API = Path(__file__).resolve().parents[4]
ROOT = API / "data" / "nlp"   # the prompt and the schema (the old service's folder held them beside app/)
PROMPT = (ROOT / "data" / "prompt.txt").read_text(encoding="utf-8")

# Phrases of gold sentences that the prompt held until November 2026.
FROM_THE_GOLD = [
    "Swizerland", "Paraiba", "Comros", "Texas, New Mexico", "Plovdiv", "בוואריה", "อำเภอพระพุทธบาท",
    "theme park drop tower", "street bench", "municipal recycling center", "canal kilometer post",
    "outside handball court", "wheelchair parking access zone", "frozen yoghurt", "quaker friends",
    "pathology doctor", "family services center", "tourist shop", "Cerska", "Fazenda Tamara",
    "Quellweg", "ethiopian coffee bar", "seafood restaurant", "cement transit shelter",
    "metal wall painting", "green common", "wooden shrine", "pale-yellow wall", "eight pubs",
    "3 eateries all within 500 meters", "water taxi", "war memorials", "0.25 mi", "brethren",
    "Esso", "Tintas Renner", "Master Farma", "Fazenda Grill", "atouille", "begins with Ce",
    "beer garden", "waterside terminal", "outpatient care center", "La Bégude-de-Mazenc",
    "storage rental", "second hand shop", "aqueduct", "Nouvelle-Aquitaine", "driving school",
    "taxi stand", "climbing wall", "Groningen", "Hidalgo", "City of London", "McDonald's", "H&M",
    "wendy's", "Burger King",
]

# Four-word runs the prompt may share with gold sentences: SPOT's own vocabulary (property keys,
# spatial terms), not examples.
GENERIC = {"lanes in each direction", "in close distance to", "in the vicinity of"}   # a spatial term

# Sentences of the end-to-end gold (kid2-spot-benchmark e2e/gold/cases.jsonl) the prompt once held.
FROM_THE_E2E_GOLD = ["аптеки", "кафулиња", "Тинекс", "hotels within a 10 minute walk"]


def _words(text):
    return re.findall(r"[^\W_]+(?:'[^\W_]+)?", text.lower())


def _four_word_runs(text):
    words = _words(text)
    return {" ".join(words[i:i + 4]) for i in range(len(words) - 3)}


def test_no_phrase_from_the_gold():
    text = PROMPT.lower()
    assert [p for p in FROM_THE_GOLD + FROM_THE_E2E_GOLD if p.lower() in text] == []


def test_no_four_words_from_a_gold_sentence():
    path = os.environ.get("GOLD_FILE")
    if not path or not Path(path).exists():
        pytest.skip("GOLD_FILE (the official benchmark's gold .xlsx) not set")
    pd = pytest.importorskip("pandas")
    gold = pd.read_excel(path, sheet_name=os.environ.get("GOLD_SHEET", "descriptor_updates_13052026"))
    column = next(c for c in gold.columns if "sentence" in c.lower())
    prompt = _four_word_runs(PROMPT)
    shared = set()
    for sentence in gold[column].astype(str):
        shared |= _four_word_runs(sentence) & prompt
    assert sorted(shared - GENERIC) == []


# Plain wording the prompt may share with the end-to-end cases (short sentences in plain words).
E2E_GENERIC = {"close to each other", "next to each other", "at most 5 m", "minute walk of the",
               "in the vicinity of"}


def test_no_four_words_from_an_end_to_end_case():
    path = os.environ.get("E2E_CASES")
    if not path or not Path(path).exists():
        pytest.skip("E2E_CASES (kid2-spot-benchmark e2e/gold/cases.jsonl) not set")
    prompt = _four_word_runs(PROMPT)
    shared = set()
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        case = json.loads(line)
        sentences = [case["sentence"]] if "sentence" in case else [
            t if isinstance(t, str) else t.get("user", t.get("message", "")) for t in case.get("turns", [])]
        for sentence in sentences:
            shared |= _four_word_runs(sentence) & prompt
    assert sorted(shared - E2E_GENERIC) == []
