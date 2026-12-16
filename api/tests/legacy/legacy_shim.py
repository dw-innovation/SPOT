"""A pytest plugin that makes the old services' module names point at the API's modules.

    SPOT_LEGACY_ALIASES='{"main": "spot_api.tagsearch.main"}' pytest -p legacy_shim ...

`import main` then gives `spot_api.tagsearch.main`, and `import main.sub` gives `spot_api.tagsearch.main.sub`. The
aliases are installed at `pytest_configure`, before the first test file is collected, and only the names given are
touched: everything else imports as it did. `SPOT_LEGACY_COMPAT` may name a module of this folder with an `install()`
that is called after the aliases (a service whose tests use its web framework's test client).
"""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.util
import json
import os
import sys


class _AliasLoader(importlib.abc.Loader):
    def __init__(self, target: str) -> None:
        self.target = target

    def create_module(self, spec):
        return importlib.import_module(self.target)

    def exec_module(self, module) -> None:  # already executed under its real name
        return None


class AliasFinder(importlib.abc.MetaPathFinder):
    def __init__(self, aliases: dict[str, str]) -> None:
        self.aliases = aliases

    def find_spec(self, fullname, path=None, target=None):
        for old, new in self.aliases.items():
            if fullname == old or fullname.startswith(old + "."):
                real = new + fullname[len(old):]
                try:
                    importlib.import_module(real)
                except ModuleNotFoundError:
                    return None
                return importlib.util.spec_from_loader(fullname, _AliasLoader(real))
        return None


def install(aliases: dict[str, str]) -> AliasFinder | None:
    if not aliases:
        return None
    finder = AliasFinder(aliases)
    sys.meta_path.insert(0, finder)
    for old in aliases:
        sys.modules.pop(old, None)  # a module of that name imported earlier is not the API's
    return finder


def pytest_configure(config) -> None:
    install(json.loads(os.environ.get("SPOT_LEGACY_ALIASES", "") or "{}"))
    compat = os.environ.get("SPOT_LEGACY_COMPAT", "").strip()
    if compat:  # a module that adapts the API's application to the old tests' way of using it, once the aliases are in
        importlib.import_module(compat).install()
