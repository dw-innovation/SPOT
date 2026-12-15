"""Distances leave the NLP as "<number> <unit>".

The model's distances went on as written: "50 feet", "2 kilometres" and "5 minutes" were
rejected by the query API, and "1,100 m" became 1 m there. Now every relation's distance and
every cluster spacing is written in one clean form, read by the same rules as the query API's
parser (`parse_length`): "." as the decimal point, no thousands separators, the unit's short
symbol, the user's unit kept. What is no distance stays as written, for the query API to refuse
with the reason.
"""

import asyncio
import copy

import pytest

from app import adopt_generation as adopt
from app.distances import clean_distance


@pytest.mark.parametrize("given, expected", [
    ("1,100 m", "1100 m"),
    ("1,5 km", "1.5 km"),
    ("0,5 km", "0.5 km"),
    ("0,500 km", "0.5 km"),
    ("1,000", "1000 m"),
    ("1.000,5 m", "1000.5 m"),
    ("12,345,678 m", "12345678 m"),
    ("50 feet", "50 ft"),
    ("1 foot", "1 ft"),
    ("25'", "25 ft"),
    ("6'6\"", "6.5 ft"),
    ("2 kilometres", "2 km"),
    ("2 Kilometer", "2 km"),
    ("200 metres", "200 m"),
    ("250 yards", "250 yd"),
    ("1 mile", "1 mi"),
    ("0.25 miles", "0.25 mi"),
    ("30 cm", "30 cm"),
    ("1 km.", "1 km"),
    ("100 m", "100 m"),
    ("100", "100 m"),
    ("  300m ", "300 m"),
    (50, "50 m"),
    (1.5, "1.5 m"),
    (1500000, "1500000 m"),   # "%g" wrote 1.5e+06
    (0.1, "0.1 m"),
])
def test_cleans_a_distance(given, expected):
    assert clean_distance(given) == expected


@pytest.mark.parametrize("given", ["5 minutes", "10 min walk", "about 200 m", "-200 m", "1.2.3 m",
                                   "20 storeys", "***numeric***", "", None, True, -5])
def test_leaves_what_is_no_distance(given):
    assert clean_distance(given) == given


@pytest.fixture(autouse=True)
def invented_services(monkeypatch):
    index = {"cafe": [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"}]}],
             "bench": [{"or": [{"key": "amenity", "operator": "=", "value": "bench"}]}]}

    async def search(word):
        return [{"imr": copy.deepcopy(index[word])}] if word in index else []

    monkeypatch.setattr(adopt, "search_osm_tag", search)


def run(parsed):
    return asyncio.run(adopt.adopt_generation(copy.deepcopy(parsed)))


@pytest.mark.parametrize("given, expected", [("1,100 m", "1100 m"), ("50 feet", "50 ft"),
                                             ("2 kilometres", "2 km"), (300, "300 m"),
                                             ("5 minutes", "5 minutes")])
def test_a_relations_distance_is_clean(given, expected):
    answer = {"area": {"type": "bbox"},
              "entities": [{"id": 0, "name": "cafe", "type": "nwr"}, {"id": 1, "name": "bench", "type": "nwr"}],
              "relations": [{"source": 0, "target": 1, "type": "dist", "value": given}]}
    assert run(answer)["imr"]["edges"] == [{"source": 0, "target": 1, "type": "distance", "value": expected}]


def test_a_contains_relation_is_left_alone():
    answer = {"area": {"type": "bbox"},
              "entities": [{"id": 0, "name": "cafe", "type": "nwr"}, {"id": 1, "name": "bench", "type": "nwr"}],
              "relations": [{"source": 0, "target": 1, "type": "contains"}]}
    assert run(answer)["imr"]["edges"] == [{"source": 0, "target": 1, "type": "contains"}]


@pytest.mark.parametrize("given, expected", [("1,5 km", "1.5 km"), ("30 feet", "30 ft"), (1500000, "1500000 m")])
def test_a_cluster_spacing_is_clean(given, expected):
    answer = {"area": {"type": "bbox"},
              "entities": [{"id": 0, "name": "bench", "type": "cluster", "minPoints": 3, "maxDistance": given}]}
    assert run(answer)["imr"]["nodes"][0]["maxDistance"] == expected


def test_a_cluster_takes_its_relations_distance_cleaned():
    answer = {"area": {"type": "bbox"},
              "entities": [{"id": 0, "name": "bench", "type": "cluster", "minPoints": 3},
                           {"id": 1, "name": "cafe", "type": "nwr"}],
              "relations": [{"source": 0, "target": 1, "type": "distance", "value": "0,3 km"}]}
    imr = run(answer)["imr"]
    assert imr["nodes"][0]["maxDistance"] == "0.3 km"
    assert imr["edges"][0]["value"] == "0.3 km"
