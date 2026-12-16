"""The end-to-end benchmark's gold IMRs as regression cases.

`tests/data/gold_imrs.jsonl` holds the 165 hand-written gold IMRs of the benchmark (the
benchmark, `e2e/cases/{dev,heldout,dialogues}.jsonl`, field `gold.imr`;
id, category and IMR only). Every one must stay a valid draft, and, with its named area
swapped for the test box, validate, build and run without an error. Whether they return the
right OSM ids on real data is the benchmark's `python -m e2e gold check`.
"""

import copy
import json
from pathlib import Path

import pytest

from lib.imr_schema import check_resolved
from tests.pg_fixture import BOX

GOLD = [json.loads(line) for line in (Path(__file__).parent / "data" / "gold_imrs.jsonl").open(encoding="utf-8")]
IDS = [case["id"] for case in GOLD]


def in_box(imr):
    out = copy.deepcopy(imr)
    out["area"] = {"type": "bbox", "bbox": BOX}
    return out


def test_the_set_is_complete():
    assert len(GOLD) == 165 and len(set(IDS)) == 165
    categories = {case["category"] for case in GOLD}
    assert {"cluster", "contains", "distance_unit", "height_compare", "dialogue"} <= categories


@pytest.mark.parametrize("case", GOLD, ids=IDS)
def test_each_gold_imr_validates(client, case):
    answer = client.post("/validate-spot-query", json=case["imr"])
    assert answer.status_code == 200, answer.get_json()
    check_resolved(in_box(case["imr"]))


@pytest.mark.parametrize("case", GOLD, ids=IDS)
def test_each_gold_imr_builds_and_runs(db_client, case):
    imr = in_box(case["imr"])
    sql_answer = db_client.post("/get-pg-query", json=imr)
    assert sql_answer.status_code == 200, sql_answer.get_json()

    answer = db_client.post("/run-spot-query", json=imr)
    assert answer.status_code == 200, answer.get_json()
    body = answer.get_json()
    names = {node["name"] for node in case["imr"]["nodes"]}
    assert set(body["sets"]["stats"]) <= names
