"""Flexible areas (imr.v2): a circle around a point, a band along a line, several areas at
once, and counting first instead of the fixed size cap.

The schema tests need no database; the `db_` tests run on the invented features of
`tests/pg_fixture.py` (cafe 101 at 7.0050/50.0050, cafe 102 at 7.0150/50.0050, cafe 103 at
7.0105/50.0080, pharmacy 201 about 72 m east of cafe 101).
"""

import copy
import json
from pathlib import Path

import psycopg2.errors
import pytest
from jsonschema.exceptions import ValidationError

from lib import area_kinds, imr_schema
from tests.conftest import CAFE as PLAIN_CAFE
from tests.pg_fixture import WEST
from tests.test_db_queries import CAFE, PHARMACY, found, run

GOLD = [json.loads(line) for line in (Path(__file__).parent / "data" / "gold_imrs.jsonl").open(encoding="utf-8")]

AROUND_101 = {"type": "circle", "value": "Testcafe Eins", "center": [7.0050, 50.0050], "radius": "50 m"}
AROUND_102 = {"type": "circle", "value": "Zweites Cafe", "center": [7.0150, 50.0050], "radius": "50 m"}
# a street along the latitude of cafes 101 and 102 (cafe 103 is about 330 m north of it)
STREET = {"type": "LineString", "coordinates": [[7.0000, 50.0050], [7.0200, 50.0050]]}
ALONG_STREET = {"type": "along", "value": "Invented Street", "geometry": STREET, "radius": "20 m"}


def valid(check, area, nodes=None):
    try:
        check({"area": copy.deepcopy(area), "nodes": copy.deepcopy(nodes or [PLAIN_CAFE])})
        return True
    except ValidationError:
        return False


# --------------------------------------------------------------------------------------------- #
# The schema


def test_the_schema_is_v2():
    assert imr_schema.SCHEMA["$id"] == "urn:spot:imr:v2"
    assert imr_schema.SCHEMA_FILE.name == "imr.v2.json"


def test_every_v1_document_is_a_v2_document():
    # the migration from v1 to v2 is no rewrite: the 165 gold IMRs (drafts) pass as they are
    assert len(GOLD) >= 160
    for case in GOLD:
        imr_schema.check_draft(case["imr"])


@pytest.mark.parametrize("area", [AROUND_101, ALONG_STREET, {"type": "areas", "areas": [AROUND_101, ALONG_STREET]},
                                  {"type": "areas", "areas": [{"type": "area", "value": "W", "geometry": WEST},
                                                              AROUND_102]}],
                         ids=["circle", "along", "two kinds", "outline and circle"])
def test_the_new_kinds_resolved(area):
    assert valid(imr_schema.check_resolved, area)
    assert valid(imr_schema.check_draft, area)


@pytest.mark.parametrize("area", [
    {"type": "circle", "value": "Bonn Hauptbahnhof", "radius": "2 km"},
    {"type": "along", "value": "Rhein", "radius": "500 m"},
    {"type": "areas", "areas": [{"type": "area", "value": "Bonn"}, {"type": "area", "value": "Siegburg"}]},
], ids=["circle by name", "along by name", "several by name"])
def test_by_name_they_are_drafts(area):
    assert valid(imr_schema.check_draft, area)
    assert not valid(imr_schema.check_resolved, area)


@pytest.mark.parametrize("area", [
    {"type": "circle", "center": [7.0, 50.0]},                          # no radius
    {"type": "circle", "radius": "1 km"},                                # neither place nor centre
    {"type": "circle", "center": [7.0], "radius": "1 km"},               # not [lon, lat]
    {"type": "along", "value": "Rhein"},                                 # no radius
    {"type": "areas", "areas": [AROUND_101]},                            # only one
    {"type": "areas", "areas": [AROUND_101, {"type": "bbox", "bbox": [7, 50, 7.1, 50.1]}]},   # a box
    {"type": "areas", "areas": [AROUND_101, {"type": "areas", "areas": [AROUND_101, AROUND_102]}]},   # nested
    {"type": "square", "value": "x"},
], ids=["no radius", "no place", "bad centre", "band without radius", "one of several", "box as a part",
        "nested", "unknown kind"])
def test_what_v2_refuses(area):
    assert not valid(imr_schema.check_draft, area)


# --------------------------------------------------------------------------------------------- #
# Without a database: unresolved areas and radii


@pytest.mark.parametrize("area, text", [
    ({"type": "circle", "value": "Bonn Hauptbahnhof", "radius": "2 km"}, "the circle around 'Bonn Hauptbahnhof' has no centre"),
    ({"type": "along", "value": "Rhein", "radius": "500 m"}, "the band along 'Rhein' has no line"),
    ({"type": "areas", "areas": [AROUND_101, {"type": "area", "value": "Siegburg"}]},
     "area 2 of several, 'Siegburg', has no outline"),
])
def test_an_unresolved_new_kind_is_a_400_that_says_what_to_do(client, area, text):
    answer = client.post("/run-spot-query", json={"area": area, "nodes": [PLAIN_CAFE], "edges": []})
    assert answer.status_code == 400
    assert answer.get_json()["message"].startswith("areaNotResolved: ")
    assert text in answer.get_json()["message"]


def test_a_radius_is_read_like_a_distance():
    assert area_kinds.radius_metres({"radius": "1,5 km"}) == 1500
    assert area_kinds.radius_metres({"radius": "500 ft"}) == pytest.approx(152.4)
    for bad in ("0 m", "5 minutes", "-2 km", "near"):
        with pytest.raises(ValueError, match="invalidRadius"):
            area_kinds.radius_metres({"radius": bad})


def test_a_count_that_takes_too_long_refuses_the_area(monkeypatch):
    import app as app_module

    class Cursor:
        def execute(self, statement, *args):
            if "count(*)" in str(statement):
                raise psycopg2.errors.QueryCanceled("canceling statement due to statement timeout")

    class Connection:
        def cursor(self):
            return Cursor()

        def rollback(self):
            pass

    monkeypatch.setenv("AREA_COUNT_TIMEOUT", "1")
    with app_module.app.test_request_context():
        from flask import g
        g.area = {"type": "bbox", "bbox": [6, 50, 8, 51], "boxes": [[6, 50, 8, 51]]}
        g.utm = 32632
        with pytest.raises(area_kinds.AreaTooLarge) as refused:
            area_kinds.count_nodes(Connection(), {"nodes": [PLAIN_CAFE]}, 15000)
    assert "counting what it holds took longer than 0.001 s" in refused.value.detail


# --------------------------------------------------------------------------------------------- #
# On the database


def test_db_circle_around_a_point(db_client):
    assert found(run(db_client, [CAFE], area=AROUND_101)) == {"cafe": {"node/101"}}
    # the pharmacy is about 72 m from the centre: outside 50 m, inside 100 m
    assert found(run(db_client, [PHARMACY], area=AROUND_101)) == {}
    assert found(run(db_client, [PHARMACY], area={**AROUND_101, "radius": "100 m"})) == {"pharmacy": {"node/201"}}


def test_db_circle_echoes_its_outline(db_client):
    body = run(db_client, [CAFE], area=AROUND_101).get_json()
    outline = json.loads(body["area"]["outline"])
    assert outline["type"] == "Polygon" and len(outline["coordinates"][0]) > 100
    assert body["area"]["center"] == pytest.approx([7.0050, 50.0050])
    assert body["area"]["area_km2"] == pytest.approx(3.1416 * 0.05 ** 2, abs=0.001)


def test_db_band_along_a_line(db_client):
    assert found(run(db_client, [CAFE], area=ALONG_STREET)) == {"cafe": {"node/101", "node/102"}}


def test_db_several_areas(db_client):
    both = {"type": "areas", "areas": [AROUND_101, AROUND_102]}
    assert found(run(db_client, [CAFE], area=both)) == {"cafe": {"node/101", "node/102"}}
    # an outline (the western half: cafe 101) and a circle around cafe 102
    mixed = {"type": "areas", "areas": [{"type": "area", "value": "West", "geometry": WEST}, AROUND_102]}
    assert found(run(db_client, [CAFE], area=mixed)) == {"cafe": {"node/101", "node/102"}}


def test_db_relations_inside_a_circle(db_client):
    edge = [{"source": 0, "target": 1, "type": "distance", "value": "100 m"}]
    area = {**AROUND_101, "radius": "150 m"}
    assert found(run(db_client, [CAFE, PHARMACY], edges=edge, area=area)) == {
        "cafe": {"node/101"}, "pharmacy": {"node/201"}}


def test_db_a_bad_radius_is_a_400(db_client):
    answer = run(db_client, [CAFE], area={**AROUND_101, "radius": "5 minutes"})
    assert answer.status_code == 400 and "invalidRadius" in answer.get_json()["message"]


def test_db_a_large_area_with_few_objects_runs(db_client, monkeypatch):
    # the box of the fixture is about 1.6 km²; a cap of 1 km² made it too large before
    monkeypatch.setenv("MAX_AREA", "1")
    monkeypatch.setenv("AREA_COUNT_LIMIT", "5")
    answer = run(db_client, [CAFE])
    assert found(answer) == {"cafe": {"node/101", "node/102", "node/103"}}
    # the answer says it was counted: the size was measured above the cap
    assert answer.get_json()["counted"] == {"areaKm2": pytest.approx(1.6, abs=0.1), "counts": {"cafe": 3}}
    monkeypatch.setenv("MAX_AREA", "5000")
    assert "counted" not in run(db_client, [CAFE]).get_json()


def test_db_a_large_area_with_too_many_objects_says_how_many(db_client, monkeypatch):
    monkeypatch.setenv("MAX_AREA", "1")
    monkeypatch.setenv("AREA_COUNT_LIMIT", "2")
    answer = run(db_client, [CAFE, PHARMACY])
    body = answer.get_json()
    assert answer.status_code == 422 and body["message"] == "areaExceedsLimit"
    assert body["counts"] == {"cafe": 3, "pharmacy": 1}
    assert "more than 2 cafe" in body["detail"] and "pharmacy" not in body["detail"].split("holds")[1]
    assert body["areaKm2"] == pytest.approx(1.6, abs=0.1)


def test_db_counting_off_keeps_the_fixed_cap(db_client, monkeypatch):
    monkeypatch.setenv("MAX_AREA", "1")
    monkeypatch.setenv("AREA_COUNT", "off")
    answer = run(db_client, [CAFE])
    assert answer.status_code == 422 and answer.get_json()["message"] == "areaExceedsLimit"
    assert "counts" not in answer.get_json()


def test_db_beyond_the_outer_limit_nothing_is_counted(db_client, monkeypatch):
    monkeypatch.setenv("MAX_AREA", "1")
    monkeypatch.setenv("MAX_AREA_COUNTED", "1.5")
    answer = run(db_client, [CAFE])
    assert answer.status_code == 422 and "counts" not in answer.get_json()
