"""TF+SG-G5: the harness picks the area the frontend's areaCandidates (src/lib/geocoding.ts) picks.

The answers are the frontend's test fixture (tests/unit/fixtures/nominatim.json), copied."""

import json
from pathlib import Path

import pytest

from e2e.geocode import GeocodeCache, GeocodeCacheMiss, area_candidates, follow_up_query, in_country, record

ANSWERS = json.loads((Path(__file__).parent / "data" / "nominatim_athens.json").read_text())["answers"]


def recorded(q):
    return ANSWERS.get(q, [])


def countries(areas):
    return [a["address"]["country"] for a in areas]


def test_athens_greece_known_only_as_a_point_finds_its_outline():
    areas = area_candidates("Athens, Greece", ANSWERS["Athens, Greece"], recorded)
    assert [a["display_name"].split(",")[0] for a in areas] == ["Municipality of Athens"]


def test_athens_puts_greece_first_and_keeps_the_others():
    areas = area_candidates("Athens", ANSWERS["Athens"], recorded)
    assert countries(areas)[0] == "Greece" and "United States" in countries(areas)[1:]


def test_country_at_the_end_of_the_name():
    both = area_candidates("Bonn", ANSWERS["Bonn"], recorded)
    assert countries(both) == ["Germany", "France"]
    assert countries(in_country("Bonn, Germany", both)) == ["Germany"]
    assert countries(in_country("Bonn, de", both)) == ["Germany"]
    assert len(in_country("Bonn, Nordrhein", both)) == 2


def test_follow_up_query_like_the_frontend():
    athens = ANSWERS["Athens, Greece"][0]
    assert follow_up_query(athens) == "Municipality of Athens, Greece"
    assert follow_up_query({**athens, "class": "railway"}) is None
    assert follow_up_query(ANSWERS["Bonn"][0]) is None


def test_an_outline_without_the_point_is_not_taken():
    assert area_candidates("Athens, Greece", ANSWERS["Athens, Greece"], lambda q: ANSWERS["Bonn"]) == []


def test_cache_needs_the_second_lookup_recorded(tmp_path):
    cache = GeocodeCache(tmp_path)
    cache.store("Athens, Greece", ANSWERS["Athens, Greece"])
    with pytest.raises(GeocodeCacheMiss, match="Municipality of Athens, Greece"):
        cache.lookup("Athens, Greece")
    cache.store("Municipality of Athens, Greece", ANSWERS["Municipality of Athens, Greece"])
    area = cache.lookup("athens, greece")
    assert area.display_name.startswith("Municipality of Athens") and area.candidates == 1
    assert cache.geometry(area.key) == area.geometry


def test_record_also_records_the_second_lookup(tmp_path, monkeypatch):
    from e2e import geocode, net

    asked = []

    def fake_call(method, url, timeout=0, **kwargs):
        from urllib.parse import parse_qs, urlparse
        q = parse_qs(urlparse(url).query)["q"][0]
        asked.append(q)
        return net.Response(status=200, body=ANSWERS.get(q, []), seconds=0.0)

    monkeypatch.setattr(geocode.net, "call", fake_call)
    cache = GeocodeCache(tmp_path)
    outcome = record(cache, ["Athens, Greece"], pause=0, log=lambda *a: None)
    assert asked == ["Athens, Greece", "Municipality of Athens, Greece"]
    assert outcome == {"Athens, Greece": "recorded", "Municipality of Athens, Greece": "recorded"}
    assert cache.lookup("Athens, Greece").display_name.startswith("Municipality of Athens")
