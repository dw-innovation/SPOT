"""A golden set for a running tag search: skipped unless TAG_SEARCH_TEST_URL is set.

    TAG_SEARCH_TEST_URL=http://127.0.0.1:5810 python -m pytest -q tests/test_live_search.py

The service must hold the index of `datasets/imr-tag-search-indices.jsonl`. Every descriptor is
in one bundle only, so a descriptor must find its own bundle first; 200 of them are drawn (a fixed
seed). The invented phrases below are plural and upper-case forms of common descriptors.
No user's words are in this file.
"""

import json
import os
import random
import urllib.error
import urllib.parse
import urllib.request

import pytest

from app.search_engine.bundle_sheet import INDEX_FILE

URL = os.getenv("TAG_SEARCH_TEST_URL", "").rstrip("/")
pytestmark = pytest.mark.skipif(not URL, reason="TAG_SEARCH_TEST_URL is not set")

# invented phrase -> a descriptor of the bundle it must find first
GOLDEN = {
    "pharmacies": "pharmacy", "CAFES": "cafe", "bus stops": "bus stop", "Supermarkets": "supermarket",
    "playgrounds": "playground", "post offices": "post office", "Schools": "school",
    "public toilets": "public toilet", "petrol stations": "petrol station", "Hospitals": "hospital",
    "train stations": "train station", "BAKERIES": "bakery",
}


def headers():
    """The service token: signed with TAG_SEARCH_TEST_SECRET when it is set (the service
    checks one), nothing otherwise (a service run with SERVICE_AUTH=off)."""
    secret = os.getenv("TAG_SEARCH_TEST_SECRET", "")
    if not secret:
        return {}
    from app import service_auth

    return {"Authorization": "Bearer " + service_auth.mint(secret, "live-test")}


def get(path, **params):
    request = urllib.request.Request(f"{URL}{path}?{urllib.parse.urlencode(params)}", headers=headers())
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def bundles():
    rows = [json.loads(line) for line in INDEX_FILE.read_text(encoding="utf-8").splitlines()]
    return {row["key"]: row["cluster_id"] for row in rows}


def test_the_service_is_up():
    status, body = get("/health")
    assert status == 200, body


def test_each_drawn_descriptor_finds_its_own_bundle_first():
    by_descriptor = bundles()
    drawn = random.Random(14).sample(sorted(by_descriptor), 200)
    wrong = []
    for descriptor in drawn:
        status, hits = get("/search_osm_tag_v2", word=descriptor, limit=1)
        assert status == 200
        if not hits or hits[0]["cluster_id"] != by_descriptor[descriptor]:
            wrong.append((descriptor, hits[0]["name"] if hits else None))
    assert wrong == []


@pytest.mark.parametrize("phrase,descriptor", sorted(GOLDEN.items()))
def test_invented_phrases_find_their_bundle(phrase, descriptor):
    status, hits = get("/search_osm_tag_v2", word=phrase, limit=1)
    assert status == 200 and hits
    assert hits[0]["cluster_id"] == bundles()[descriptor], hits[0]["name"]


def test_input_checks_hold_on_the_service():
    assert get("/search_osm_tag_v2", word="   ", limit=1) == (200, [])
    status, body = get("/search_osm_tag_v2", word="cafe", limit=51)
    assert status == 422 and body["errorType"] == "invalidInput"
