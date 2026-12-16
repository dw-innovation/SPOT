"""The service token: the tests run with the check off unless a test turns it on."""

import os
import sys
from pathlib import Path

os.environ.setdefault("SERVICE_AUTH", "off")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
