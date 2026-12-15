"""Replay finding: the chat read an object or a value into a vague word ("a nice spot" ->
skate park, "a place in Bonn" -> Indian cuisine). spot_chat.coverage names such parts."""

from __future__ import annotations

from spot_chat.coverage import invented_parts
from spot_chat.query import build_query


def _query(entities):
    return build_query({"type": "area", "value": "Bonn"}, entities, [])


def test_an_object_read_into_a_vague_word_is_named():
    notes = invented_parts("a nice spot to hang out in Bonn", _query([{"name": "skate park", "type": "nwr"}]))
    assert len(notes) == 1 and "'skate park'" in notes[0]


def test_a_value_read_into_a_vague_word_is_named():
    query = _query([{"name": "restaurant", "type": "nwr",
                     "properties": [{"name": "cuisine", "operator": "=", "value": "indian"}]}])
    notes = invented_parts("a restaurant, some nice place in Bonn", query)
    assert len(notes) == 1 and "cuisine = indian" in notes[0]


def test_the_users_own_words_are_not_named():
    assert invented_parts("a place with a playground in Bonn", _query([{"name": "playground", "type": "nwr"}])) == []
    query = _query([{"name": "restaurant", "type": "nwr",
                     "properties": [{"name": "cuisine", "operator": "=", "value": "indian"}]}])
    assert invented_parts("indian restaurants, any place in Bonn", query) == []
    # without a vague word nothing is checked (a translation, a synonym)
    assert invented_parts("Apotheken in Bonn", _query([{"name": "pharmacy", "type": "nwr"}])) == []
