"""Puts `api/` on the import path, so that the scripts in this folder import `spot_api.chat` wherever they are started from.

Every script and `testsets/` start with `import _path`; there is nothing else here."""

import sys
from pathlib import Path

API = str(Path(__file__).resolve().parents[2])
if API not in sys.path:
    sys.path.insert(0, API)
