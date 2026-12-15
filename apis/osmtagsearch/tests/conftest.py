"""The service runs from `app/` (`uvicorn main:app`), so its modules import each other as
`search_engine.…`; the tests import `main` the same way. The index scripts and most tests use
`app.search_engine.…` from the repository root."""

import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

# The service token: the tests run with the check off unless a test turns it on.
import os

os.environ.setdefault("SERVICE_AUTH", "off")
