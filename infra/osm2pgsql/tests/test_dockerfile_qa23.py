"""The Dockerfile's pin survives a Debian point update; the build context is trimmed.
Needs no database or image (the import tests in test_import.py do)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_pin_survives_a_debian_point_update_and_context_is_trimmed():
    text = (ROOT / "Dockerfile").read_text()
    assert "ARG OSM2PGSQL_VERSION=2.1.1+ds-*" in text, "wildcard on the Debian revision"
    ignore = (ROOT / ".dockerignore").read_text().split()
    assert ".git" in ignore and "tests" in ignore and "*.pbf" in ignore
