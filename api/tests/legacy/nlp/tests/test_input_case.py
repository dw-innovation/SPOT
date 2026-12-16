"""The sentence reaches the model as the user wrote it (it was lowercased)."""

import importlib
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "app"
SENTENCE = "Cafés named Çamlıca near the İstiklal Caddesi in İstanbul"


@pytest.fixture
def modules(monkeypatch, tmp_path):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("invented prompt")
    for name, value in {"PROMPT_FILE": str(prompt), "LLMHUB_MODEL": "invented-model",
                        "LLMHUB_ENDPOINT": "http://127.0.0.1:9/v1", "LLMHUB_KEY": "invented-key",
                        "MONGO_URI": "mongodb://127.0.0.1:9/?serverSelectionTimeoutMS=100",
                        "MONGO_DB_NAME": "invented", "MONGO_COLLECTION_NAME": "invented"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(APP))
    for name in ("main", "llmhub_inference", "imr_check"):
        sys.modules.pop(name, None)
    yield importlib.import_module("main"), importlib.import_module("llmhub_inference")
    for name in ("main", "llmhub_inference", "imr_check"):
        sys.modules.pop(name, None)


def test_the_model_gets_the_sentence_as_written(modules, monkeypatch):
    main, llmhub = modules
    sent = []

    async def query(sentence, environment):
        sent.append(sentence)
        return llmhub.LLMHubResponse(content="area:\n  type: bbox\nentities: []\n")

    async def log(document):
        sent.append(document["inputSentence"])

    monkeypatch.setattr(llmhub, "query", query)
    monkeypatch.setattr(main, "log_to_mongodb", log)
    from fastapi.testclient import TestClient
    answer = TestClient(main.app).post("/transform-sentence-to-imr", json={
        "sentence": SENTENCE, "model": "llmhub", "username": "test", "environment": "test"},
        headers={"X-Spot-Log-Consent": "yes"})  # the log keeps the text only with the agreement
    assert answer.status_code == 200
    assert answer.json()["inputSentence"] == SENTENCE
    assert sent == [SENTENCE, SENTENCE]  # to the model, and into the log
