"""Where the chat's data files are: the tag list and the colour table (`data/`), and the `.env` of a developer.

They stay in the old service's folder (`apis/chatapi`) until that folder goes, with the old tests (the tag list's copy is
checked there); the image copies `data/` next to the code and says where in `SPOT_CHAT_ASSETS`, a folder with `data/` in it.
"""

from __future__ import annotations

import os
from pathlib import Path

# api/spot_api/chat/assets.py -> the repository root is four folders up
_REPOSITORY = Path(__file__).resolve().parents[3]
_OLD_SERVICE = _REPOSITORY / "apis" / "chatapi"


def project_root() -> Path:
    named = os.getenv("SPOT_CHAT_ASSETS", "").strip()
    return Path(named) if named else _OLD_SERVICE


def data_dir() -> Path:
    return project_root() / "data"
