"""The chat's bank of worked examples (SPOT_EXAMPLES=both, the default) holds invented
turns only. No bank message or reply shares a run of 4 words with a sentence of the e2e case sets, nor a run of 6 words with a
user turn of the conversation suite (its own cases and the reused dialogues, replay cases and e2e dialogues); the
chat's own test checks the official gold. And the local stack's chat takes the setting from the shell that starts it
(`SPOT_EXAMPLES=fixed ./bench stack up` for the chat as before the bank of examples)."""

from pathlib import Path

import pytest

from e2e import conversations as cv
from e2e.config import load_settings
from e2e.tests.test_conversations_four_words import e2e_sentences, fours
from e2e.tests.test_deploy_compose import service_block

ROOT = Path(__file__).resolve().parents[2]


def test_the_stack_chat_takes_the_examples_setting_from_the_shell():
    block = service_block((ROOT / "e2e" / "compose.lodestar.yml").read_text(encoding="utf-8"), "chat")
    assert "SPOT_EXAMPLES: ${SPOT_EXAMPLES:-}" in block


def _bank():
    cv.chat_modules()
    try:
        from spot_api.chat.examples import bank_texts
    except ImportError:
        pytest.skip("the chat's checkout has no example bank")
    return bank_texts()


def _shared(sentences, n):
    seen = set()
    for sentence in sentences:
        seen |= fours(sentence, n)
    return {ident: sorted(fours(text, n) & seen) for ident, text in _bank() if fours(text, n) & seen}


def test_no_four_words_of_the_bank_from_the_e2e_sets():
    assert _shared(e2e_sentences(), 4) == {}


def test_no_six_words_of_the_bank_from_the_suite():
    cases, _ = cv.load_all(load_settings())
    turns = [turn.user for case in cases for turn in case.turns]
    assert len(turns) > 500
    assert _shared(turns, 6) == {}
