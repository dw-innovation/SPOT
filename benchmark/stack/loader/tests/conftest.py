"""The fixture of the loader's tests; the settings are in loader_helpers.py."""
from __future__ import annotations

import pytest

from loader_helpers import TEST_DB, drop_database, new_database, run_loader


@pytest.fixture(scope="module")
def loaded():
    """A database with tests/data/sample.osm loaded: its name."""
    if not TEST_DB:
        pytest.skip("LOADER_TEST_DB is not set")
    name = new_database()
    try:
        run_loader(name, ["/osm/sample.osm"])
        yield name
    finally:
        drop_database(name)
