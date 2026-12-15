"""Replay findings the prompt answers: brand spelling and the object type next to a brand, and
a relation attached to the object the words belong to."""

from __future__ import annotations

from spot_chat.prompts import get_system_prompt


def _prompt() -> str:
    return " ".join(get_system_prompt().split())


def test_an_obvious_slip_in_a_chain_name_is_fixed_and_the_object_type_kept():
    prompt = _prompt()
    assert '"Starbuks" -> "brand:Starbucks"' in prompt
    assert 'never "brand:Aral petrol station" and never "brand:Aral" alone' in prompt


def test_a_distance_goes_with_the_object_its_words_stand_next_to():
    prompt = _prompt()
    assert "relates the hostel to the terminal (0->2)" in prompt
    assert "relates the market hall (1->2)" in prompt
