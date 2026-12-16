"""The chat's query into the website's search, against what the website's own TypeScript (`chatQueryToSpotQuery`, with
`pluralize` and its colour bundles) answered on the same inputs. `fixtures/chatquery/` holds 167 chat queries (the
frontend's test inputs and the cases of the benchmark's kinds: alternatives, brands, properties with colours, clusters, every
area type, duplicate names, names that make plurals), the tag search's stand-in, and the TypeScript's answers on them, made by
running the website's code (`expected.json`); `fixtures/pluralize.json` has the package's answers on 3,061 words."""

import json
import re
from pathlib import Path

import pytest

from spot_api.web import chatquery, pluralize
from spot_api.web.chatquery import (ChatQueryConversionError, TagSearcher, TagSearchUnavailable, chat_query_to_spot_query,
                                    colour_values, normalise_colour, unique_node_names)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
CASES = json.loads((FIXTURES / "chatquery" / "cases.json").read_text())
EXPECTED = json.loads((FIXTURES / "chatquery" / "expected.json").read_text())
FAKE = json.loads((FIXTURES / "chatquery" / "fake.json").read_text())


def fake_tag_search(word, limit):
    special = FAKE["special"].get(" ".join(word.split()))
    if special is not None and not isinstance(special, list):
        raise RuntimeError("search failed")
    if special is not None:
        return special
    return [{"imr": [{"or": [{"key": "amenity", "operator": "=", "value": word}]}], "name": word}]


def convert(query, call=fake_tag_search, env=None):
    return chat_query_to_spot_query(query, TagSearcher(env or {}, call=call))


def test_the_fixtures_are_what_they_say():
    assert len(CASES) == len(EXPECTED) >= 160
    assert any("imr" in e for e in EXPECTED) and any("error" in e for e in EXPECTED)


@pytest.mark.parametrize("index", range(len(CASES)))
def test_the_same_search_as_the_websites_code(index):
    query, expected = CASES[index], EXPECTED[index]
    try:
        got = {"imr": convert(query)}
    except ChatQueryConversionError as exc:
        got = {"error": "ChatQueryConversionError", "message": str(exc)}
    except TagSearchUnavailable as exc:
        got = {"error": "TagSearchUnavailableError", "message": str(exc)}
    if "imr" in expected:
        assert got == expected  # key order is not compared: the browser reads JSON
        assert json.dumps(got, sort_keys=False).count('"filters"') == json.dumps(expected).count('"filters"')
    else:
        assert got["error"] == expected["error"]
        if got["error"] == "ChatQueryConversionError":
            assert got["message"] == expected["message"]


def test_the_cases_that_fail_name_what_failed():
    messages = {e["message"] for e in EXPECTED if "error" in e}
    assert "No OSM tags found for 'nothing'" in messages
    assert "No OSM tags found for the property 'nothing'" in messages


def test_pluralize_answers_as_the_package_does():
    rows = json.loads((FIXTURES / "pluralize.json").read_text())
    assert len(rows) > 3000
    wrong = [(w, (pluralize.plural(w), pluralize.singular(w), pluralize.is_singular(w), pluralize.is_plural(w)), tuple(rest))
             for w, _, *rest in [(r[0], r[1], r[2], r[3], r[4], r[5]) for r in rows]
             if (pluralize.plural(w), pluralize.singular(w), pluralize.is_singular(w), pluralize.is_plural(w)) != tuple(rest)]
    assert not wrong, wrong[:5]


def test_colours():
    assert normalise_colour("Dark-Grey_aluminium") == "dark gray aluminum"
    assert colour_values("dark grey") == colour_values("gray")
    assert colour_values("  Weird ") == ["weird"]
    assert colour_values("") == [""]


def test_unique_names_ignore_case_and_take_the_next_free_number():
    nodes = [{"name": "bakery"}, {"name": "Bakery"}, {"name": "bakery 2"}, {"name": "bakery"}]
    assert [n["name"] for n in unique_node_names(nodes)] == ["bakery", "Bakery 3", "bakery 2", "bakery 4"]


def test_a_lookup_that_does_not_come_in_time_is_the_tag_search_being_unavailable():
    import time

    def slow(word, limit):
        time.sleep(1)
        return []

    searcher = TagSearcher({"TAG_SEARCH_TIMEOUT_MS": "50"}, call=slow)
    searcher.warm.set()
    with pytest.raises(TagSearchUnavailable, match="did not answer"):
        chat_query_to_spot_query({"area": {"type": "bbox"}, "entities": [{"id": 0, "name": "cafe"}]}, searcher)


def test_a_lookup_gets_only_what_is_left_of_the_route_budget_and_none_after_it():
    import time

    calls = []
    searcher = TagSearcher({}, call=lambda w, n: calls.append(w) or [])
    searcher.warm.set()
    with pytest.raises(TagSearchUnavailable, match="ran out"):
        searcher.search("cafe", deadline=time.time() * 1000 - 1)
    assert calls == []
    assert chatquery.ms_left(time.time() * 1000 - 5) == 0


def test_a_word_over_200_characters_is_the_tag_search_s_422():
    with pytest.raises(TagSearchUnavailable, match=r"\(422\)"):
        TagSearcher({}, call=lambda w, n: []).search("x" * 201)


def test_the_timeouts_are_read_as_the_website_read_them():
    assert chatquery.upstream_timeout_ms({}) == 50_000
    assert chatquery.upstream_timeout_ms({"UPSTREAM_TIMEOUT_MS": "1000"}) == 1000
    assert chatquery.upstream_timeout_ms({"UPSTREAM_TIMEOUT_MS": "0"}) == 50_000
    assert chatquery.upstream_timeout_ms({"UPSTREAM_TIMEOUT_MS": "1.5"}) == 50_000
    assert chatquery.upstream_timeout_ms({"UPSTREAM_TIMEOUT_MS": "junk"}) == 50_000
    assert chatquery.tag_search_timeout_ms({"TAG_SEARCH_TIMEOUT_MS": "250"}) == 250
    assert chatquery.tag_search_timeout_ms({"TAG_SEARCH_TIMEOUT_MS": "Infinity"}) == 10_000


# --- the inputs of the website's own tests, recorded while they ran against the TypeScript --------------------------------

def recorded():
    for line in (FIXTURES / "chatquery" / "frontend_tests.jsonl").read_text().splitlines():
        yield json.loads(line)


RECORDED = list(recorded())


def replay_search(lookups):
    def call(word, limit):
        entry = lookups[" ".join(word.split())]
        if entry["status"] != 200 or entry["body"] is None:
            raise RuntimeError("search failed")
        return entry["body"]

    return call


@pytest.mark.parametrize("index", [i for i, r in enumerate(RECORDED) if "area" not in r and r["lookups"]])
def test_the_inputs_of_the_websites_own_tests_give_the_same_search(index):
    case = RECORDED[index]
    try:
        got = {"imr": convert(case["query"], call=replay_search(case["lookups"]))}
    except ChatQueryConversionError as exc:
        got = {"error": "ChatQueryConversionError", "message": str(exc)}
    except TagSearchUnavailable as exc:
        got = {"error": "TagSearchUnavailableError", "message": str(exc)}
    if "imr" in case:
        assert got == {"imr": case["imr"]}
    else:
        assert got["error"] == case["error"]
        if got["error"] == "ChatQueryConversionError":
            assert got["message"] == case["message"]


def test_the_area_kinds_of_the_websites_tests():
    areas = [r for r in RECORDED if "area" in r]
    assert {r["area"]["type"] for r in areas} == {"circle", "along", "areas", "bbox"}
    for r in areas:
        assert chatquery.chat_area_to_spot_area(r["area"]) == r["spotArea"]
