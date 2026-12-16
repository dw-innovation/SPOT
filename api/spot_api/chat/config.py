"""Settings from environment variables (HF Spaces secrets or a local .env file).

LLM_API_KEY           API key (use any string, e.g. "ollama", for a local Ollama server)
LLM_BASE_URL          OpenAI-compatible endpoint, e.g. http://localhost:11434/v1 for Ollama
LLM_MODEL             default model name
LLM_MODELS            optional comma-separated list; shows a model picker in the UI
LLM_TEMPERATURE       optional, e.g. 0 for more deterministic output
LLM_REASONING_EFFORT  optional, "low" / "medium" / "high" for reasoning models (gpt-oss, GPT-5)
LLM_MAX_TOOL_ROUNDS   optional, default 8
LLM_TIMEOUT           optional request timeout in seconds, default 120
LLM_TURN_TIMEOUT      optional limit in seconds for a whole chat turn (all tool rounds), default off
                      (0 = off; the API sets 45 when it is unset); a negative value or junk stops the start
LLM_NO_CACHE          optional, 1 asks a LiteLLM proxy for a fresh answer instead of a cached one
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from pathlib import Path

from dotenv import find_dotenv, load_dotenv
from openai import OpenAI

from .assets import env_file, project_root

PROJECT_ROOT = project_root()
ENV_FILE = env_file()   # next to evaluate.py in tools/chat (a deployment has none: it sets the variables)


@dataclass
class Settings:
    api_key: str | None
    base_url: str | None
    model: str
    models: list[str] = field(default_factory=list)
    temperature: float | None = None
    reasoning_effort: str | None = None
    max_tool_rounds: int = 8
    history_turns: int = 10
    timeout: float = 120.0
    turn_timeout: float = 0.0      # whole turn, all tool rounds; 0 = no limit
    no_cache: bool = False         # skip the answer cache of a LiteLLM proxy (test runs)

    def completion_kwargs(self) -> dict:
        """Optional parameters, only sent when set (some servers reject unknown ones)."""
        kwargs = {}
        if self.temperature is not None:
            kwargs["temperature"] = self.temperature
        if self.reasoning_effort:
            kwargs["reasoning_effort"] = self.reasoning_effort
        if self.no_cache:
            # A LiteLLM proxy returns the stored answer for an identical request, which hides
            # the model's run-to-run variation. Other servers may reject the field.
            kwargs["extra_body"] = {"cache": {"no-cache": True}}
        return kwargs


def number_setting(name: str, default: str, kind=float, minimum: float = 0.0, allow_zero: bool = False):
    """A number from the environment: unset or empty is `default`; junk, below `minimum` (or zero
    unless `allow_zero`) raises a ValueError that names the setting, so the service does not start
    with a value it would fail every turn with (LLM_TURN_TIMEOUT=-1 did)."""
    raw = os.getenv(name, "").strip() or default
    try:
        value = kind(raw)
    except (ValueError, OverflowError):
        raise ValueError(f"{name}={raw!r} is not a {'whole ' if kind is int else ''}number") from None
    # `value != value` is the NaN test.
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError(f"{name}={raw!r} is not a usable number")
    if value < minimum or (value == 0 and not allow_zero):
        raise ValueError(f"{name}={raw!r} must be {'at least' if allow_zero else 'above'} {minimum:g}"
                         + (" (0 switches it off)" if allow_zero else ""))
    return value


def load_settings() -> Settings:
    # Variables already set in the shell win; then .env in the project folder,
    # then a .env in the folder you run the command from.
    load_dotenv(ENV_FILE)
    load_dotenv(find_dotenv(usecwd=True))
    model = os.getenv("LLM_MODEL", "GPT-oss-120b")
    models = [m.strip() for m in os.getenv("LLM_MODELS", "").split(",") if m.strip()]
    if model not in models:
        models.insert(0, model)
    temperature = os.getenv("LLM_TEMPERATURE")
    return Settings(
        api_key=os.getenv("LLM_API_KEY"),
        base_url=os.getenv("LLM_BASE_URL") or None,
        model=model,
        models=models,
        temperature=float(temperature) if temperature not in (None, "") else None,
        reasoning_effort=os.getenv("LLM_REASONING_EFFORT") or None,
        max_tool_rounds=number_setting("LLM_MAX_TOOL_ROUNDS", "8", int, 1),
        timeout=number_setting("LLM_TIMEOUT", "120", float, 0),
        turn_timeout=number_setting("LLM_TURN_TIMEOUT", "0", float, 0, allow_zero=True),
        no_cache=os.getenv("LLM_NO_CACHE", "").strip().lower() in ("1", "true", "yes"),
    )


def make_client(settings: Settings) -> OpenAI:
    return OpenAI(
        api_key=settings.api_key or "missing-api-key",
        base_url=settings.base_url,
        timeout=settings.timeout,
        # The library repeats a failed call on its own, which would run past a turn limit.
        max_retries=0 if settings.turn_timeout else 2,
    )
