"""A property "opening hours" with the value "open now" or "open sunday 14:30" reaches the filter as that
value (the query API reads it), a plain "opening hours" stays "has opening hours". No service is called."""

import asyncio
import copy

import pytest

from app import adopt_generation as adopt

INDEX = {"pharmacy": [{"or": [{"key": "amenity", "operator": "=", "value": "pharmacy"}]}],
         "opening hours": [{"or": [{"key": "opening_hours", "operator": "=", "value": "***any***"}]}]}


@pytest.fixture(autouse=True)
def invented_services(monkeypatch):
    async def search(word):
        return [{"imr": copy.deepcopy(INDEX[word])}] if word in INDEX else []

    monkeypatch.setattr(adopt, "search_osm_tag", search)


def built(properties):
    node = {"id": 0, "name": "pharmacy", "type": "nwr", "properties": properties}
    return asyncio.run(adopt.build_filters(node))[0]["and"][1]


@pytest.mark.parametrize("value", ["open now", "open sunday 14:30", "open 22:00"])
def test_a_need_is_the_value_of_the_opening_hours_test(value):
    assert built([{"name": "opening hours", "operator": "=", "value": value}]) == \
        {"key": "opening_hours", "operator": "=", "value": value}


def test_without_a_value_it_is_the_tag_is_present():
    assert built([{"name": "opening hours"}]) == {"or": [{"key": "opening_hours", "operator": "=", "value": "***any***"}]}


def test_the_prompt_teaches_the_need_and_no_longer_refuses_open_right_now():
    from pathlib import Path
    prompt = (Path(adopt.__file__).resolve().parent.parent / "data" / "prompt.txt").read_text()
    assert '"opening hours" with operator "="' in prompt
    assert "open right now" not in prompt


@pytest.mark.parametrize("value, expected", [
    ("open now", "open now"), ("Open Sunday 2 pm", "open sunday 14:00"), ("open at 10 pm", "open 22:00"),
    ("open 24/7", "24/7"), ("24 hours", "24/7"), ("open friday", "open friday"),
    ("open late", None), ("open until midnight", None), ("open tomorrow", None), ("open now monday", None),
    ("open 25:00", None), ("yes", None),
])
def test_the_value_is_read_the_way_the_query_api_reads_it(value, expected):
    from app.opening_hours import opening_value
    assert opening_value(value) == expected


def test_a_need_that_cannot_be_searched_is_left_out_and_the_user_is_told():
    warnings = []
    node = {"id": 0, "name": "pharmacy", "type": "nwr",
            "properties": [{"name": "opening hours", "operator": "=", "value": "open late"}]}
    filters = asyncio.run(adopt.build_filters(node, warnings))
    assert [w["type"] for w in warnings] == ["propertyDropped"]
    assert "opening_hours" not in str(filters)


def test_around_the_clock_becomes_the_tags_own_value():
    leaf = built([{"name": "opening hours", "operator": "=", "value": "open 24/7"}])
    assert leaf == {"key": "opening_hours", "operator": "=", "value": "24/7"}
