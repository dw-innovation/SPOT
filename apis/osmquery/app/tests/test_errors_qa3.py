"""A query the API cannot run is a 400 that says why, not a 500 "can't execute an empty query".

The query builders used to catch every exception, print it and return None; the database then
refused the empty query and the client got a 500 with no reason. Now a value the builder cannot
convert raises `SpotQueryError` ("invalidDistance: ..."), /validate-spot-query finds it before
anything is built, and an unexpected error is a JSON 500 "internalError".
"""

import copy

import pytest
from flask import Flask, g

from lib.constructor import construct_query_from_graph
from lib.ctes.construct_cluster import construct_cluster_cte
from lib.errors import SpotQueryError
from lib.utils import distance_to_meters, filter_value
from tests.conftest import BENCHES, BOX, CAFE, PHARMACY

BUILDING = {"id": 2, "type": "nwr", "name": "building",
            "filters": [{"and": [{"key": "building", "operator": "=", "value": "yes"},
                                 {"key": "height", "operator": ">", "value": "20 m"}]}]}


def query(*nodes, edges=None, area=BOX):
    return {"area": copy.deepcopy(area), "nodes": copy.deepcopy(list(nodes)), "edges": edges or []}


def near(value):
    return query(CAFE, PHARMACY, edges=[{"source": 0, "target": 1, "type": "distance", "value": value}])


def spaced(value):
    return query({**BENCHES, "maxDistance": value})


def measured(value):
    node = copy.deepcopy(BUILDING)
    node["filters"][0]["and"][1]["value"] = value
    return query(node)


# Each of these passed /validate-spot-query and then failed at /run-spot-query as a 500
# "can't execute an empty query" (checked on the local stack before the change). "2 kilometres"
# was one of them; it is a distance now (tests/test_distances_qa2.py).
UNRUNNABLE = {
    "distance in minutes": near("5 minutes"),
    "negative distance": near("-200 m"),
    "distance with a word first": near("about 200 m"),
    "distance as a placeholder": near("***numeric***"),
    "cluster spacing in words": spaced("a few metres"),
    "height compared with a word": measured("tall"),
    "height with an unknown unit": measured("20 storeys"),
}


@pytest.mark.parametrize("text", ["5 minutes", "about 200 m", "-5 m", "***any***", "1.2.3 m", "", None, True])
def test_distance_parser_raises_a_typed_error(text):
    with pytest.raises(SpotQueryError) as caught:
        distance_to_meters(text)
    assert caught.value.code == "invalidDistance"
    assert str(caught.value).startswith("invalidDistance: ")
    assert isinstance(caught.value, ValueError)  # every route answers ValueError with a 400


@pytest.mark.parametrize("text, metres", [("200 m", "200.0"), ("0.2km", "200.0"), ("100", "100.0"), (50, "50.0")])
def test_distance_parser_still_reads_distances(text, metres):
    assert distance_to_meters(text) == metres


def test_filter_value_converts_only_lengths_and_comparisons():
    assert filter_value({"key": "amenity", "operator": "=", "value": "cafe"}) == "cafe"
    assert filter_value({"key": "height", "operator": ">", "value": "20 m"}) == "20.0"
    with pytest.raises(SpotQueryError):
        filter_value({"key": "height", "operator": "<", "value": "tall"})


@pytest.fixture
def request_area():
    with Flask("test").app_context():
        g.utm = 32632
        g.area = {"type": "bbox", "bbox": BOX["bbox"]}
        yield


@pytest.mark.parametrize("name", list(UNRUNNABLE))
def test_the_builder_raises_instead_of_returning_nothing(request_area, name):
    with pytest.raises(SpotQueryError) as caught:
        construct_query_from_graph(copy.deepcopy(UNRUNNABLE[name]))
    assert caught.value.code == "invalidDistance"


def test_the_cluster_builder_names_the_cluster(request_area):
    with pytest.raises(SpotQueryError) as caught:
        construct_cluster_cte({**BENCHES, "maxDistance": "a few metres"})
    assert "maxDistance of the cluster 'bench'" in str(caught.value)


def test_a_valid_query_still_builds(request_area):
    assert construct_query_from_graph(near("200 m")) is not None


@pytest.mark.parametrize("name", list(UNRUNNABLE))
def test_validate_finds_it_before_anything_runs(client, name):
    answer = client.post("/validate-spot-query", json=UNRUNNABLE[name])
    assert answer.status_code == 400
    body = answer.get_json()
    assert body["errorType"] == "spot_queryInvalid"
    assert body["message"].startswith("invalidDistance: ")


@pytest.mark.parametrize("route", ["/run-spot-query", "/get-pg-query"])
@pytest.mark.parametrize("name", list(UNRUNNABLE))
def test_run_routes_answer_400_with_the_reason(client, route, name):
    answer = client.post(route, json=UNRUNNABLE[name])
    assert answer.status_code == 400
    body = answer.get_json()
    assert body == {"status": "error", "errorType": "spot_queryInvalid", "message": body["message"]}
    assert body["message"].startswith("invalidDistance: ")


def test_the_message_says_where(client):
    message = client.post("/validate-spot-query", json=near("5 minutes")).get_json()["message"]
    assert message == ("invalidDistance: '5 minutes' is a travel time; SPOT searches by distance "
                       "(m, km, ft, mi) (the distance between 'cafe' and 'pharmacy')")
    message = client.post("/validate-spot-query", json=measured("tall")).get_json()["message"]
    assert "(the filter height > of 'building')" in message


def test_an_unexpected_error_is_a_json_500_that_hides_internals(client, monkeypatch):
    import app as app_module

    def broken(spot_query):
        raise KeyError("some internal detail")

    monkeypatch.setattr(app_module.constructor, "construct_query_from_graph", broken)
    answer = client.post("/get-pg-query", json=near("200 m"))
    assert answer.status_code == 500
    body = answer.get_json()
    assert body["errorType"] == "internalError"
    assert "some internal detail" not in body["message"]


@pytest.mark.parametrize("method, route, code, error_type", [
    ("get", "/run-spot-query", 405, "methodNotAllowed"),
    ("post", "/no-such-route", 404, "notFound"),
])
def test_flask_errors_are_json_too(client, method, route, code, error_type):
    answer = getattr(client, method)(route)
    assert answer.status_code == code
    assert answer.get_json()["errorType"] == error_type


def test_a_body_that_is_not_json_is_a_json_400(client):
    answer = client.post("/validate-spot-query", data="{not json", content_type="application/json")
    assert answer.status_code == 400
    assert answer.get_json()["status"] == "error"
