"""The colour search finds a colour in any case and spelling, and a miss is null.

No Elasticsearch: an invented client answers like the colour index does, an exact keyword
match on the descriptor (`index_colors.py` maps `name` as a keyword).
"""

import pytest

from app.search_engine.search_ops import normalise_colour, search_color_mapping

DESCRIPTORS = {
    "gray": ["grey", "gray", "#808080"],
    "light gray": ["lightgrey", "lightgray"],
    "blue": ["blue", "#3399FF"],
    "red": ["red", "#ff0000"],
}


class InventedIndex:
    def __init__(self):
        self.asked = []

    def search(self, index, query, source, request_timeout):
        word = query["match"]["name"]
        self.asked.append(word)
        hits = [{"_source": {"name": word, "color_values": DESCRIPTORS[word]}}] if word in DESCRIPTORS else []
        return {"hits": {"total": {"value": len(hits)}, "hits": hits}}


def search(word):
    client = InventedIndex()
    return search_color_mapping(word=word, client=client, index_name="color_mappings"), client


@pytest.mark.parametrize("word,name", [
    ("red", "red"), ("Red", "red"), ("  RED ", "red"), ("grey", "gray"), ("Grey", "gray"),
    ("light grey", "light gray"), ("Light-Grey", "light gray"), ("light_gray", "light gray"),
    ("light  gray", "light gray"),
])
def test_a_colour_is_found_in_any_case_and_spelling(word, name):
    result, _ = search(word)
    assert result == {"name": name, "color_values": DESCRIPTORS[name]}


def test_a_shade_the_index_lacks_falls_back_to_its_colour():
    result, client = search("dark blue")
    assert result["name"] == "blue"
    assert client.asked == ["dark blue", "blue"]


@pytest.mark.parametrize("word", ["turquoise", "golden", "", "   "])
def test_an_unknown_colour_is_none(word):
    result, _ = search(word)
    assert result is None


def test_normalise_colour():
    assert normalise_colour(" Dark-GREY ") == "dark gray"
    assert normalise_colour(None) == ""
