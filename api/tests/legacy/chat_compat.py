"""What the old chat tests expect of an import that the API's module does at start instead (test-only; nothing here is
in the API).

The old `api.py` read its settings, made the model client and checked the service token's secret when it was imported (and
raised on a junk setting). In the API that is `configure()`, called when the service starts; the old tests import `api` and
use its settings at once, and some import it again with other settings to see the start refused, so each time the module
is imported here it is configured.
"""

from __future__ import annotations


def install() -> None:
    return None


def loaded(alias: str, module) -> None:
    if alias == "api":
        module.configure()
