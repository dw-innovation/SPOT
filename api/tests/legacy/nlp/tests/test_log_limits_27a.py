"""The debug log stays under its disk limit (it could reach
1.25 times the limit). Invented data."""

import importlib
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"


def load(monkeypatch, tmp_path, **env):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("invented prompt")
    values = {"PROMPT_FILE": str(prompt), "LLMHUB_MODEL": "m", "LLMHUB_ENDPOINT": "http://127.0.0.1:9/v1",
              "LLMHUB_KEY": "k", "LOG_FILE": str(tmp_path / "debug.log"),
              **env}
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    monkeypatch.syspath_prepend(str(APP))
    sys.modules.pop("llmhub_inference", None)
    return importlib.import_module("llmhub_inference")


def close(module=None):
    from loguru import logger
    logger.remove()
    sys.modules.pop("llmhub_inference", None)


def write_until_rotated(logger, tmp_path, limit, lines=400):
    worst = 0
    for i in range(lines):
        logger.info(f"line {i:04d} " + "x" * 90)
        total = sum(p.stat().st_size for p in tmp_path.glob("debug*.log*"))
        worst = max(worst, total)
    return worst


def test_the_files_together_never_pass_the_limit(monkeypatch, tmp_path):
    module = load(monkeypatch, tmp_path, LOG_DISK_LIMIT="8000")
    try:
        from loguru import logger
        worst = write_until_rotated(logger, tmp_path, 8000)
        assert len(list(tmp_path.glob("debug*.log*"))) > 1       # it did rotate and delete
        assert worst <= 8000, worst                                # was up to 1.25 times
    finally:
        close(module)
