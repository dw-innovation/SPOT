"""The answer need not echo the whole area outline.

/run-spot-query echoes the area as read, outline included (the frontend draws it). With
RESPONSE_AREA=summary it answers type, name, centre and bounds only; the default is today's.
"""

import pytest

from tests.pg_fixture import WEST
from tests.test_db_queries import CAFE, run

AREA = {"type": "area", "value": "Invented West", "geometry": WEST}


def test_db_full_by_default(db_client, monkeypatch):
    monkeypatch.delenv("RESPONSE_AREA", raising=False)
    area = run(db_client, [CAFE], area=AREA).get_json()["area"]
    assert area["type"] == "area" and "Polygon" in area["geometry"]


def test_db_summary_of_an_outline(db_client, monkeypatch):
    monkeypatch.setenv("RESPONSE_AREA", "summary")
    area = run(db_client, [CAFE], area=AREA).get_json()["area"]
    assert set(area) == {"type", "value", "center", "bbox"}
    assert area["value"] == "Invented West"
    assert area["bbox"] == pytest.approx([7.000, 50.000, 7.010, 50.010])
    assert area["center"] == pytest.approx([7.005, 50.005])


def test_db_summary_of_a_box(db_client, monkeypatch):
    monkeypatch.setenv("RESPONSE_AREA", "summary")
    area = run(db_client, [CAFE]).get_json()["area"]
    assert area == {"type": "bbox", "bbox": [7.0, 50.0, 7.02, 50.01], "center": pytest.approx([7.01, 50.005])}
