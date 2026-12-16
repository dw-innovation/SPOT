"""Small open points, each with a test that failed before its fix."""
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import api                                            # noqa: E402
from spot_chat.policy import wording_limits           # noqa: E402

CLIENT = TestClient(api.app)


@pytest.mark.parametrize("message", [
    "a cafe in Asia Street", "pizza on Africa Avenue in Leeds", "a bar in Australia Road", "bakeries in Europe Square",
    "a shop in Europe Street, Bonn",
])
def test_a_continent_inside_a_street_name_is_not_a_too_large_area(message):
    assert "area_too_large" not in {item["category"] for item in wording_limits(message)}


@pytest.mark.parametrize("message", ["all pharmacies in Europe", "airports in Asia.", "every hotel in all of Africa"])
def test_a_continent_alone_still_is(message):
    assert "area_too_large" in {item["category"] for item in wording_limits(message)}


def test_a_wrong_body_without_the_key_is_a_401_not_a_422(monkeypatch):
    monkeypatch.setattr(api, "API_KEY", "secret")
    bad = {"message": "x" * (api.MAX_MESSAGE_CHARS + 1)}
    assert CLIENT.post("/chat", json=bad).status_code == 401
    assert CLIENT.post("/validate", json={"nope": 1}).status_code == 401
    assert CLIENT.post("/chat", json=bad, headers={"X-API-Key": "secret"}).status_code == 422
