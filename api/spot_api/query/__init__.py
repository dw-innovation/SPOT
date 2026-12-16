"""The OSM query: the three routes that turn a spot query (the IMR) into PostgreSQL and run it on PostGIS.

    from spot_api.query import QueryModule      # create_app([QueryModule(), ...])

Importing the package loads nothing (no driver, no connection, no settings, no schema); see `module.py` and `main.py`.
"""

from __future__ import annotations


def __getattr__(name: str):
    if name == "QueryModule":
        from .module import QueryModule
        return QueryModule
    raise AttributeError(name)
