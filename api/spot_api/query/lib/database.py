import os

import psycopg2
import psycopg2.extras
import psycopg2.pool
from ..request_state import g

"""
Database connection pool utilities using psycopg2 and the request's `g` (`spot_api.query.request_state`).

This module provides functions to:
- Initialize a PostgreSQL threaded connection pool.
- Retrieve a connection from the pool (a request's state).
- Return the connection to the pool when the request ends.
"""

db_pool = None

POOL_MAX_DEFAULT = 20   # the old service ran 2 workers with a pool of 10 each


def pool_maximum(environ=None) -> int:
    """The most connections the pool holds: `DATABASE_POOL_MAX` (default 20), a whole number of 1 or more.

    Raises:
        ValueError: If the setting is not one (the service refuses to start, see `QueryModule.startup_problems`).
    """
    raw = (environ if environ is not None else os.environ).get("DATABASE_POOL_MAX", "").strip()
    if not raw:
        return POOL_MAX_DEFAULT
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        raise ValueError(f"DATABASE_POOL_MAX={raw!r} is not a whole number of 1 or more")
    return value


def initialize_connection_pool(database_config):
    """Initialize a PostgreSQL connection pool using the provided config.

    Args:
        database_config (dict): Database configuration with keys:
            - "user": Username for the DB
            - "password": Password for the DB
            - "host": Hostname or IP address
            - "port": Port number
            - "name": Name of the database

    Side Effects:
        Initializes a global `db_pool` with a `ThreadedConnectionPool`
        (minconn=1, maxconn=`DATABASE_POOL_MAX`, default 20: the old service's two workers
        of 10 each, now in one process). A connection attempt gives up after
        `DATABASE_CONNECT_TIMEOUT` seconds (default 10; it used to wait for the operating
        system, minutes when the database host is gone), and TCP keepalives notice a database
        that went away while a connection was idle.

    Raises:
        psycopg2.DatabaseError: If the connection fails during pool initialization.
    """
    global db_pool
    db_pool = psycopg2.pool.ThreadedConnectionPool(
        minconn=1,
        maxconn=pool_maximum(),
        user=database_config["user"],
        password=database_config["password"],
        host=database_config["host"],
        port=database_config["port"],
        database=database_config["name"],
        connect_timeout=int(os.getenv("DATABASE_CONNECT_TIMEOUT", "10")),
        # room for the temporary tables of one search in memory (`TEMP_BUFFERS`, per connection, used
        # only as far as needed); a larger table than that is written to disk, slower, never wrong
        options=f"-c temp_buffers={os.getenv('TEMP_BUFFERS', '128MB')}",
        # A dead connection is noticed in about 60 s: idle 30 s, then 3 probes 10 s apart.
        keepalives=1,
        keepalives_idle=30,
        keepalives_interval=10,
        keepalives_count=3,
    )


def _alive(connection) -> bool:
    """True if the connection still reaches the database (a round trip of `SELECT 1`)."""
    if connection.closed:
        return False
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        connection.rollback()
        return True
    except (psycopg2.OperationalError, psycopg2.InterfaceError):
        return False


def get_db():
    """Retrieve a database connection from the connection pool.

    This function is designed for use within a request (`request_state.scope()`). The
    connection is stored in `g` so that it's reused throughout the request.

    A pooled connection whose database went away (a restart, a dropped TCP connection) is
    discarded and a new one taken, once: the first request after a database restart used to
    fail with a 500 on the dead connection.

    Returns:
        psycopg2.extensions.connection: A connection object from the pool.
    """
    if "db" not in g:
        # A dead pooled connection is replaced and the replacement is checked too: the pool can
        # hold several dead ones after a restart, and a database that is down must fail here, as
        # an OperationalError the route answers with a 503, not on the first query of a search.
        for attempt in range(3):
            connection = db_pool.getconn()
            if _alive(connection):
                break
            db_pool.putconn(connection, close=True)
            if attempt == 2:
                raise psycopg2.OperationalError("the database does not answer")
        g.db = connection
    return g.db


def close_db(e=None):
    """Release the database connection at the end of a request.

    Args:
        e (Optional[Exception]): The route passes an optional exception object
        if the request encountered an error. It is unused here.

    Side Effects:
        Removes the connection from `g` and returns it to the pool
        using `db_pool.putconn()`.
    """
    db = g.pop("db", None)
    if db is not None:
        # a connection that failed is not kept (the pool discards closed ones itself)
        broken = isinstance(e, (psycopg2.OperationalError, psycopg2.InterfaceError))
        db_pool.putconn(db, close=broken or bool(db.closed))
