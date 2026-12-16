"""The prompt is found without PROMPT_FILE (the old default existed nowhere)."""

import hashlib
import importlib
import sys
from pathlib import Path

API = Path(__file__).resolve().parents[4]
ROOT = API / "data" / "nlp"   # the prompt and the schema (the old service's folder held them beside app/)


def load(monkeypatch, tmp_path, **env):
    for name, value in {"LLMHUB_MODEL": "invented-model", "LLMHUB_ENDPOINT": "http://127.0.0.1:9/v1",
                        "LLMHUB_KEY": "invented-key", **env}.items():
        monkeypatch.setenv(name, value)
    if "PROMPT_FILE" not in env:
        monkeypatch.delenv("PROMPT_FILE", raising=False)
    monkeypatch.chdir(tmp_path)  # no prompt.txt in the working directory
    monkeypatch.syspath_prepend(str(ROOT / "app"))
    sys.modules.pop("llmhub_inference", None)
    return importlib.import_module("llmhub_inference")


def test_without_prompt_file_the_shipped_prompt_is_used(monkeypatch, tmp_path):
    llmhub = load(monkeypatch, tmp_path)
    assert llmhub.PROMPT_FILE == ROOT / "data" / "prompt.txt"
    assert llmhub.SYSTEM_PROMPT == (ROOT / "data" / "prompt.txt").read_text(encoding="utf-8")
    sys.modules.pop("llmhub_inference", None)


def test_prompt_file_still_wins_and_is_hashed(monkeypatch, tmp_path):
    other = tmp_path / "other.txt"
    other.write_text("another invented prompt")
    llmhub = load(monkeypatch, tmp_path, PROMPT_FILE=str(other))
    assert llmhub.SYSTEM_PROMPT == "another invented prompt"
    assert llmhub.PROMPT_SHA256 == hashlib.sha256(b"another invented prompt").hexdigest()
    sys.modules.pop("llmhub_inference", None)


def test_env_example_names_only_what_the_service_reads():
    text = (API / "docs" / "nlp" / "env.example").read_text(encoding="utf-8")
    for gone in ("zero_shot", "T5_ENDPOINT", "HF_LLAMA", "DATABASE_NAME", "SEARCH_ENGINE_HOST"):
        assert gone not in text
    for needed in ("LLMHUB_ENDPOINT", "LLMHUB_KEY", "LLMHUB_MODEL", "SEARCH_ENDPOINT", "MONGO_URI"):
        assert needed in text
