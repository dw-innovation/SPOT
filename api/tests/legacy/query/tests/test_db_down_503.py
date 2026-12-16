"""A database that is down is a 503 `databaseUnavailable`, not a 500 that looks like a
bug of this API; a query the database refused stays a 500 `databaseError`; a pooled connection that
replaces a dead one is checked, and a pool that has only dead ones fails at once."""

import psycopg2
import psycopg2.pool
import pytest

from lib import database
from tests.test_connections_qa18 import Connection, Pool

BOX = [6.9, 50.9, 7.05, 50.97]
BODY = {"area": {"type": "bbox", "bbox": BOX},
        "nodes": [{"id": 0, "type": "nwr", "name": "cafe",
                   "filters": [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"}]}]}], "edges": []}


@pytest.mark.parametrize("route", ["/run-spot-query", "/get-pg-query"])
@pytest.mark.parametrize("error", [
    psycopg2.OperationalError("connection refused: could not connect to server at 10.1.2.3"),
    psycopg2.InterfaceError("connection already closed"),
    psycopg2.pool.PoolError("connection pool exhausted"),
])
def test_a_database_that_is_down_is_a_503(client, monkeypatch, route, error):
    import app as app_module

    def fail(db, *args):
        raise error

    monkeypatch.setattr(app_module, "check_area_surface", fail)
    monkeypatch.setattr(app_module, "get_spots", fail)
    answer = client.post(route, json=BODY)
    assert answer.status_code == 503
    body = answer.get_json()
    assert body["errorType"] == "databaseUnavailable"
    assert "10.1.2.3" not in answer.get_data(as_text=True)  # the error's text is not sent


def test_a_query_the_database_refused_stays_a_500(client, monkeypatch):
    import app as app_module

    def fail(db, *args):
        raise psycopg2.ProgrammingError("syntax error")

    monkeypatch.setattr(app_module, "check_area_surface", fail)
    answer = client.post("/run-spot-query", json=BODY)
    assert answer.status_code == 500 and answer.get_json()["errorType"] == "databaseError"


def test_a_connection_that_cannot_be_made_before_the_route_is_a_503(client, monkeypatch):
    import app as app_module

    def down():
        raise psycopg2.OperationalError("could not connect to server")

    monkeypatch.setattr(app_module, "get_db", down)
    answer = client.post("/run-spot-query", json=BODY)
    assert answer.status_code == 503 and answer.get_json()["errorType"] == "databaseUnavailable"


def test_the_replacement_for_a_dead_connection_is_checked_too(monkeypatch):
    import app as app_module

    dead1, dead2, fresh = Connection(alive=False), Connection(alive=False), Connection()
    pool = Pool([dead1, dead2, fresh])
    monkeypatch.setattr(database, "db_pool", pool)
    with app_module.app.app_context():
        assert database.get_db() is fresh
        database.close_db()
    assert pool.returned[:2] == [(dead1, True), (dead2, True)]


def test_a_pool_of_dead_connections_fails_at_once_with_an_operational_error(monkeypatch):
    import app as app_module

    pool = Pool([Connection(alive=False) for _ in range(3)])
    monkeypatch.setattr(database, "db_pool", pool)
    with app_module.app.app_context():
        with pytest.raises(psycopg2.OperationalError):
            database.get_db()
