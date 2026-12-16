"""One versioned IMR schema (schemas/imr.v2.json) in two forms, used by the routes."""

import copy

import pytest
from jsonschema.exceptions import ValidationError

from lib import imr_schema
from tests.conftest import BENCHES, BOX, CAFE, PHARMACY, POLYGON


def query(area, *nodes, edges=None):
    out = {"area": copy.deepcopy(area), "nodes": copy.deepcopy(list(nodes or [CAFE]))}
    if edges is not None:
        out["edges"] = edges
    return out


def valid(check, data):
    try:
        check(data)
        return True
    except ValidationError:
        return False


def test_the_schema_is_versioned():
    assert imr_schema.SCHEMA["$id"] == "urn:spot:imr:v2"
    assert imr_schema.SCHEMA_FILE.name == "imr.v2.json"


@pytest.mark.parametrize("area", [POLYGON, BOX], ids=["polygon", "box"])
def test_a_resolved_query_passes_both_forms(area):
    data = query(area, CAFE, PHARMACY, edges=[{"source": 0, "target": 1, "type": "distance", "value": "200 m"}])
    assert valid(imr_schema.check_resolved, data)
    assert valid(imr_schema.check_draft, data)


@pytest.mark.parametrize("area", [{"type": "area", "value": "Bonn"}, {"type": "bbox"}],
                         ids=["area by name", "bbox without its box"])
def test_an_unresolved_area_is_a_draft_but_cannot_run(area):
    assert valid(imr_schema.check_draft, query(area))
    assert not valid(imr_schema.check_resolved, query(area))


def test_a_named_area_needs_a_name_or_an_outline():
    assert not valid(imr_schema.check_draft, query({"type": "area"}))
    assert not valid(imr_schema.check_draft, query({"type": "area", "value": ""}))
    assert valid(imr_schema.check_draft, query({"type": "area", "geometry": POLYGON["geometry"]}))


def test_an_outline_needs_type_and_coordinates():
    assert not valid(imr_schema.check_resolved, query({"type": "area", "value": "x", "geometry": {}}))


def test_fields_the_services_send_are_part_of_the_contract():
    node = {**CAFE, "display_name": "cafes"}
    edges = [{"source": 0, "target": 1, "type": "distance", "value": "200 m", "spatial_term": "near"},
             {"source": 1, "target": 0, "type": "contains", "spatial_term": "in"}]
    data = query(POLYGON, node, PHARMACY, edges=edges)
    assert valid(imr_schema.check_resolved, data)
    for path in (("definitions", "NWR"), ("definitions", "Cluster")):
        assert "display_name" in imr_schema.SCHEMA[path[0]][path[1]]["properties"]
    for edge in ("DistanceEdge", "ContainsEdge"):
        assert "spatial_term" in imr_schema.SCHEMA["definitions"][edge]["properties"]


def test_a_spatial_term_of_any_type_passes():
    # the NLP's YAML reading makes "on" a boolean; the query ignores the term, so it runs
    edge = {"source": 0, "target": 1, "type": "distance", "value": "100 m", "spatial_term": True}
    assert valid(imr_schema.check_resolved, query(BOX, CAFE, PHARMACY, edges=[edge]))


def test_a_cluster_query_passes():
    assert valid(imr_schema.check_resolved, query(BOX, BENCHES))


def test_rules_of_today_still_hold():
    assert not valid(imr_schema.check_draft, {"area": "Bonn", "nodes": [CAFE]})
    assert not valid(imr_schema.check_draft, {**query(BOX), "edges": None})
    wrong_operator = copy.deepcopy(CAFE)
    wrong_operator["filters"][0]["or"][0]["operator"] = "!="
    assert not valid(imr_schema.check_draft, query(BOX, wrong_operator))
    no_value = [{"source": 0, "target": 1, "type": "distance"}]
    assert not valid(imr_schema.check_draft, query(BOX, CAFE, PHARMACY, edges=no_value))


# The routes: validate takes the draft, run and get-pg-query the resolved form.

def test_validate_route_takes_a_draft(client):
    answer = client.post("/validate-spot-query", json=query({"type": "area", "value": "Bonn"}))
    assert answer.status_code == 200, answer.get_json()


@pytest.mark.parametrize("route", ["/run-spot-query", "/get-pg-query"])
@pytest.mark.parametrize("area,word", [({"type": "area", "value": "Bonn"}, "geometry"),
                                       ({"type": "bbox"}, "bbox")], ids=["area", "bbox"])
def test_run_routes_say_what_is_missing_from_the_area(client, route, area, word):
    # before: 422 areaInvalid with the bare KeyError ('geometry')
    answer = client.post(route, json=query(area))
    assert answer.status_code == 400
    body = answer.get_json()
    assert word in (body.get("message") or body.get("error"))
