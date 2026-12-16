"""Where the query module's two files are: the IMR schema (`schemas/imr.v2.json`) and the opening hours function
(`sql/opening_hours.sql`).

They are in `api/data/query/`; the image copies them next to the code and says where in `SPOT_QUERY_ASSETS`.
"""

from __future__ import annotations

import os
from pathlib import Path

# api/spot_api/query/assets.py -> api/ is two folders up
_API = Path(__file__).resolve().parents[2]


def assets_dir() -> Path:
    named = os.getenv("SPOT_QUERY_ASSETS", "").strip()
    return Path(named) if named else _API / "data" / "query"
