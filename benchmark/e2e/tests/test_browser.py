"""The browser smoke run's parts that need no browser: the Nominatim stand-in and the frontend's settings
(e2e/browser.py)."""

import json

from e2e import browser
from e2e.config import Settings
from e2e.geocode import GeocodeCache


def test_nominatim_stand_in_answers_from_the_cache(tmp_path):
    cache = GeocodeCache(tmp_path)
    cache.store("Bonn", [{"display_name": "Bonn", "geojson": {"type": "Polygon", "coordinates": []}}])
    status, body = browser.nominatim_answer(cache, f"{browser.NOMINATIM}?q=bonn&format=json")
    assert status == 200 and json.loads(body)[0]["display_name"] == "Bonn"
    status, body = browser.nominatim_answer(cache, f"{browser.NOMINATIM}?q=Nowhere")
    assert status == 404 and "not in the geocode cache" in body


def test_frontend_settings_keep_everything_local():
    env = browser.frontend_env(Settings())
    assert env["SPOT_TEST_SIGN_IN"] == "1" and env["NODE_ENV"] == "development"
    # FE1: no proxy any more, the frontend signs its calls with the stack's secret itself
    assert env["OSM_API"] == Settings().query and len(env["SERVICE_TOKEN_SECRET"]) >= 16
    outside = [v for k, v in env.items() if v.startswith("http") and "127.0.0.1" not in v]
    assert all(".invalid" in v for v in outside), outside
