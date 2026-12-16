"""The routes on a real PostGIS database with invented features (tests/pg_fixture.py).

Skipped unless QUERY_API_TEST_DB is set (README, Tests). Each test runs a query through
/run-spot-query and compares the returned OSM ids with the features that should match.
"""

import copy

import pytest

from tests.pg_fixture import BOX, WEST

BBOX = {"type": "bbox", "bbox": BOX}


def leaf(key, value, operator="="):
    return {"key": key, "operator": operator, "value": value}


def node(node_id, name, *leaves, kind="nwr", **extra):
    return {"id": node_id, "type": kind, "name": name, "filters": [{"and": list(leaves)}], **extra}


CAFE = node(0, "cafe", leaf("amenity", "cafe"))
PHARMACY = node(1, "pharmacy", leaf("amenity", "pharmacy"))


def run(db_client, nodes, edges=None, area=BBOX, route="/run-spot-query"):
    body = {"area": copy.deepcopy(area), "nodes": copy.deepcopy(nodes), "edges": edges or []}
    return db_client.post(route, json=body)


def found(answer):
    """{set name: set of OSM ids} of a 200 answer."""
    assert answer.status_code == 200, answer.get_json()
    out = {}
    for feature in answer.get_json()["results"]["features"]:
        props = feature["properties"]
        out.setdefault(props["set_name"], set()).update(props["osm_ids"])
    return out


def test_objects_in_a_box(db_client):
    assert found(run(db_client, [CAFE])) == {"cafe": {"node/101", "node/102", "node/103"}}


def test_objects_in_a_polygon_not_its_bounding_box(db_client):
    area = {"type": "area", "value": "Invented West", "geometry": WEST}
    assert found(run(db_client, [CAFE], area=area)) == {"cafe": {"node/101"}}


def test_a_distance_relation_keeps_only_the_pairs_within_it(db_client):
    edges = [{"source": 0, "target": 1, "type": "distance", "value": "200 m"}]
    assert found(run(db_client, [CAFE, PHARMACY], edges)) == {"cafe": {"node/101"}, "pharmacy": {"node/201"}}
    # the same in kilometres; 1 km reaches cafe 102 (about 640 m) and 103 too
    edges = [{"source": 0, "target": 1, "type": "distance", "value": "1 km"}]
    assert found(run(db_client, [CAFE, PHARMACY], edges))["cafe"] == {"node/101", "node/102", "node/103"}


def test_contains(db_client):
    park = node(0, "park", leaf("leisure", "park"))
    playground = node(1, "playground", leaf("leisure", "playground"))
    edges = [{"source": 0, "target": 1, "type": "contains"}]
    assert found(run(db_client, [park, playground], edges)) == {"park": {"way/501"}, "playground": {"node/601"}}


def test_a_cluster_groups_the_close_benches(db_client):
    benches = node(0, "bench", leaf("amenity", "bench"), kind="cluster", minPoints=3, maxDistance="50 m")
    answer = run(db_client, [benches])
    features = answer.get_json()["results"]["features"]
    assert answer.status_code == 200 and len(features) == 1
    assert set(features[0]["properties"]["osm_ids"]) == {"node/301", "node/302", "node/303"}
    # four benches never come within 50 m of each other
    benches["minPoints"] = 4
    assert run(db_client, [benches]).get_json()["results"]["features"] == []


def test_a_height_comparison(db_client):
    tall = node(0, "building", leaf("building", "yes"), leaf("height", "20 m", ">"))
    assert found(run(db_client, [tall])) == {"building": {"way/402"}}


def test_a_name_match(db_client):
    named = node(0, "cafe", leaf("amenity", "cafe"), leaf("name", "testcafe", "~"))
    assert found(run(db_client, [named])) == {"cafe": {"node/101"}}


def test_a_set_over_the_limit_is_cut_and_says_so(db_client, monkeypatch):
    monkeypatch.setenv("MAX_NODES_PER_SET", "2")
    answer = run(db_client, [CAFE])
    body = answer.get_json()
    assert answer.status_code == 200 and len(body["results"]["features"]) == 2
    assert body["warnings"][0]["type"] == "maxNodesExceeded" and body["warnings"][0]["sets"] == ["cafe"]


def test_get_pg_query_returns_the_sql(db_client):
    answer = run(db_client, [CAFE], route="/get-pg-query")
    assert answer.status_code == 200
    assert "ST_Transform" in answer.get_data(as_text=True)


def test_an_area_over_the_size_limit(db_client, monkeypatch):
    monkeypatch.setenv("MAX_AREA", "1")
    monkeypatch.setenv("AREA_COUNT", "off")   # with counting first it runs
    answer = run(db_client, [CAFE])
    assert answer.status_code == 422 and answer.get_json()["message"] == "areaExceedsLimit"


# On a real database: before, these reached PostgreSQL as an empty query and came back as
# a 500 "can't execute an empty query".
@pytest.mark.parametrize("nodes, edges", [
    ([CAFE, PHARMACY], [{"source": 0, "target": 1, "type": "distance", "value": "5 minutes"}]),
    ([CAFE, PHARMACY], [{"source": 0, "target": 1, "type": "distance", "value": "-200 m"}]),
    ([node(0, "bench", leaf("amenity", "bench"), kind="cluster", minPoints=3, maxDistance="a few metres")], []),
    ([node(0, "building", leaf("building", "yes"), leaf("height", "tall", ">"))], []),
], ids=["minutes", "negative", "cluster spacing in words", "height in words"])
def test_a_value_the_query_cannot_use_is_a_400_with_the_reason(db_client, nodes, edges):
    answer = run(db_client, nodes, edges)
    assert answer.status_code == 400
    assert answer.get_json()["message"].startswith("invalidDistance: ")


def test_the_connection_is_fine_after_a_failed_request(db_client):
    run(db_client, [CAFE, PHARMACY], [{"source": 0, "target": 1, "type": "distance", "value": "5 minutes"}])
    assert found(run(db_client, [CAFE]))["cafe"] == {"node/101", "node/102", "node/103"}


# A decimal comma used to be read as the end of the number ("0,2 km" = 0 m), so these
# found nothing.
def test_a_distance_with_a_decimal_comma(db_client):
    edges = [{"source": 0, "target": 1, "type": "distance", "value": "0,2 km"}]
    assert found(run(db_client, [CAFE, PHARMACY], edges)) == {"cafe": {"node/101"}, "pharmacy": {"node/201"}}


def test_a_cluster_spacing_with_a_decimal_comma(db_client):
    benches = node(0, "bench", leaf("amenity", "bench"), kind="cluster", minPoints=3, maxDistance="0,05 km")
    features = run(db_client, [benches]).get_json()["results"]["features"]
    assert len(features) == 1
    assert set(features[0]["properties"]["osm_ids"]) == {"node/301", "node/302", "node/303"}


def test_a_distance_in_feet_and_british_kilometres(db_client):
    # about 73 m between cafe 101 and the pharmacy: 300 feet (91 m) reach it, 200 feet (61 m) do not
    near = [{"source": 0, "target": 1, "type": "distance", "value": "300 feet"}]
    assert found(run(db_client, [CAFE, PHARMACY], near))["cafe"] == {"node/101"}
    near[0]["value"] = "200 feet"
    assert found(run(db_client, [CAFE, PHARMACY], near)) == {}
    near[0]["value"] = "1 kilometre"
    assert found(run(db_client, [CAFE, PHARMACY], near))["cafe"] == {"node/101", "node/102", "node/103"}
