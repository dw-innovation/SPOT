"""The testers' "geometry" error (Bonn, Athens), and readable schema errors.

When the frontend had not looked the area up yet, the query came with `{"type": "area",
"value": "Bonn"}` alone, and the API answered 422 "'geometry'" (a KeyError's text); since the
schema a 400 with jsonschema's dump of the schema. Now a 400 "areaNotResolved:
..." that says what to do, and every schema error is one line with its place.
"""

import copy

import pytest

from lib.imr_schema import error_message
from tests.conftest import CAFE, POLYGON


def query(area):
    return {"area": area, "nodes": [copy.deepcopy(CAFE)], "edges": []}


@pytest.mark.parametrize("route", ["/run-spot-query", "/get-pg-query"])
def test_an_area_by_name_only(client, route):
    answer = client.post(route, json=query({"type": "area", "value": "Bonn"}))
    body = answer.get_json()
    assert answer.status_code == 400 and body["errorType"] == "spot_queryInvalid"
    assert body["message"].startswith("areaNotResolved: the area 'Bonn' has no outline")


@pytest.mark.parametrize("route", ["/run-spot-query", "/get-pg-query"])
def test_a_map_view_without_its_box(client, route):
    for area in ({"type": "bbox", "bbox": []}, {"type": "bbox"}):
        answer = client.post(route, json=query(area))
        assert answer.status_code == 400
        assert answer.get_json()["message"].startswith("areaNotResolved: the map view's box (bbox) is missing")


def test_validate_still_takes_an_area_by_name(client):
    # the draft form: the frontend validates before it looks the area up
    assert client.post("/validate-spot-query", json=query({"type": "area", "value": "Bonn"})).status_code == 200


def test_schema_errors_are_one_line_with_their_place(client):
    broken = query(copy.deepcopy(POLYGON))
    del broken["area"]["geometry"]["coordinates"]
    answer = client.post("/run-spot-query", json=broken)
    message = answer.get_json()["message"]
    assert answer.status_code == 400 and message.startswith("schemaInvalid: ")
    assert message == "schemaInvalid: 'coordinates' is a required property (at area/geometry)"
    assert "Failed validating" not in message


def test_other_errors_keep_their_text():
    assert error_message(ValueError("duplicateNodeNames")) == "duplicateNodeNames"
