import logging

import pytest

from spot_api.common import logs
from spot_api.common.config import Settings
from spot_api.common.mongo import MongoNotConfigured, MongoStore


class FakeClient:
    made = []

    def __init__(self, uri, **kwargs):
        self.uri, self.kwargs, self.closed = uri, kwargs, False
        FakeClient.made.append(self)
        self.admin = self

    def command(self, name):
        return {"ok": 1}

    def __getitem__(self, name):
        return {"db": name}

    def close(self):
        self.closed = True


def test_the_client_is_made_on_first_use_once_and_closed():
    FakeClient.made.clear()
    s = Settings(mongo_uri="mongodb://x", mongo_db="spot", mongo_collection="logs", mongo_timeout_ms=1234)
    store = MongoStore(lambda: s, FakeClient)
    assert FakeClient.made == [] and store.configured
    assert store.ping() == "ping ok"
    assert store.database() == {"db": "spot"}
    assert len(FakeClient.made) == 1 and FakeClient.made[0].kwargs == {"serverSelectionTimeoutMS": 1234}
    store.close()
    assert FakeClient.made[0].closed
    store.close()


def test_no_uri_is_an_error_when_used_and_not_before():
    store = MongoStore(lambda: Settings(), FakeClient)
    assert not store.configured
    with pytest.raises(MongoNotConfigured):
        store.client()
    with pytest.raises(MongoNotConfigured):
        MongoStore(lambda: Settings(mongo_uri="mongodb://x"), FakeClient).collection()


def test_a_bearer_token_and_a_key_never_reach_the_log(tmp_path):
    file = tmp_path / "api.log"
    logger = logs.setup_logging("INFO", str(file))
    logs.get_logger("t").info("header was Authorization: Bearer abc.def.ghi and api_key=hunter2 and x-api-key: k-1")
    for h in logger.handlers:
        h.flush()
    text = file.read_text()
    assert "abc.def.ghi" not in text and "hunter2" not in text and "k-1" not in text and "Bearer ***" in text


def test_setup_logging_twice_adds_one_handler():
    logger = logs.setup_logging("INFO")
    n = len(logger.handlers)
    logs.setup_logging("DEBUG")
    assert len(logger.handlers) == n and logger.level == logging.DEBUG
    for h in list(logger.handlers):
        logger.removeHandler(h)
