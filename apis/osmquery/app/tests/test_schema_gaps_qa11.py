"""Inputs the schema let through that then failed as a 500 are now a 400 with a reason."""

import copy

import pytest
from jsonschema.exceptions import ValidationError

from lib import imr_schema
from tests.conftest import BENCHES, BOX, CAFE, PHARMACY


def with_(node, **changes):
    out = copy.deepcopy(node)
    for key, value in changes.items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def query(*nodes, area=BOX, edges=None):
    out = {"area": copy.deepcopy(area), "nodes": copy.deepcopy(list(nodes))}
    if edges is not None:
        out["edges"] = edges
    return out


DISTANCE = {"source": 0, "target": 1, "type": "distance", "value": "200 m"}

# Each of these gave a 500 at /run-spot-query on the local stack (cluster_no_name also at
# /validate-spot-query); the bbox ones a 422 with the bare unpacking error.
GAPS = {
    "empty or-group": query(with_(CAFE, filters=[{"and": [CAFE["filters"][0]["or"][0], {"or": []}]}])),
    "empty and-group": query(with_(CAFE, filters=[{"or": [CAFE["filters"][0]["or"][0], {"and": []}]}])),
    "empty name": query(with_(CAFE, name="")),
    "cluster without a name": query(with_(BENCHES, name=None)),
    "fractional minPoints": query(with_(BENCHES, minPoints=2.5)),
    "negative minPoints": query(with_(BENCHES, minPoints=-1)),
    "empty maxDistance": query(with_(BENCHES, maxDistance="")),
    "empty distance": query(CAFE, PHARMACY, edges=[{**DISTANCE, "value": ""}]),
    "3-number bbox": query(CAFE, area={"type": "bbox", "bbox": [7.09, 50.73, 7.11]}),
    "5-number bbox": query(CAFE, area={"type": "bbox", "bbox": [7.09, 50.73, 7.11, 50.74, 1]}),
}


@pytest.mark.parametrize("name", list(GAPS))
def test_each_gap_fails_both_forms(name):
    for check in (imr_schema.check_draft, imr_schema.check_resolved):
        with pytest.raises(ValidationError):
            check(GAPS[name])


@pytest.mark.parametrize("route", ["/validate-spot-query", "/run-spot-query", "/get-pg-query"])
@pytest.mark.parametrize("name", list(GAPS))
def test_each_gap_is_a_400_at_every_route(client, route, name):
    answer = client.post(route, json=GAPS[name])
    assert answer.status_code == 400, (route, name, answer.status_code)


def test_no_nodes_is_a_draft_but_cannot_run(client):
    # the NLP's answer with nothing to search stays a valid draft (the benchmark reads it as a
    # refusal); running it was a 500 "syntax error at or near SELECT"
    empty = query()
    imr_schema.check_draft(empty)
    with pytest.raises(ValidationError):
        imr_schema.check_resolved(empty)
    assert client.post("/validate-spot-query", json=empty).status_code == 200
    assert client.post("/run-spot-query", json=empty).status_code == 400


def test_an_empty_box_is_a_draft_but_cannot_run():
    # the frontend's chat conversion sends "bbox": [] for the map view it fills in later
    waiting = query(CAFE, area={"type": "bbox", "bbox": []})
    imr_schema.check_draft(waiting)
    with pytest.raises(ValidationError):
        imr_schema.check_resolved(waiting)


@pytest.mark.parametrize("min_points", [1, 2, 3.0])
def test_whole_minpoints_still_pass(min_points):
    imr_schema.check_resolved(query(with_(BENCHES, minPoints=min_points)))


def test_minpoints_reach_postgis_as_an_integer(monkeypatch):
    from flask import Flask, g
    from lib.ctes import construct_cluster

    seen = {}
    real_literal = construct_cluster.sql.Literal

    def literal(value):
        seen.setdefault("values", []).append(value)
        return real_literal(value)

    monkeypatch.setattr(construct_cluster.sql, "Literal", literal)
    with Flask("test").app_context():
        g.utm = 32632
        g.area = {"type": "bbox", "bbox": BOX["bbox"]}
        assert construct_cluster.construct_cluster_cte(with_(BENCHES, minPoints=3.0)) is not None
    three = [v for v in seen["values"] if v == 3]
    assert three and all(type(v) is int for v in three)
