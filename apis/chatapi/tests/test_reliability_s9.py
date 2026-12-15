"""The message "show me <Objects>" written with a capital letter is a search, not a place
(invented messages)."""

import pytest

from spot_chat.focus import focus_place, place_candidate


@pytest.mark.parametrize("message", ["show me Bars", "Show me Italian restaurants", "Show me Pharmacies",
                                     "show me Hotels on the map", "Show me Bakeries please"])
def test_show_me_objects_with_a_capital_letter_is_a_search(message):
    assert focus_place(message) is None
    assert place_candidate(message, True) is None


@pytest.mark.parametrize("message, place", [("Show me Paris", "Paris"), ("show me Central Park", "Central Park"),
                                            ("show me Siegburg on the map", "Siegburg"),
                                            ("Show me the Cathedral", "Cathedral"), ("show me Охрид", "Охрид")])
def test_show_me_a_place_still_moves_the_map(message, place):
    assert focus_place(message) == place
