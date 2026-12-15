"""The copy test over the conversation suite. No user turn of the suite's own cases shares NGRAM consecutive words
with a sentence of the official gold or of the e2e case sets (the suite is written, not copied from them). Four words
(the standard for prompts, notes and the example bank) is too tight for test cases: every request says 'within 200 m of
a bus stop', the product's own phrasing; six words (seven against the e2e sets, whose sentences are the same kind of request) are a copied clause."""

import json
import re
from pathlib import Path

import pytest

from e2e import conversations as cv
from e2e.cases import available_sets, set_path
from e2e.config import load_settings

# phrases every request has ("show me all the", "in the city of") and the shortest possible wordings
GENERIC = {
    "i am looking for", "i m looking for", "show me all the", "is there a", "are there any", "where can i find",
    "can you show me", "i want to see", "i would like to", "what about the", "how many are there",
}


def words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+(?:'[^\W_]+)?", text.lower())


NGRAM = 6
E2E_NGRAM = 7


def fours(text: str, n: int = NGRAM) -> set[str]:
    w = words(text)
    return {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}


def suite_turns(n: int = NGRAM) -> dict[str, set[str]]:
    return {f"{c.id}#{i}": fours(t.user, n) for c in cv.load_suite_files() for i, t in enumerate(c.turns)}


def e2e_sentences() -> list[str]:
    out = []
    for name in available_sets():
        for line in set_path(name).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            out += [row["sentence"]] if "sentence" in row else list(row.get("turns") or [])
    return out


def shared_with(sentences, mine, n: int = NGRAM):
    seen = set()
    for sentence in sentences:
        seen |= fours(sentence, n)
    return {turn: sorted((grams & seen) - GENERIC) for turn, grams in mine.items() if (grams & seen) - GENERIC}


def test_no_seven_words_from_the_e2e_sets():
    shared = shared_with(e2e_sentences(), suite_turns(E2E_NGRAM), E2E_NGRAM)
    assert shared == {}


def test_no_six_words_from_the_official_gold():
    pd = pytest.importorskip("pandas")
    settings = load_settings()
    import os
    gold = Path(os.getenv("BENCH_GOLD", settings.root.parent / "Spot-Chatbot" / "data" / "goldstandard_testing_dataset.xlsx"))
    if not gold.exists():
        pytest.skip("the gold standard file is not present")
    sheet = os.getenv("BENCH_GOLD_SHEET", "descriptor_updates_13052026")
    frame = pd.read_excel(gold, sheet_name=sheet)
    column = next(c for c in frame.columns if "sentence" in c.lower())
    assert shared_with(frame[column].astype(str), suite_turns()) == {}


def test_the_test_catches_a_copied_sentence():
    mine = {"x#0": fours("a bakery within 200 m of the tram stop in Basel")}
    assert shared_with(["Find a bakery within 200 m of the tram stop"], mine) != {}
    assert shared_with(["Find a bakery within 200 m of a tram stop"], {"y#0": fours("pharmacies near the station")}) == {}
