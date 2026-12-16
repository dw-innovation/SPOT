"""Logging for the API: the standard library's, set up when the service starts (never at import).

`get_logger("tagsearch")` is `logging.getLogger("spot_api.tagsearch")` and can be called at import time (it only
names a logger). `setup_logging(level, file)` puts one handler on the `spot_api` logger, stderr or a file, and does
nothing the second time. Every record goes through a filter that hides a bearer token and the value of a key, so a
service token never reaches a log line even when a message carries a header by mistake.
"""

from __future__ import annotations

import logging
import re

ROOT = "spot_api"
FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
_SECRET = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+|((?:x-api-key|api[_-]?key|secret|password)['\"]?\s*[:=]\s*)\S+")


def hide_secrets(text: str) -> str:
    return _SECRET.sub(lambda m: (m.group(1) + "***") if m.group(1) else (m.group(2) + "***"), text)


class SecretFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = hide_secrets(record.getMessage())
        record.args = None
        return True


def get_logger(name: str = "") -> logging.Logger:
    return logging.getLogger(f"{ROOT}.{name}" if name else ROOT)


def setup_logging(level: str = "INFO", file: str | None = None) -> logging.Logger:
    """One handler on the `spot_api` logger (a file when `file` is given, else stderr); the second call only
    changes the level."""
    logger = logging.getLogger(ROOT)
    logger.setLevel(level)
    if not any(getattr(h, "_spot_api", False) for h in logger.handlers):
        handler = logging.FileHandler(file, encoding="utf-8") if file else logging.StreamHandler()
        handler._spot_api = True  # type: ignore[attr-defined]
        handler.setFormatter(logging.Formatter(FORMAT))
        handler.addFilter(SecretFilter())
        logger.addHandler(handler)
        logger.propagate = False
    return logger
