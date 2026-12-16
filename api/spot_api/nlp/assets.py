"""Where the NLP module's two files are: the IMR schema (`schemas/imr.v2.json`) and the prompt (`data/prompt.txt`).

They stay in the old service's folder (`apis/kid2-spot-central-nlp-api`) until that folder goes, with the old tests (the
prompt is never copied or edited: its hash is what /health reports); the image copies them next to the code and says
where in `SPOT_NLP_ASSETS`, a folder with `schemas/` and `data/` in it.
"""

from __future__ import annotations

import os
from pathlib import Path

# api/spot_api/nlp/assets.py -> the repository root is four folders up
_REPOSITORY = Path(__file__).resolve().parents[3]
_OLD_SERVICE = _REPOSITORY / "apis" / "kid2-spot-central-nlp-api"


def _named() -> Path | None:
    named = os.getenv("SPOT_NLP_ASSETS", "").strip()
    return Path(named) if named else None


def schema_file() -> Path:
    root = _named()
    return root / "schemas" / "imr.v2.json" if root else _OLD_SERVICE / "app" / "schemas" / "imr.v2.json"


def prompt_file() -> Path:
    """The prompt that ships with the code."""
    root = _named()
    path = root / "data" / "prompt.txt" if root else _OLD_SERVICE / "data" / "prompt.txt"
    if not path.exists():
        raise FileNotFoundError(f"no prompt: set PROMPT_FILE, or SPOT_NLP_ASSETS to a folder with data/prompt.txt ({path})")
    return path
