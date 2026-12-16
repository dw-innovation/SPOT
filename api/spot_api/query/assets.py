"""Where the query module's two files are: the IMR schema (`schemas/imr.v2.json`) and the opening hours function
(`sql/opening_hours.sql`).

They stay in the old service's folder (`apis/osmquery/app`) until that folder goes, with the old tests; the image copies
them next to the code and says where in `SPOT_QUERY_ASSETS`.
"""

from __future__ import annotations

import os
from pathlib import Path

# api/spot_api/query/assets.py -> the repository root is four folders up
_REPOSITORY = Path(__file__).resolve().parents[3]


def assets_dir() -> Path:
    named = os.getenv("SPOT_QUERY_ASSETS", "").strip()
    return Path(named) if named else _REPOSITORY / "apis" / "osmquery" / "app"
