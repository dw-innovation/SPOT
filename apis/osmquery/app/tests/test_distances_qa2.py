"""One distance parser for every distance a query holds.

The old pattern was not anchored and knew only "." as a decimal point, so "1,5 km" was read as
1 m, "0,5 km" as 0 m, "1,100 m" as 1 m and "25'" as 25 m; clusters with "1,5 km" found nothing.
Now the whole value must be a number and a known unit: a decimal comma and thousands
separators are read, British spellings and feet/inch marks are known, and a travel time
("5 minutes") is refused with its own reason.
"""

import copy

import pytest

from lib.errors import SpotQueryError
from lib.utils import distance_to_meters, parse_length
from tests.conftest import BENCHES, BOX, CAFE, PHARMACY


@pytest.mark.parametrize("text, metres", [
    # the cases of the finding
    ("1,5 km", 1500.0),
    ("0,5 km", 500.0),
    ("1,100 m", 1100.0),
    ("1,000", 1000.0),
    ("25'", 7.62),
    # decimal comma and thousands separators
    ("0,25 mi", 402.336),
    ("2,5km", 2500.0),
    ("1.5 km", 1500.0),
    ("1,000.5 m", 1000.5),
    ("1.000,5 m", 1000.5),
    ("12,345,678 m", 12345678.0),
    ("1.000.000 m", 1000000.0),
    ("0,500 km", 500.0),
    (".5 km", 500.0),
    # units, spellings and case
    ("2 kilometres", 2000.0),
    ("2 Kilometer", 2000.0),
    ("3 KM", 3000.0),
    ("200 metres", 200.0),
    ("1 metre", 1.0),
    ("50 feet", 15.24),
    ("1 foot", 0.3048),
    ("10 ft", 3.048),
    ("12\"", 0.3048),
    ("250 yd", 228.6),
    ("250 yards", 228.6),
    ("1 mile", 1609.344),
    ("0.25 mi", 402.336),
    ("1 nmi", 1852.0),
    ("30 cm", 0.3),
    ("500 mm", 0.5),
    ("1 km.", 1000.0),
    # no unit is metres; numbers as numbers
    ("100", 100.0),
    ("  100 m  ", 100.0),
    (50, 50.0),
    (0.5, 0.5),
    ("0 m", 0.0),
])
def test_reads_a_distance(text, metres):
    assert parse_length(text) == pytest.approx(metres)
    assert float(distance_to_meters(text)) == pytest.approx(metres)


def test_no_float_noise_in_the_text():
    assert distance_to_meters("1.1 km") == "1100.0"
    assert distance_to_meters("0.3 km") == "300.0"


@pytest.mark.parametrize("text, reason", [
    ("5 minutes", "travel time"),
    ("10 min", "travel time"),
    ("10 min walk", "travel time"),
    ("1 hour", "travel time"),
    ("30 Minuten", "travel time"),
    ("-200 m", "negative"),
    ("−5 m", "negative"),
    ("about 200 m", "not a distance"),
    ("200 m or so", "unit this API does not know"),
    ("1.2.3 m", "number this API can read"),
    ("1.2.3 m", "number this API can read"),
    ("20 storeys", "unit this API does not know"),
    ("***any***", "not a distance"),
    ("***numeric***", "not a distance"),
    ("", "not a distance"),
    ("m", "not a distance"),
    (None, "not a distance"),
    (True, "not a distance"),
    (-5, "negative"),
    (float("nan"), "not a distance"),
])
def test_refuses_what_is_not_a_distance(text, reason):
    with pytest.raises(SpotQueryError) as caught:
        distance_to_meters(text)
    assert caught.value.code == "invalidDistance"
    assert reason in str(caught.value)


def test_a_comparison_value_may_be_negative():
    assert parse_length("-5 m", allow_negative=True) == -5.0
    assert parse_length("-1,5 km", allow_negative=True) == -1500.0


def query(*nodes, edges=None):
    return {"area": copy.deepcopy(BOX), "nodes": copy.deepcopy(list(nodes)), "edges": edges or []}


@pytest.mark.parametrize("value", ["1,5 km", "2 kilometres", "50 feet", "1,100 m", "0,25 mi"])
def test_validate_accepts_the_distance(client, value):
    body = query(CAFE, PHARMACY, edges=[{"source": 0, "target": 1, "type": "distance", "value": value}])
    assert client.post("/validate-spot-query", json=body).status_code == 200


def test_validate_accepts_a_cluster_spacing_with_a_decimal_comma(client):
    assert client.post("/validate-spot-query", json=query({**BENCHES, "maxDistance": "1,5 km"})).status_code == 200


def test_a_travel_time_is_a_400_that_says_so(client):
    body = query(CAFE, PHARMACY, edges=[{"source": 0, "target": 1, "type": "distance", "value": "5 minutes"}])
    answer = client.post("/validate-spot-query", json=body)
    assert answer.status_code == 400
    assert answer.get_json()["message"] == (
        "invalidDistance: '5 minutes' is a travel time; SPOT searches by distance (m, km, ft, mi) "
        "(the distance between 'cafe' and 'pharmacy')")
