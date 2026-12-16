"""Everyday wording and languages (invented sentences only).

Lang         the reply's language: the message's language is guessed (script, little words, German-looking nouns)
             and named in a note of the user turn and after the tools' results
Along        "along / by / on" a named line: a line alone is the area type 'along' (200 m), a line plus a place (in,
             near, after a comma, or the current search's place on a follow-up) is a line entity with 200 m, one
             object along another is the spatial term; the vocabulary note no longer lists "along = 50 m" for a line
Between      "between" two named places is no pair of distance relations to towns
"""

import copy
import json
from types import SimpleNamespace

import pytest

from spot_chat.agent import build_messages, run_turn
from spot_chat.config import Settings
from spot_chat.language import language_hint, message_language, reply_reminder
from spot_chat.prompts import descriptor_hint, line_reading, shape_hint, user_turn
from spot_chat.query import empty_query

SETTINGS = Settings(api_key="x", base_url=None, model="fake")
BRUEHL = {"area": {"type": "area", "value": "Brühl"}, "entities": [{"id": 0, "name": "bakery", "type": "nwr"}],
          "relations": []}


# --- Lang ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("message, code", [
    ("Gibt es Kinos in Brühl?", "de"),
    ("nur die mit einem Spielplatz daneben", "de"),
    ("zeig mir Museen im Umkreis von 300 m", "de"),
    ("des musées à Siegburg", "fr"),
    ("à moins de 50 m seulement", "fr"),
    ("¿Hay cines en Bonn?", "es"),
    ("Ci sono musei a Brühl?", "it"),
    ("где находятся музеи в Скопје", "ru"),
    ("Де знаходяться музеї в Охрид?", "uk"),
    ("Де знаходяться кінотеатри?", "uk"),
    ("μουσεία στην Αθήνα", "el"),
    ("متاحف في Bonn", "ar"),
])
def test_lang_the_language_of_a_message(message, code):
    assert message_language(message) == (code, True)


@pytest.mark.parametrize("message", [
    "cinemas in Köln", "museums near the station in Düren", "kiosks along the Erft, Kerpen",
    "no, 300 m", "a cinema in Estado de México with parking", "Parks in Bonn", "50.81, 7.16",
])
def test_lang_english_or_unknown_gets_no_note(message):
    assert message_language(message)[0] in (None, "en")
    assert language_hint(message) == "" and reply_reminder(message) == ""


def test_lang_a_german_looking_noun_gets_a_softer_note():
    assert message_language("Kinderärzte in Brühl") == ("de", False)
    assert message_language("Eisdielen in Siegburg") == ("de", False)
    hint = language_hint("Kinderärzte in Brühl")
    assert "'Kinderärzte' look German" in hint and "If the message is German" in hint
    assert "if the message is German, reply in German" in reply_reminder("Kinderärzte in Brühl")
    assert message_language("Kitchen shops in Brühl")[0] is None      # an English word with the same ending


def test_lang_the_note_names_the_language_and_keeps_the_query_english():
    hint = language_hint("Gibt es Kinos in Brühl?")
    assert "this message is in German" in hint and "reply to the user in German" in hint
    assert "SPOT's English words" in hint
    assert "in French" in reply_reminder("des musées à Siegburg")


def test_lang_english_after_another_language_says_english():
    earlier = ["Gibt es Kinos in Brühl?"]
    assert "in English" in language_hint("and keep only the ones with parking nearby", earlier)
    assert language_hint("and keep only the ones with parking nearby", ["cinemas in Bonn"]) == ""


def test_lang_the_note_ends_the_user_turn():
    messages = build_messages([{"role": "user", "content": "x"}], "des musées à Siegburg", empty_query(), 3)
    assert messages[-1]["content"].rstrip().endswith("and names and places as written).")


class FakeLLM:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.calls.append(copy.deepcopy(kwargs))
        return SimpleNamespace(choices=[SimpleNamespace(message=self.responses.pop(0))])


def _call(name, arguments):
    return SimpleNamespace(id="c1", function=SimpleNamespace(name=name, arguments=json.dumps(arguments)))


def test_lang_the_tools_results_end_with_the_reminder():
    new = {"area": {"type": "area", "value": "Siegburg"}, "entities": [{"id": 0, "name": "museum", "type": "nwr"}],
           "relations": []}
    llm = FakeLLM([SimpleNamespace(content="", tool_calls=[_call("new_query", new)]),
                   SimpleNamespace(content="J'ai préparé la recherche.", tool_calls=None)])
    events = list(run_turn(llm, SETTINGS, [], "des musées à Siegburg", empty_query()))
    assert events[-1].text == "J'ai préparé la recherche."
    tool_message = [m for m in llm.calls[1]["messages"] if m["role"] == "tool"][-1]
    assert tool_message["content"].endswith("(Once the query has everything the message asks for, reply to the user in French.)")


# --- Along -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("message, reading", [
    ("kiosks along the Erft", ("line", "Erft")),
    ("kiosks by the Sieg", ("line", "Sieg")),
    ("kiosks along the Erft near Kerpen", ("line and place", "Erft")),
    ("kiosks along the sieg in siegburg", ("line and place", "sieg")),       # a name in lower case
    ("kiosks along the river Erft, Kerpen", ("line and place", "river Erft")),
    ("kiosks by the canal in Düren", ("line and place", "canal")),
    ("kiosks on the banks of the Sieg in Siegburg", ("line and place", "Sieg")),
    ("kiosks along a footpath", ("object", "footpath")),
])
def test_along_the_three_readings(message, reading):
    assert line_reading(message) == reading


@pytest.mark.parametrize("message", ["kiosks by the station in Brühl", "kiosks on Hauptstraße in Brühl",
                                     "kiosks reached by bus", "kiosks on the Sieg promenade in Siegburg"])
def test_along_no_line(message):
    assert line_reading(message) is None


def test_along_on_a_name_after_a_search_in_a_town_is_line_and_place():
    assert line_reading("just those on the Sieg") == ("line", "Sieg")
    assert line_reading("just those on the Sieg", BRUEHL) == ("line and place", "Sieg")


def test_along_the_notes_say_200_m_and_not_the_spatial_term():
    alone = shape_hint("kiosks along the Erft")
    assert "area type 'along'" in alone and "else 200 m" in alone and "not the spatial term 'along' (50 m" in alone
    both = shape_hint("kiosks along the Erft near Kerpen")
    assert "the river or road is an entity of its own" in both and "also when it follows 'near'" in both
    assert "Not the area type 'along'" in both
    assert "spatial term 'along'" in shape_hint("kiosks along a footpath")


def test_along_the_vocabulary_note_drops_along_for_a_line_only():
    assert "along = 50 m" not in descriptor_hint("benches along the Erft")
    assert "along = 50 m" not in user_turn("benches along the Erft near Kerpen", empty_query())
    assert "along = 50 m" in descriptor_hint("benches along a footpath")


# --- Between ---------------------------------------------------------------------------------------------------

def test_between_two_places_is_no_distance_to_towns():
    hint = shape_hint("kiosks between Brühl and Kerpen")
    assert "'between' two named places" in hint and "area_position" in hint
    assert "two distance relations" not in hint
    assert "two distance relations" in shape_hint("a kiosk between a church and a museum")


def test_lang_a_reply_keeps_a_word_that_only_contains_an_example_name():
    from spot_chat.results import Example, SearchResult, without_old_results
    found = SearchResult(status="found", total=12, examples=[Example(set="bakery", label="Bäckerei, Hauptstraße 3, Brühl")])
    reply = "Ich habe die Suche auf Bäckereien mit Sitzplätzen draußen eingeschränkt."
    assert without_old_results(reply, found) == reply
    assert without_old_results("Die Bäckerei an der Hauptstraße ist dabei. Fertig.", found) == "Fertig."


def test_along_near_a_place_next_to_a_line_is_no_distance():
    hint = descriptor_hint("kiosks along the Erft near Kerpen")
    assert "near = 250 m" not in hint and "along = 50 m" not in hint
    assert "near = 250 m" in descriptor_hint("kiosks near a school in Kerpen")


# --- Ref (the chat's side: the note for a road or line number) -------------------------------------------------

@pytest.mark.parametrize("message, kind", [
    ("kiosks within 200 m of the A 3 in Kerpen", "A road number"),
    ("pubs near the L300 in Brühl", "A road number"),
    ("the stations of tram line 99 in Bonn", "A bus, tram or train line"),
    ("bus 999 in Siegburg", "A bus, tram or train line"),
])
def test_ref_a_road_or_line_number_gets_the_note(message, kind):
    hint = shape_hint(message)
    assert kind in hint
    assert "30 m to the line" in hint or "'motorway' for an A road" in hint


@pytest.mark.parametrize("message", ["A 4-star hotel in Kerpen", "kiosks within 300 m of a school",
                                     "a 3 m wide path in Brühl", "Hauptstraße 12, Brühl"])
def test_ref_no_note_without_a_number_of_a_road_or_line(message):
    assert "road number" not in shape_hint(message) and "line by its number" not in shape_hint(message)


def test_ref_a_numbered_road_alone_stays_the_along_area():
    hint = shape_hint("kiosks along the A 3 within 300 m")
    assert "area type 'along'" in hint and "A road number" not in hint


def test_lang_spatial_words_of_other_languages_are_named_with_the_table_term():
    from spot_chat.language import spatial_words
    assert spatial_words("Kinos in der Nähe vom Bahnhof") == [("in der Nähe", "near")]
    assert spatial_words("des musées près d'une gare") == [("près d'", "near")]
    assert spatial_words("и рядом с парком") == [("рядом с", "near")]
    assert spatial_words("cines al lado de un parque") == [("al lado de", "next to")]
    assert "'in der Nähe' is 'near' (250 m)" in language_hint("Gibt es Kinos in der Nähe vom Bahnhof in Brühl?")
    assert spatial_words("cinemas near the station") == []
