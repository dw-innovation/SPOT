"""What the service shares: the settings, the sentence transformer and the Elasticsearch client.

Nothing here runs at import. The settings are read on first use (`SETTINGS`, `MANUAL_MAPPING` and `COLOR_MAPPING` are
looked up lazily, so `from spot_api.tagsearch.utils import SETTINGS` still works for the index tools), and the
sentence transformer is loaded by `load_model`, which only `main.get_model` and the tools call.
"""

from __future__ import annotations

import threading

from .settings import Settings, load_settings

_settings: Settings | None = None
_lock = threading.Lock()


def get_settings() -> Settings:
    """The tag search's settings, read once from the environment (a bad value raises `SettingsError`, naming it)."""
    global _settings
    if _settings is None:
        with _lock:
            if _settings is None:
                _settings = load_settings()
    return _settings


def reset_settings() -> None:
    """Read the environment again at the next use (tests)."""
    global _settings
    _settings = None


def __getattr__(name: str):
    if name == "SETTINGS":
        return get_settings()
    if name == "MANUAL_MAPPING":
        return get_settings().manual_mapping
    if name == "COLOR_MAPPING":
        return get_settings().color_mapping
    raise AttributeError(name)


def load_model():
    from sentence_transformers import SentenceTransformer  # heavy: imported when the model is wanted
    return SentenceTransformer(get_settings().sent_transformer)


def search_engine_client(**options):
    """The Elasticsearch client; signs in with SEARCH_ENGINE_PASSWORD when it is set. It connects on its first request."""
    from elasticsearch import Elasticsearch
    settings = get_settings()
    if settings.basic_auth:
        options["basic_auth"] = settings.basic_auth
    return Elasticsearch(settings.search_engine_host, **options)


def encode(text: str, model):
    return model.encode(text)
