"""Where the NLP module's two files are: the IMR schema (`schemas/imr.v2.json`) and the prompt (`data/prompt.txt`).

They are in `api/data/nlp/` (the prompt is never copied or edited: its hash is what /health reports); the image copies
them next to the code and says where in `SPOT_NLP_ASSETS`, a folder with `schemas/` and `data/` in it.
"""

from __future__ import annotations

import os
from pathlib import Path

# api/spot_api/nlp/assets.py -> api/ is two folders up
_ASSETS = Path(__file__).resolve().parents[2] / "data" / "nlp"


def _named() -> Path | None:
    named = os.getenv("SPOT_NLP_ASSETS", "").strip()
    return Path(named) if named else None


def schema_file() -> Path:
    root = _named()
    return (root or _ASSETS) / "schemas" / "imr.v2.json"


def prompt_file() -> Path:
    """The prompt that ships with the code."""
    root = _named()
    path = (root or _ASSETS) / "data" / "prompt.txt"
    if not path.exists():
        raise FileNotFoundError(f"no prompt: set PROMPT_FILE, or SPOT_NLP_ASSETS to a folder with data/prompt.txt ({path})")
    return path
