"""Settings for importing the app, a client without a database, and one with a throw-away PostGIS.

`client` stubs the database: for the checks that come before any query. `db_client` runs the
routes on a real PostGIS database with invented features (`tests/pg_fixture.py`); its tests
are skipped unless QUERY_API_TEST_DB names a server where they may create a database.
"""

import json
import os
import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

for name, value in {
    "DATABASE_NAME": "invented", "DATABASE_USER": "invented", "DATABASE_PASSWORD": "invented",
    "DATABASE_HOST": "127.0.0.1", "DATABASE_PORT": "9", "TABLE_VIEW": "planet",
    "SERVICE_TOKEN_SECRET": "invented-secret-0123456789", "TIMEOUT": "1000", "SERVICE_AUTH": "off",
}.items():
    os.environ.setdefault(name, value)


class _NoDatabase:
    """Stands in for the connection: any use beyond opening a cursor fails the test."""

    def cursor(self, *args, **kwargs):
        return object()


@pytest.fixture
def client(monkeypatch):
    """A test client whose routes never reach a database: the checks under test come first."""
    import app as app_module

    monkeypatch.setattr(app_module, "initialize_connection_pool", lambda config: None)
    monkeypatch.setattr(app_module, "get_db", lambda: _NoDatabase())
    app_module.app.config["TESTING"] = True
    return app_module.app.test_client()


CAFE = {"id": 0, "type": "nwr", "name": "cafe",
        "filters": [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"}]}]}
PHARMACY = {"id": 1, "type": "nwr", "name": "pharmacy",
            "filters": [{"or": [{"key": "amenity", "operator": "=", "value": "pharmacy"}]}]}
BENCHES = {"id": 0, "type": "cluster", "name": "bench", "minPoints": 3, "maxDistance": "50 m",
           "filters": [{"or": [{"key": "amenity", "operator": "=", "value": "bench"}]}]}
BOX = {"type": "bbox", "bbox": [7.09, 50.73, 7.11, 50.74]}
POLYGON = {"type": "area", "value": "Invented Town",
           "geometry": {"type": "Polygon", "coordinates": [[[7.09, 50.73], [7.11, 50.73], [7.11, 50.74],
                                                           [7.09, 50.74], [7.09, 50.73]]]}}


@pytest.fixture(scope="session")
def test_database():
    """The connection settings of a throw-away database with the invented features."""
    from tests import pg_fixture

    dsn = pg_fixture.admin_dsn()
    if not dsn:
        pytest.skip(f"set {pg_fixture.ENV} to run the DB-backed tests (README, Tests)")
    loaded = pg_fixture.loaded_db()
    name, config = (loaded, pg_fixture.config(dsn, loaded)) if loaded else pg_fixture.create(dsn)
    yield config
    from lib import database

    if database.db_pool is not None:
        database.db_pool.closeall()
        database.db_pool = None
    if not loaded:
        pg_fixture.drop(dsn, name)


@pytest.fixture
def db_client(test_database, monkeypatch):
    """A test client whose routes run on the throw-away database, through the app's own pool."""
    import app as app_module
    from lib import database

    if database.db_pool is None:
        database.initialize_connection_pool(test_database)
    monkeypatch.setattr(app_module, "initialize_connection_pool", lambda config: None)
    monkeypatch.setenv("TABLE_VIEW", "planet")
    app_module.app.config["TESTING"] = True
    return app_module.app.test_client()


@pytest.fixture
def evaluate_tag_condition(test_database):
    """Evaluate a tag condition of the builder on one row whose tags are `{"name": <tag>}`."""
    import psycopg2
    from psycopg2 import sql

    connection = psycopg2.connect(
        dbname=test_database["name"], user=test_database["user"], password=test_database["password"],
        host=test_database["host"], port=test_database["port"], connect_timeout=10,
    )

    def evaluate(condition, tag):
        with connection.cursor() as cursor:
            cursor.execute(sql.SQL("SELECT {} FROM (SELECT {}::jsonb AS tags) AS row").format(
                condition, sql.Literal(json.dumps({"name": tag}))))
            return cursor.fetchone()[0]

    yield evaluate
    connection.close()
