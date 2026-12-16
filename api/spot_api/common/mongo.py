"""The Mongo client, made on first use.

NLP built its client when its module was imported (and failed to import without `MONGO_URI`). Here nothing connects
until a route or a health check asks: `MongoStore.client()` makes the client once (thread-safe), `ping()` is the
health check, `close()` ends it at shutdown. `client_factory` is for tests (a fake client).
"""

from __future__ import annotations

import threading
from typing import Any, Callable

from .config import Settings


class MongoNotConfigured(RuntimeError):
    """No Mongo URI is set (SPOT_MONGO_URI, or the old MONGO_URI)."""


class MongoStore:
    def __init__(self, settings: Callable[[], Settings], client_factory: Callable[..., Any] | None = None) -> None:
        self._settings = settings
        self._factory = client_factory
        self._client: Any = None
        self._lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self._settings().mongo_uri)

    def client(self) -> Any:
        with self._lock:
            if self._client is None:
                s = self._settings()
                if not s.mongo_uri:
                    raise MongoNotConfigured("SPOT_MONGO_URI is not set")
                factory = self._factory
                if factory is None:
                    from pymongo import MongoClient  # imported here: only a service that uses Mongo needs it
                    factory = MongoClient
                self._client = factory(s.mongo_uri, serverSelectionTimeoutMS=s.mongo_timeout_ms)
            return self._client

    def database(self) -> Any:
        name = self._settings().mongo_db
        if not name:
            raise MongoNotConfigured("SPOT_MONGO_DB is not set")
        return self.client()[name]

    def collection(self, name: str | None = None) -> Any:
        name = name or self._settings().mongo_collection
        if not name:
            raise MongoNotConfigured("SPOT_MONGO_COLLECTION is not set")
        return self.database()[name]

    def ping(self) -> str:
        """The health check: a ping, bounded by the server selection timeout."""
        self.client().admin.command("ping")
        return "ping ok"

    def close(self) -> None:
        with self._lock:
            client, self._client = self._client, None
        if client is not None:
            client.close()
