"""Where the chat's data files are: the tag list and the colour table (`data/`), and the `.env` of a developer.

They are in `api/data/chat/` (the tag list's copy is checked by `tools/chat/tag_list.py`); the image copies `data/` next
to the code and says where in `SPOT_CHAT_ASSETS`, a folder with `data/` in it. The developer's `.env` (the model's key
and address for `evaluate.py` and the other scripts in `tools/chat/`) is `tools/chat/.env`, or the file `SPOT_CHAT_ENV_FILE`
names; an image has none and sets the variables.
"""

from __future__ import annotations

import os
from pathlib import Path

# api/spot_api/chat/assets.py -> api/ is two folders up
_API = Path(__file__).resolve().parents[2]


def project_root() -> Path:
    named = os.getenv("SPOT_CHAT_ASSETS", "").strip()
    return Path(named) if named else _API / "data" / "chat"


def data_dir() -> Path:
    return project_root() / "data"


def env_file() -> Path:
    named = os.getenv("SPOT_CHAT_ENV_FILE", "").strip()
    return Path(named) if named else _API / "tools" / "chat" / ".env"
