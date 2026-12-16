"""Fixes found while reviewing the code."""

import pytest

from spot_chat.focus import focus_place


# --- R3-show-place: a place whose capitalised name holds a plural object word stays a place ------------------------
# Show-objects read "show me Bars" as a search; it also took every place whose name has such a word ("Beverly
# Hills", "Kew Gardens", "Parks Road") off the map. Only a plural alone or written in lower case is a search now.

@pytest.mark.parametrize("message, place", [("show me Beverly Hills", "Beverly Hills"),
                                            ("show me Kew Gardens", "Kew Gardens"),
                                            ("Show me Palm Springs", "Palm Springs"),
                                            ("Show me Parks Road", "Parks Road"),
                                            ("show me Seven Hills on the map", "Seven Hills")])
def test_a_place_named_with_a_plural_word_moves_the_map(message, place):
    assert focus_place(message) == place


@pytest.mark.parametrize("message", ["show me Bars", "Show me Italian restaurants", "Show me Pharmacies",
                                     "show me Hotels on the map", "Show me Bakeries please",
                                     "show me Vegan cafes"])
def test_objects_alone_or_in_lower_case_stay_a_search(message):
    assert focus_place(message) is None
