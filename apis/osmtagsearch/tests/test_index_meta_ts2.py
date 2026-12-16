"""An index says which model made its vectors.

Another `SENT_TRANSFORMER` (the multilingual model) against an index of the old model's vectors
answered nonsense without an error; now `/health` names the mismatch (503).
"""

from fastapi.testclient import TestClient

import main

index_meta = main.index_meta  # the module the service uses (imported as search_engine.index_meta)

class Model:
    def __init__(self, base=0.1):
        self.base = base

    def encode(self, word):
        return [self.base + i / 1000 for i in range(768)]


class Indices:
    def __init__(self, meta):
        self.meta = meta

    def exists(self, index):
        return True

    def get_mapping(self, index):
        return {f"{index}-20261128000000": {"mappings": {"_meta": self.meta} if self.meta is not None else {}}}


class Client:
    def __init__(self, meta):
        self.indices = Indices(meta)

    def options(self, **_):
        return self

    def ping(self):
        return True


def setup(monkeypatch, meta, model):
    index_meta._cache.clear()
    monkeypatch.setattr(main, "MODEL", model)
    monkeypatch.setattr(main, "SEARCH_ENGINE", Client(meta))
    return TestClient(main.app, raise_server_exceptions=False)


def test_an_index_of_another_model_fails_the_health_check(monkeypatch):
    meta = index_meta.meta_for(Model(0.1), "sentence-transformers/all-mpnet-base-v2")
    client = setup(monkeypatch, meta, Model(0.5))               # the service runs another model
    response = client.get("/health")
    assert response.status_code == 503
    assert "all-mpnet-base-v2" in response.json()["checks"]["model"]["detail"]


def test_the_same_model_passes(monkeypatch):
    meta = index_meta.meta_for(Model(0.1), "/hfmodel/snapshots/abc")
    response = setup(monkeypatch, meta, Model(0.1)).get("/health")
    assert response.status_code == 200 and response.json()["checks"]["model"]["ok"]


def test_an_index_without_meta_passes_with_a_note(monkeypatch):
    response = setup(monkeypatch, None, Model(0.1)).get("/health")
    assert response.status_code == 200
    assert "records no model" in response.json()["checks"]["model"]["detail"]


def test_the_meta_is_read_once_in_30_seconds():
    calls = []

    class Counting(Indices):
        def get_mapping(self, index):
            calls.append(index)
            return super().get_mapping(index)

    client = Client({"model": "m"})
    client.indices = Counting({"model": "m"})
    index_meta._cache.clear()
    index_meta.read_meta(client, "alias", now=100.0)
    index_meta.read_meta(client, "alias", now=120.0)
    index_meta.read_meta(client, "alias", now=131.0)
    assert len(calls) == 2


def test_the_index_script_writes_the_model_into_the_mapping():
    from pathlib import Path
    # the script is beside main.py in the old service, and in tools/build_index of the API
    here = Path(main.__file__)
    source = next(p for p in (here.parent / "search_engine" / "index.py",
                              here.parents[2] / "tools" / "build_index" / "index.py") if p.exists()).read_text()
    assert '"_meta": meta_for(model, SETTINGS.sent_transformer)' in source
    assert index_meta.model_problem(index_meta.meta_for(Model(0.2), "m"), Model(0.2)) is None
