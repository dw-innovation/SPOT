"""Basic MongoDB operations, against a test database only.

These tests used to write to whatever MONGO_URI named, the production database on a server.
They now run only when MONGO_TEST_URI names a test server, in a database of their own that is
dropped afterwards, and are skipped otherwise:

    MONGO_TEST_URI=mongodb://127.0.0.1:27018/ python -m pytest tests/test_mongodb_ops.py
"""

import os
import uuid

import pytest

MONGO_TEST_URI = os.getenv("MONGO_TEST_URI")
pytestmark = pytest.mark.skipif(not MONGO_TEST_URI, reason="MONGO_TEST_URI not set")


@pytest.fixture
def collection():
    from pymongo import MongoClient
    client = MongoClient(MONGO_TEST_URI, serverSelectionTimeoutMS=3000)
    name = f"spot_nlp_test_{uuid.uuid4().hex[:12]}"
    yield client[name]["test_collection"]
    client.drop_database(name)
    client.close()


def test_insert_and_find(collection):
    result = collection.insert_one({"name": "John", "age": 30})
    assert result.inserted_id is not None
    found = collection.find_one({"name": "John"})
    assert found is not None and found["age"] == 30


def test_the_tests_never_use_mongo_uri():
    source = open(__file__, encoding="utf-8").read()
    assert 'getenv("MONGO_' + 'URI")' not in source
