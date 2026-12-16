"""`GET /bundles` serves the one tag list (ids, names, descriptors,
tags, the list's version), `GET /bundles/{id}` one bundle; both are read-only and behind the
service token like every route but /health.

Before: the list was in no endpoint; the tag editor read its own copy in another repository.
No Elasticsearch and no model here: the list is a file.
"""

import json

import pytest
from fastapi.testclient import TestClient

import main
import service_auth
from search_engine import bundle_sheet

A = "5af6d756-4294-4c76-879d-50fc559dcb8c"
B = "1cb186c8-c9a7-4fb1-88c4-156c7e0171a6"
LIST = (",".join(bundle_sheet.COLUMNS) + "\n"
        f'{A},cafe|Coffee shop,point,core,"amenity=cafe, shop=coffee"\n'
        f"{B},height|tall,,prop,height>***numeric***\n")


@pytest.fixture
def client(tmp_path, monkeypatch):
    path = tmp_path / "list.csv"
    path.write_text(LIST, encoding="utf-8")
    monkeypatch.setenv("BUNDLE_LIST", str(path))
    main._BUNDLE_LIST.update(stamp=None, list=None, by_id=None)
    return TestClient(main.app, raise_server_exceptions=False), path


def test_the_list_has_every_bundle_with_its_version(client):
    http, path = client
    answer = http.get("/bundles")
    assert answer.status_code == 200
    body = answer.json()
    assert body["count"] == 2 and body["version"] == bundle_sheet.version(path)
    assert answer.headers["etag"] == f'"{body["version"]}"'
    assert body["bundles"][0] == {
        "id": A, "name": "cafe", "descriptors": ["cafe", "coffee shop"], "tags": "amenity=cafe, shop=coffee",
        "imr": [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"},
                        {"key": "shop", "operator": "=", "value": "coffee"}]}],
        "area_point": "point", "core_prop": "core", "row": 2}
    assert body["bundles"][1]["core_prop"] == "prop" and body["bundles"][1]["area_point"] == ""


def test_the_filters_are_the_ones_the_index_file_holds(client):
    http, path = client
    _, text = bundle_sheet.convert(path)
    index = {row["cluster_id"]: row["imr"] for row in map(json.loads, text.splitlines())}
    assert {b["id"]: b["imr"] for b in http.get("/bundles").json()["bundles"]} == index


def test_the_same_version_gives_304(client):
    http, _ = client
    etag = http.get("/bundles").headers["etag"]
    again = http.get("/bundles", headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.content == b""
    assert http.get("/bundles", headers={"If-None-Match": '"other"'}).status_code == 200


def test_a_changed_file_is_read_again(client):
    http, path = client
    first = http.get("/bundles").json()["version"]
    path.write_text(LIST.replace("cafe|Coffee shop", "cafe|coffee shop|bistro"), encoding="utf-8")
    second = http.get("/bundles").json()
    assert second["version"] != first and second["bundles"][0]["descriptors"][-1] == "bistro"


def test_one_bundle_by_id_and_404_for_an_unknown_one(client):
    http, path = client
    one = http.get(f"/bundles/{B}")
    assert one.status_code == 200 and one.json()["name"] == "height"
    assert one.json()["version"] == bundle_sheet.version(path)
    missing = http.get("/bundles/00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404 and missing.json()["errorType"] == "bundleNotFound"


def test_a_broken_list_is_a_503_not_a_wrong_list(client):
    http, path = client
    path.write_text(LIST + "not-a-uuid,bank,point,core,amenity=bank\n", encoding="utf-8")
    answer = http.get("/bundles")
    assert answer.status_code == 503 and answer.json()["errorType"] == "bundleListUnavailable"
    path.unlink()
    assert http.get("/bundles").status_code == 503


def test_read_only(client):
    http, _ = client
    assert http.post("/bundles", json={}).status_code == 405
    assert http.put(f"/bundles/{A}", json={}).status_code == 405
    assert http.delete(f"/bundles/{A}").status_code == 405


def test_behind_the_service_token(client, monkeypatch):
    http, _ = client
    secret = "a-secret-for-the-tests-only"
    monkeypatch.setenv("SERVICE_AUTH", "on")
    monkeypatch.setenv("SERVICE_TOKEN_SECRET", secret)
    assert http.get("/bundles").status_code == 401
    assert http.get(f"/bundles/{A}").status_code == 401
    for scope in ("service", "monitor"):
        token = service_auth.mint(secret, sub="editor", scope=scope)
        assert http.get("/bundles", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_the_repository_list_is_served_whole():
    main._BUNDLE_LIST.update(stamp=None, list=None, by_id=None)
    listed = main.current_bundle_list()["list"]
    report, _ = bundle_sheet.convert(bundle_sheet.SHEET, strict=True)
    assert listed["count"] == len(report.bundles) == len({b["id"] for b in listed["bundles"]})


def test_the_image_carries_the_list_it_serves():
    dockerfile = (bundle_sheet.ROOT.parents[1] / "Dockerfile").read_text()
    assert "COPY data/tagsearch/datasets/SPOT_OSM-tag-bundles.csv /app/datasets/SPOT_OSM-tag-bundles.csv" in dockerfile
    assert "ENV BUNDLE_LIST=/app/datasets/SPOT_OSM-tag-bundles.csv" in dockerfile
