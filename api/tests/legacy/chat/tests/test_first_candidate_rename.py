"""The user's own word stays when the model renames it to the first tag search candidate.

With the candidates in the note the model renamed an entity to the first candidate's name in about one
official sentence in thirty ("antiquities shop" -> "antique shop"): SPOT searches for that candidate anyway, so
the search was the same and only the user's word was lost. update_entity keeps the word then and says why.
A rename to another candidate, a spelling fix, a singular and a word in another language still go through.
"""

from spot_chat import tag_search
from spot_chat.descriptors import first_candidate_rename, remote_entity_note
from spot_chat.query import empty_query
from spot_chat.tag_search import Match
from spot_chat.tools import execute_tool
from test_spot_chat import needs_tables

# Invented answers in the shape of the stack's tag search (S1 scores, 0-1).
ANTIQUES = (
    Match("antique shop", ("antique shop", "antiques shop", "antique store"), "a1", 0.83),
    Match("second hand shop", ("second hand shop", "thrift store"), "a2", 0.61),
)
STATION = (
    Match("cable car", ("cable car", "aerial tramway"), "s1", 0.80),
    Match("cable car station", ("cable car station", "aerial tramway station"), "s2", 0.62),
)
PARKING = (Match("parking lot", ("parking lot", "car park"), "p1", 0.74),)


class FakeTagSearch:
    def __init__(self, answers):
        self.answers = answers

    def search(self, word):
        return self.answers.get(word, ())


def with_remote(monkeypatch, answers):
    monkeypatch.setattr(tag_search, "get_tag_search", lambda: FakeTagSearch(answers))


def built(name: str) -> dict:
    query, result = execute_tool(empty_query(), "new_query", {
        "area": {"type": "area", "value": "Bonn"}, "entities": [{"id": 0, "name": name, "type": "nwr"}],
        "relations": []})
    assert result.ok
    return query


@needs_tables
def test_a_rename_to_the_first_candidate_keeps_the_users_word(monkeypatch):
    monkeypatch.delenv("SPOT_TAG_CANDIDATES", raising=False)
    with_remote(monkeypatch, {"antiquities shop": ANTIQUES})
    query, result = execute_tool(built("antiquities shop"), "update_entity", {"entity_id": 0, "name": "antique shop"})
    assert result.ok and query["entities"][0]["name"] == "antiquities shop"
    assert "Kept the name 'antiquities shop'" in result.message and "already searches for 'antique shop'" in result.message
    # any descriptor of the first bundle counts, and other changes in the same call still apply
    query, result = execute_tool(query, "update_entity", {"entity_id": 0, "name": "antique store", "type": "cluster",
                                                         "minPoints": 2})
    assert query["entities"][0]["name"] == "antiquities shop" and query["entities"][0]["type"] == "cluster"
    assert result.message.startswith("Updated entity 0.") and "Kept the name" in result.message


@needs_tables
def test_a_rename_to_another_candidate_goes_through(monkeypatch):
    monkeypatch.delenv("SPOT_TAG_CANDIDATES", raising=False)
    with_remote(monkeypatch, {"cable station": STATION, "antiquities shop": ANTIQUES})
    query, result = execute_tool(built("cable station"), "update_entity", {"entity_id": 0, "name": "cable car station"})
    assert result.ok and query["entities"][0]["name"] == "cable car station" and "Kept" not in result.message
    query, _ = execute_tool(built("antiquities shop"), "update_entity", {"entity_id": 0, "name": "second hand shop"})
    assert query["entities"][0]["name"] == "second hand shop"


@needs_tables
def test_spelling_fixes_other_languages_brands_and_the_switch_go_through(monkeypatch):
    monkeypatch.delenv("SPOT_TAG_CANDIDATES", raising=False)
    with_remote(monkeypatch, {"antiques shops": ANTIQUES, "Parkplatz": PARKING, "antiquities shop": ANTIQUES})
    assert first_candidate_rename("antiques shops", "antique shop") is None      # two letters apart
    assert first_candidate_rename("Parkplatz", "parking lot") is None            # no word SPOT knows
    assert first_candidate_rename("brand:Antikhaus", "antique shop") is None
    assert first_candidate_rename("antiquities shop", "antique shop") == "antique shop"
    monkeypatch.setenv("SPOT_TAG_CANDIDATES", "off")
    assert first_candidate_rename("antiquities shop", "antique shop") is None


def test_the_note_tells_the_model_not_to_rename_to_the_first(monkeypatch):
    monkeypatch.delenv("SPOT_TAG_CANDIDATES", raising=False)
    note = remote_entity_note("antiquities shop", "entity 0", ANTIQUES)
    assert "SPOT already searches for the first candidate, so do not rename the entity to it" in note
