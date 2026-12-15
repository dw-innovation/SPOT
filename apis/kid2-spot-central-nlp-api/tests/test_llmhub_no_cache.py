"""LLMHUB_NO_CACHE: the hub's answer cache is skipped only when the setting is on."""

import importlib
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "app"


@pytest.fixture
def load(monkeypatch, tmp_path):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("invented prompt")
    monkeypatch.setenv("PROMPT_FILE", str(prompt))
    monkeypatch.setenv("LLMHUB_MODEL", "invented-model")
    monkeypatch.setenv("LLMHUB_ENDPOINT", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("LLMHUB_KEY", "invented-key")
    monkeypatch.chdir(tmp_path)  # the module writes its log file into the working directory
    monkeypatch.syspath_prepend(str(APP))

    def _load(value):
        if value is None:
            monkeypatch.delenv("LLMHUB_NO_CACHE", raising=False)
        else:
            monkeypatch.setenv("LLMHUB_NO_CACHE", value)
        sys.modules.pop("llmhub_inference", None)
        return importlib.import_module("llmhub_inference")

    yield _load
    sys.modules.pop("llmhub_inference", None)


@pytest.mark.parametrize("value", [None, "", "0", "no"])
def test_cache_used_by_default(load, value):
    module = load(value)
    assert module.hub_extra_body() is None
    assert not module.llm.extra_body


@pytest.mark.parametrize("value", ["1", "true", "YES"])
def test_no_cache_flag_sent_when_set(load, value):
    module = load(value)
    assert module.hub_extra_body() == {"cache": {"no-cache": True}}
    assert module.llm.extra_body == {"cache": {"no-cache": True}}
