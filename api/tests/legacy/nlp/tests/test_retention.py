"""The debug log has a size limit and no default age (no age, a disk limit)."""

import importlib
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"


def test_the_debug_log_has_a_size_limit_and_no_default_age():
    # no expiry by default, a disk limit instead (tests/test_disk_limit_23.py)
    text = (Path(__file__).resolve().parents[4] / "spot_api" / "nlp" / "llmhub_inference.py").read_text()
    assert "log_retention(" in text and 'or "14 days"' not in text and 'rotation="500 MB"' not in text


def load_main(monkeypatch, tmp_path):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("invented prompt")
    for name, value in {"PROMPT_FILE": str(prompt), "LLMHUB_MODEL": "m", "LLMHUB_ENDPOINT": "http://127.0.0.1:9/v1",
                        "LLMHUB_KEY": "k", "MONGO_URI": "mongodb://127.0.0.1:9/?serverSelectionTimeoutMS=100",
                        "MONGO_DB_NAME": "invented", "MONGO_COLLECTION_NAME": "invented", "LOG_FILE": ""}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.syspath_prepend(str(APP))
    for name in ("main", "llmhub_inference", "imr_check"):
        sys.modules.pop(name, None)
    return importlib.import_module("main")
