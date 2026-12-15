"""Keep every constraint.

A material word in front of an object that the model kept as a material property ("glass
containers" -> container + construction material glass) may say what the object collects; the name was an
exact descriptor, so no candidates were shown. The tool's note now shows the tag search's candidates for the
user's whole phrase, each bundle named by its descriptor that keeps the user's object word.
"""

from spot_chat import tag_search
from spot_chat.descriptors import get_descriptors, material_phrases, notes_for
from spot_chat.query import empty_query
from spot_chat.tag_search import Match
from spot_chat.tools import execute_tool
from test_spot_chat import needs_tables

# Invented answers in the shape of the stack's tag search (S1 scores, 0-1).
CONTAINER = (Match("container", ("container", "living container"), "c1", 1.0),)
GLASS_PHRASE = (
    Match("container", ("container", "living container"), "c1", 0.74),
    Match("waste container", ("waste container", "dumpster"), "c2", 0.66),
    Match("recycling container", ("recycling bin", "recycling container"), "c3", 0.61),
)
GLASS_PLURAL = (
    Match("container", ("container", "living container"), "c1", 0.69),
    Match("glass and plastic recycling bin", ("recycling bin", "recycling container", "glass and plastic recycling bin"), "c3", 0.64),
)


class FakeTagSearch:
    def __init__(self, answers):
        self.answers = answers

    def search(self, word):
        return self.answers.get(word, ())


def with_remote(monkeypatch, answers):
    monkeypatch.setattr(tag_search, "get_tag_search", lambda: FakeTagSearch(answers))


GLASS_QUERY_ARGS = {"area": {"type": "area", "value": "Siegburg"}, "relations": [],
                    "entities": [{"id": 0, "name": "container", "type": "nwr", "properties": [
                        {"name": "construction material", "operator": "=", "value": "glass"}]}]}


# --------------------------------------------------------------------------- #
# A material word in front of the object
# --------------------------------------------------------------------------- #

@needs_tables
def test_material_phrases_are_the_users_words_in_front_of_the_object():
    local = get_descriptors()
    entity = GLASS_QUERY_ARGS["entities"][0]
    assert material_phrases(entity, "glass containers in Siegburg", local) == ["glass containers", "glass container"]
    assert material_phrases(entity, "a container made of glass", local) == []          # not in front
    assert material_phrases({**entity, "properties": []}, "glass containers", local) == []
    colour = {**entity, "properties": [{"name": "colour", "operator": "=", "value": "green"}]}
    assert material_phrases(colour, "green containers", local) == []                    # only the material


@needs_tables
def test_the_tool_note_shows_the_whole_phrase_candidates(monkeypatch):
    monkeypatch.delenv("SPOT_TAG_CANDIDATES", raising=False)
    with_remote(monkeypatch, {"container": CONTAINER, "glass container": GLASS_PHRASE,
                              "glass containers": GLASS_PLURAL})
    query, result = execute_tool(empty_query(), "new_query", GLASS_QUERY_ARGS,
                                 message="glass containers in Siegburg")
    assert result.ok
    [note] = [n for n in result.notes if "whole phrase" in n]
    # its bundle once, at its best score, named by the descriptor that keeps the user's object word
    assert "'recycling container' 0.64" in note and "'waste container' 0.66" in note
    assert "0.61" not in note
    assert "'container' 0.74" in note and note.count("'container'") == 1
    assert "remove the material property" in note and "update_entity" in note
    assert "<<" not in note                                                    # no marks by default
    # renamed to a candidate and the material removed: the note is gone
    query, result = execute_tool(query, "update_entity", {"entity_id": 0, "name": "recycling container"},
                                 message="glass containers in Siegburg")
    query, result = execute_tool(query, "remove_properties", {"entity_id": 0,
                                                              "property_names": ["construction material"]},
                                 message="glass containers in Siegburg")
    assert not any("whole phrase" in n for n in notes_for(query, "glass containers in Siegburg"))


@needs_tables
def test_no_note_without_the_message_the_tag_search_or_another_candidate(monkeypatch):
    with_remote(monkeypatch, {"container": CONTAINER, "glass container": CONTAINER, "glass containers": CONTAINER})
    query, _ = execute_tool(empty_query(), "new_query", GLASS_QUERY_ARGS)
    assert not any("whole phrase" in n for n in notes_for(query, None))
    assert not any("whole phrase" in n for n in notes_for(query, "glass containers in Siegburg"))   # only itself
    monkeypatch.setattr(tag_search, "get_tag_search", lambda: None)
    assert not any("whole phrase" in n for n in notes_for(query, "glass containers in Siegburg"))
