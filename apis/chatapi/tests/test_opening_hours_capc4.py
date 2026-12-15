"""The values "open now", "open sunday 14:30" as the value of the property "opening hours".

The chat writes the need in the form the query API reads (`opening_need`); the property stays a flag for "has opening
hours" without a value; "open 24/7" is its own flag; opening until a time or late is still a limit, opening at a time
or now is not.
"""

import pytest

from spot_chat.policy import LIMITS
from spot_chat.query import QueryError, normalize_property, opening_need


@pytest.mark.parametrize("value, expected", [
    ("open now", "open now"),
    ("now", "open now"),
    ("Open Sunday", "open sunday"),
    ("open on sat", "open saturday"),
    ("open at 14:30", "open 14:30"),
    ("open 9:05", "open 09:05"),
    ("open at 10 pm", "open 22:00"),
    ("open 3pm", "open 15:00"),
    ("open friday 22:00", "open friday 22:00"),
    ("open on friday at 8 am", "open friday 08:00"),
])
def test_the_need_is_written_in_the_form_the_query_api_reads(value, expected):
    assert opening_need(value) == expected


@pytest.mark.parametrize("value", ["open", "open late", "open until midnight", "tomorrow", "open now sunday",
                                   "open 25:00", "open 13 pm", "open monday tuesday"])
def test_a_value_that_is_no_need_is_refused_with_the_forms_that_work(value):
    with pytest.raises(QueryError) as error:
        opening_need(value)
    assert "open now" in str(error.value)


def test_opening_hours_with_a_value_becomes_an_equality():
    assert normalize_property({"name": "opening hours", "value": "open now"}) == \
        {"name": "opening hours", "operator": "=", "value": "open now"}
    assert normalize_property({"name": "business hours", "operator": "~", "value": "Open Sunday 2 pm"}) == \
        {"name": "business hours", "operator": "=", "value": "open sunday 14:00"}


def test_opening_hours_without_a_value_is_still_the_plain_flag():
    assert normalize_property({"name": "opening hours"}) == {"name": "opening hours"}


def test_around_the_clock_is_the_flag_open_24_7():
    assert normalize_property({"name": "opening hours", "value": "open 24/7"}) == {"name": "open 24/7"}


def test_another_flag_ignores_a_value_as_before():
    assert normalize_property({"name": "outdoor seating", "value": "yes"}) == {"name": "outdoor seating"}


def test_opening_until_a_time_is_a_limit_and_open_at_a_time_is_not():
    scan = LIMITS["unsupported_attribute"].pattern
    for message in ("a restaurant open until midnight in Lyon", "cafes that are open late in Bonn"):
        assert scan.search(message), message
    for message in ("pharmacies open now in Bonn", "bakeries open on Sunday in Köln", "a bar open after 10 pm"):
        assert not scan.search(message), message


def test_the_hours_note_is_in_the_user_turn_only_when_the_message_talks_about_hours():
    from spot_chat.prompts import user_turn
    from spot_chat.query import empty_query
    asked = user_turn("pharmacies open now in Bonn", empty_query())
    assert "'opening hours' with operator '='" in asked and "open 22:00" in asked
    assert "opening hours" not in user_turn("pharmacies in Bonn", empty_query()).lower()
    assert "opening hours" not in user_turn("a bar with outdoor seating next to a park", empty_query()).lower()


def test_the_property_tool_note_is_as_before():
    from spot_chat.tools import PROPERTY_SCHEMA
    assert "opening" not in PROPERTY_SCHEMA["properties"]["value"]["description"].lower()


def test_close_to_is_a_distance_and_brings_no_hours_note():
    """Found in review: plain 'close' fired the note on the spatial 'close to' (18 of the 282 official sentences)."""
    from spot_chat.prompts import hours_hint
    for message in ("pharmacies close to a supermarket in Bonn", "cafes in close distance to a park",
                    "a school close by a river"):
        assert hours_hint(message) == "", message
    for message in ("shops that close at 8 pm", "bakeries that close before 6", "closed on Sunday",
                    "a pharmacy that closes late", "opening hours of museums"):
        assert hours_hint(message), message
