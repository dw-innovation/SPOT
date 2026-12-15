"""The service token, the area size, the text of a database error and three small things."""

import copy
import subprocess
import sys
import time
from pathlib import Path

import psycopg2
import pytest

import service_auth
from lib.utils import split_box
from tests.conftest import BOX, CAFE
from tests.test_db_queries import found, run
from tests.pg_fixture import WEST

APP = Path(__file__).resolve().parents[1]
SECRET = "invented-secret-0123456789"
BODY = {"area": BOX, "nodes": [CAFE], "edges": []}


@pytest.fixture
def closed(client, monkeypatch):
    monkeypatch.setenv("SERVICE_AUTH", "on")
    monkeypatch.setenv("SERVICE_TOKEN_SECRET", SECRET)
    return client


def bearer(**kw):
    return {"Authorization": "Bearer " + service_auth.mint(SECRET, **kw)}


def test_no_token_is_a_401_on_every_route(closed):
    for route in ("/validate-spot-query", "/run-spot-query", "/get-pg-query"):
        answer = closed.post(route, json=BODY)
        assert answer.status_code == 401 and answer.get_json()["errorType"] == "unauthenticated", route


def test_bad_tokens_are_a_401(closed):
    for header in ("Bearer nonsense", "Basic abc"):
        assert closed.post("/validate-spot-query", json=BODY, headers={"Authorization": header}).status_code == 401
    other = {"Authorization": "Bearer " + service_auth.mint("another-secret-0123456789")}
    assert closed.post("/validate-spot-query", json=BODY, headers=other).status_code == 401
    old = {"Authorization": "Bearer " + service_auth.mint(SECRET, ttl=10, now=time.time() - 100)}
    assert closed.post("/validate-spot-query", json=BODY, headers=old).status_code == 401


def test_a_signature_with_a_non_ascii_character_is_a_401_not_a_500(closed):
    # Headers are read as latin-1: a byte like 0xE9 in the signature made compare_digest raise
    # TypeError, a 500 whose traceback can hold the secret.
    for token in ("eyJhbGciOiJIUzI1NiJ9.e30.\u00e9", service_auth.mint(SECRET)[:-1] + "\u00e9"):
        with pytest.raises(service_auth.ServiceTokenError):
            service_auth.verify(token, SECRET)
    answer = closed.post("/validate-spot-query", json=BODY,
                         headers={"Authorization": b"Bearer eyJhbGciOiJIUzI1NiJ9.e30.\xe9".decode("latin-1")})
    assert answer.status_code == 401


def test_service_and_monitor_tokens_get_through(closed):
    for scope in ("service", "monitor"):
        answer = closed.post("/validate-spot-query", json=BODY, headers=bearer(scope=scope))
        assert answer.status_code == 200, answer.get_json()


def test_health_needs_no_token(closed):
    assert closed.get("/health").status_code in (200, 503)


def test_the_service_does_not_start_without_a_secret():
    env = {"PATH": "/usr/bin:/bin", "DATABASE_NAME": "x", "DATABASE_USER": "x", "DATABASE_PASSWORD": "x",
           "DATABASE_HOST": "x", "DATABASE_PORT": "1", "TABLE_VIEW": "planet", "TIMEOUT": "1"}
    done = subprocess.run([sys.executable, "-c", "import app"], cwd=APP, env=env, capture_output=True, text=True)
    assert done.returncode != 0 and "SERVICE_TOKEN_SECRET" in done.stderr


def test_a_json_body_with_the_wrong_content_type_is_a_415(client):
    answer = client.post("/validate-spot-query", data="x", content_type="text/plain")
    assert answer.status_code == 415 and answer.get_json()["errorType"] == "unsupportedMediaType"


@pytest.mark.parametrize("bbox", [[180, 0, 180, 10], [-180, 0, -180, 10]])
def test_a_box_of_no_width_on_the_date_line_is_refused_not_the_whole_width(bbox):
    with pytest.raises(ValueError, match="no width"):
        split_box(bbox)


def test_a_box_of_no_width_elsewhere_stays_as_it_was():
    assert split_box([7, 50, 7, 51])[0] == [[7.0, 50.0, 7.0, 51.0]]


# The text of a database error is not sent to the client
@pytest.mark.parametrize("route", ["/run-spot-query", "/get-pg-query"])
def test_a_database_error_is_not_sent(client, monkeypatch, route):
    import app as app_module

    def fail(db, *args):
        raise psycopg2.ProgrammingError('relation "secret_table" does not exist LINE 1: SELECT password FROM users')

    monkeypatch.setattr(app_module, "check_area_surface", fail)
    answer = client.post(route, json={"area": BOX, "nodes": [CAFE], "edges": []})
    assert answer.status_code == 500
    body = answer.get_json()
    assert body["errorType"] == "databaseError"
    assert "secret_table" not in answer.get_data(as_text=True) and "password" not in answer.get_data(as_text=True)


# Area measuring on a real database
BOWTIE = {"type": "Polygon", "coordinates": [[[0, 0], [30, 30], [30, 0], [0, 30], [0, 0]]]}
LINE = {"type": "LineString", "coordinates": [[-170, 0], [170, 0]]}
AREA = lambda geometry: {"type": "area", "value": "Invented", "geometry": geometry}  # noqa: E731


def test_a_bow_tie_is_measured_as_the_surface_it_covers(db_client, monkeypatch):
    # its two lobes are about 2 x 5,000,000 km2; as written, the two signed halves cancelled out
    monkeypatch.setenv("MAX_AREA", "5000")
    monkeypatch.setenv("AREA_COUNT", "off")   # the cap itself; counting first is tested elsewhere
    answer = run(db_client, [CAFE], area=AREA(BOWTIE))
    assert answer.status_code == 422 and answer.get_json()["message"] == "areaExceedsLimit"


def test_the_limit_holds_for_get_pg_query_too(db_client, monkeypatch):
    monkeypatch.setenv("MAX_AREA", "1")
    monkeypatch.setenv("AREA_COUNT", "off")
    answer = run(db_client, [CAFE], route="/get-pg-query")
    assert answer.status_code == 422 and answer.get_json()["message"] == "areaExceedsLimit"


def test_a_line_is_not_an_area(db_client):
    answer = run(db_client, [CAFE], area=AREA(LINE))
    assert answer.status_code == 422 and answer.get_json()["errorType"] == "areaInvalid"


def test_an_outline_postgis_cannot_read_is_a_422_without_its_error_text(db_client):
    broken = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0]]]}
    answer = run(db_client, [CAFE], area=AREA(broken))
    assert answer.status_code == 422 and answer.get_json()["errorType"] == "areaInvalid"
    assert "LINE 1" not in answer.get_json()["message"]


def test_a_normal_polygon_still_runs(db_client):
    assert found(run(db_client, [CAFE], area=AREA(WEST)))["cafe"]
