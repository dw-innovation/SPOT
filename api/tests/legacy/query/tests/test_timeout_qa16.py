"""A query that runs out of time is a 504, not a 408.

A 408 says the client was too slow to send its request; some clients and proxies repeat such a
request at once, which runs the same slow query again. The answer also says what to do.
"""

from psycopg2 import sql

import lib.constructor as constructor
from tests.test_db_queries import CAFE, found, run


def test_db_a_timeout_is_a_504(db_client, monkeypatch):
    # a query that takes 200 ms against a statement timeout of 20 ms
    monkeypatch.setenv("TIMEOUT", "20")
    monkeypatch.setattr(constructor, "construct_plan", lambda query, temp_tables=False: ([], sql.SQL("SELECT pg_sleep(0.2)")))
    answer = run(db_client, [CAFE])
    body = answer.get_json()
    assert answer.status_code == 504, body
    assert body["errorType"] == "queryTimeout" and body["message"].startswith("queryTimeout: ")


def test_db_the_next_query_runs(db_client, monkeypatch):
    monkeypatch.setenv("TIMEOUT", "20")
    with monkeypatch.context() as patch:
        patch.setattr(constructor, "construct_plan", lambda query, temp_tables=False: ([], sql.SQL("SELECT pg_sleep(0.2)")))
        run(db_client, [CAFE])
    monkeypatch.setenv("TIMEOUT", "20000")
    assert found(run(db_client, [CAFE]))["cafe"]
