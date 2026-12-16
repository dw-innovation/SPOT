"""The pool survives a database that went away.

No connection timeout (a connection attempt waited for the operating system) and no check of
a pooled connection: after a database restart the next request ran on the dead connection and
failed with a 500.
"""

import psycopg2

from lib import database
from tests import pg_fixture
from tests.test_db_queries import CAFE, found, run


class Pool:
    def __init__(self, connections):
        self.free, self.returned = list(connections), []

    def getconn(self):
        return self.free.pop(0)

    def putconn(self, connection, close=False):
        self.returned.append((connection, close))


class Connection:
    def __init__(self, alive=True):
        self.closed, self.alive = 0, alive

    def cursor(self):
        connection = self

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, text):
                if not connection.alive:
                    connection.closed = 2
                    raise psycopg2.OperationalError("server closed the connection unexpectedly")

        return Cursor()

    def rollback(self):
        pass


def test_a_dead_pooled_connection_is_replaced(monkeypatch):
    import app as app_module

    dead, fresh = Connection(alive=False), Connection()
    pool = Pool([dead, fresh])
    monkeypatch.setattr(database, "db_pool", pool)
    with app_module.app.app_context():
        assert database.get_db() is fresh
        database.close_db()
    assert pool.returned == [(dead, True), (fresh, False)]


def test_a_connection_that_failed_is_not_kept(monkeypatch):
    import app as app_module

    connection = Connection()
    pool = Pool([connection])
    monkeypatch.setattr(database, "db_pool", pool)
    with app_module.app.app_context():
        database.get_db()
        database.close_db(psycopg2.OperationalError("gone"))
    assert pool.returned == [(connection, True)]


def test_the_pool_has_a_connect_timeout_and_keepalives(monkeypatch):
    seen = {}
    monkeypatch.setattr(database.psycopg2.pool, "ThreadedConnectionPool", lambda **kwargs: seen.update(kwargs))
    monkeypatch.setattr(database, "db_pool", None)
    monkeypatch.setenv("DATABASE_CONNECT_TIMEOUT", "7")
    database.initialize_connection_pool({"user": "u", "password": "p", "host": "h", "port": "1", "name": "n"})
    assert seen["connect_timeout"] == 7 and seen["keepalives"] == 1


def test_db_a_query_after_the_connection_was_killed(db_client):
    assert found(run(db_client, [CAFE]))["cafe"]
    pid = database.db_pool._pool[-1].get_backend_pid()
    admin = psycopg2.connect(pg_fixture.admin_dsn())
    admin.autocommit = True
    with admin.cursor() as cursor:
        cursor.execute("SELECT pg_terminate_backend(%s)", (pid,))
    admin.close()
    # the pooled connection is dead; the next request takes a new one
    assert found(run(db_client, [CAFE])) == {"cafe": {"node/101", "node/102", "node/103"}}
