"""Settings, read when the service starts (never at import).

Every setting has one name and, where the services it comes from called it something else, the old names as
aliases. The name is looked up first, then each alias in the order given; a value found under an alias is
reported once in the log ("use SPOT_MONGO_URI") and counted in `Settings.aliases_used`, so the aliases can go
after one release. An empty value counts as not set, as it did in the services.

A bad value does not raise here: it is listed in `Settings.problems`, and the service refuses to start with
all of them named (`spot_api.app`), so a tool that only imports or reads a setting never fails because of an
unrelated one. The service token's own settings (`SERVICE_TOKEN_SECRET`, `SERVICE_AUTH`) keep their names and
are read by `spot_api.common.service_auth`, which is the single copy of the check.

A module adds its own settings in a section of its own (a dataclass with a `load(environ)`), through `read()`
and the helpers below, so that all of them follow the same rules.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field
from typing import Callable, Mapping

# The names a setting had in the services: name -> old names (the aliases are read for one release).
ALIASES: dict[str, tuple[str, ...]] = {
    "SPOT_MONGO_URI": ("MONGO_URI",),
    "SPOT_MONGO_DB": ("MONGO_DB_NAME",),
    "SPOT_MONGO_COLLECTION": ("MONGO_COLLECTION_NAME",),
    "SPOT_MONGO_TIMEOUT_MS": ("MONGODB_SERVER_SELECTION_TIMEOUT_MS",),
    "SPOT_HEALTH_TIMEOUT_SECONDS": ("HEALTH_TIMEOUT_SECONDS",),
    "SPOT_LOG_LEVEL": ("LOG_LEVEL",),
    "SPOT_LOG_FILE": ("LOG_FILE",),
}


def read(environ: Mapping[str, str], name: str, default: str | None = None, aliases: tuple[str, ...] | None = None,
         used: list[str] | None = None) -> str | None:
    """The value of `name` (or of its first alias that is set); `default` when none is. A value found under an
    alias is appended to `used` as "OLD -> NEW"."""
    names = (name,) + (ALIASES.get(name, ()) if aliases is None else aliases)
    for candidate in names:
        value = environ.get(candidate)
        if value is not None and value.strip() != "":
            if candidate != name and used is not None:
                used.append(f"{candidate} -> {name}")
            return value.strip()
    return default


def number(raw: str | None, name: str, kind: Callable = float, minimum: float = 0.0, allow_zero: bool = False,
           problems: list[str] | None = None, default=None):
    """`raw` as a number of `kind`; a junk, infinite or too small value is a problem named after the setting (and
    `default` is returned), the same rules as the chat's `number_setting`."""
    if raw is None:
        return default
    try:
        value = kind(raw)
    except (ValueError, OverflowError):
        _problem(problems, f"{name}={raw!r} is not a {'whole ' if kind is int else ''}number")
        return default
    if value != value or value in (float("inf"), float("-inf")):  # NaN, infinity
        _problem(problems, f"{name}={raw!r} is not a usable number")
        return default
    if value < minimum or (value == 0 and not allow_zero):
        _problem(problems, f"{name}={raw!r} must be {'at least' if allow_zero else 'above'} {minimum:g}")
        return default
    return value


def flag(raw: str | None, default: bool = False) -> bool:
    """A yes/no setting: 1, true, yes and on are yes, 0, false, no and off are no, unset is `default`."""
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _problem(problems: list[str] | None, text: str) -> None:
    if problems is not None:
        problems.append(text)


@dataclass(frozen=True)
class Settings:
    """The settings every module shares."""

    mongo_uri: str | None = None
    mongo_db: str | None = None
    mongo_collection: str | None = None
    mongo_timeout_ms: int = 5000
    health_timeout: float = 5.0
    log_level: str = "INFO"
    log_file: str | None = None
    aliases_used: tuple[str, ...] = ()
    problems: tuple[str, ...] = field(default=())

    @classmethod
    def load(cls, environ: Mapping[str, str] | None = None) -> "Settings":
        env = os.environ if environ is None else environ
        used: list[str] = []
        problems: list[str] = []

        def get(name, default=None):
            return read(env, name, default, used=used)

        level = (get("SPOT_LOG_LEVEL", "INFO") or "INFO").upper()
        if level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            problems.append(f"SPOT_LOG_LEVEL={level!r} is not one of DEBUG, INFO, WARNING, ERROR, CRITICAL")
            level = "INFO"
        return cls(
            mongo_uri=get("SPOT_MONGO_URI"),
            mongo_db=get("SPOT_MONGO_DB"),
            mongo_collection=get("SPOT_MONGO_COLLECTION"),
            mongo_timeout_ms=number(get("SPOT_MONGO_TIMEOUT_MS"), "SPOT_MONGO_TIMEOUT_MS", int, 1, problems=problems,
                                    default=5000),
            health_timeout=number(get("SPOT_HEALTH_TIMEOUT_SECONDS"), "SPOT_HEALTH_TIMEOUT_SECONDS", float, 0,
                                  problems=problems, default=5.0),
            log_level=level,
            log_file=get("SPOT_LOG_FILE"),
            aliases_used=tuple(used),
            problems=tuple(problems),
        )


_lock = threading.Lock()
_settings: Settings | None = None


def get_settings() -> Settings:
    """The settings of this process, read from the environment on the first call (not at import)."""
    global _settings
    with _lock:
        if _settings is None:
            _settings = Settings.load()
        return _settings


def reset_settings() -> None:
    """Forget the settings, so the next `get_settings()` reads the environment again (tests)."""
    global _settings
    with _lock:
        _settings = None
