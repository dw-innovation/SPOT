"""A pytest plugin that makes the old services' module names point at the API's modules.

    SPOT_LEGACY_ALIASES='{"main": "spot_api.tagsearch.main"}' pytest -p legacy_shim ...

`import main` then gives `spot_api.tagsearch.main`, and `import main.sub` gives `spot_api.tagsearch.main.sub`. The
aliases are installed at `pytest_configure`, before the first test file is collected, and only the names given are
touched: everything else imports as it did. `SPOT_LEGACY_COMPAT` may name a module of this folder with an `install()`
that is called after the aliases (a service whose tests use its web framework's test client), and a `loaded(alias,
module)` that is called each time an alias is imported (what the old module did at import and the API's does at start).

`SPOT_LEGACY_FRESH` is `package:entry` (`spot_api.nlp:main`), or `package:entry:alone` (`spot_api.chat:api:alone`: only the entry module
is made again, for a service whose old file alone read its settings at import and whose other modules the tests hold on to): the old tests read their settings from the environment at
import, so they pop the old module names from `sys.modules` and import them again to get a service started with other
settings. Importing the entry alias when its module is already loaded makes a new start: the package's modules are dropped
(all of them together, so that they agree on their classes) and the API's settings are read again. Any other alias of the
package imported again after it was popped gets its own module made again.
"""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.util
import json
import os
import sys


class _AliasLoader(importlib.abc.Loader):
    def __init__(self, target: str, alias: str = "", loaded=None) -> None:
        self.target = target
        self.alias = alias
        self.loaded = loaded

    def create_module(self, spec):
        return importlib.import_module(self.target)

    def exec_module(self, module) -> None:  # already executed under its real name
        if self.loaded is not None:
            self.loaded(self.alias, module)


class AliasFinder(importlib.abc.MetaPathFinder):
    def __init__(self, aliases: dict[str, str], fresh: str = "", loaded=None) -> None:
        self.aliases = aliases
        self.fresh, _, self.entry = fresh.partition(":")
        self.entry, _, mode = self.entry.partition(":")
        self.alone = mode == "alone"  # only the entry module is made again (the old file read its settings at import; the rest did not)
        self.loaded = loaded
        self.seen: set[str] = set()  # the aliases imported since the last fresh start

    def purge(self) -> None:
        """A new start of the service: its modules are made again, and the settings are read again."""
        prefix = self.fresh + "."
        for name in list(sys.modules):
            if name.startswith(prefix):
                del sys.modules[name]
        for old, new in self.aliases.items():
            for name in list(sys.modules):
                if (name == old or name.startswith(old + ".")) and (new + name[len(old):]).startswith(prefix):
                    del sys.modules[name]
        from spot_api.common import config
        config.reset_settings()
        self.seen.clear()

    def find_spec(self, fullname, path=None, target=None):
        for old, new in self.aliases.items():
            if fullname == old or fullname.startswith(old + "."):
                real = new + fullname[len(old):]
                if self.fresh and self.alone and fullname == self.entry:
                    sys.modules.pop(real, None)
                elif self.fresh and not self.alone and real.startswith(self.fresh + "."):
                    if fullname == self.entry and real in sys.modules:
                        self.purge()
                    elif fullname in self.seen:
                        sys.modules.pop(real, None)  # this one module, made again
                try:
                    importlib.import_module(real)
                except ModuleNotFoundError:
                    return None
                self.seen.add(fullname)
                return importlib.util.spec_from_loader(fullname, _AliasLoader(real, fullname, self.loaded))
        return None


def install(aliases: dict[str, str], fresh: str = "", loaded=None) -> AliasFinder | None:
    if not aliases:
        return None
    finder = AliasFinder(aliases, fresh, loaded)
    sys.meta_path.insert(0, finder)
    for old in aliases:
        sys.modules.pop(old, None)  # a module of that name imported earlier is not the API's
    return finder


def pytest_configure(config) -> None:
    compat = os.environ.get("SPOT_LEGACY_COMPAT", "").strip()
    module = importlib.import_module(compat) if compat else None
    install(json.loads(os.environ.get("SPOT_LEGACY_ALIASES", "") or "{}"), os.environ.get("SPOT_LEGACY_FRESH", "").strip(),
            getattr(module, "loaded", None))
    if module is not None:  # a module that adapts the API's application to the old tests' way of using it, once the aliases are in
        module.install()
