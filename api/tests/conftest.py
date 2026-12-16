import logging

import pytest

from spot_api.common import config

NAMES = ("SPOT_MONGO_URI", "MONGO_URI", "SPOT_MONGO_DB", "MONGO_DB_NAME", "SPOT_MONGO_COLLECTION",
         "MONGO_COLLECTION_NAME", "SPOT_MONGO_TIMEOUT_MS", "MONGODB_SERVER_SELECTION_TIMEOUT_MS",
         "SPOT_HEALTH_TIMEOUT_SECONDS", "HEALTH_TIMEOUT_SECONDS", "SPOT_LOG_LEVEL", "LOG_LEVEL", "SPOT_LOG_FILE",
         "LOG_FILE", "SERVICE_TOKEN_SECRET", "SERVICE_AUTH")

# the old services' suites (legacy/<service>/) run on their own, by legacy/run.py: one pytest process each
collect_ignore = ["legacy"]

SECRET = "a-shared-secret-of-16+chars"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    config.reset_settings()
    yield
    config.reset_settings()
    logger = logging.getLogger("spot_api")  # a test that started the app left a handler
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


@pytest.fixture
def secret(monkeypatch):
    monkeypatch.setenv("SERVICE_TOKEN_SECRET", SECRET)
    return SECRET
