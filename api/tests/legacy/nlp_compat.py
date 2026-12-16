"""What the old NLP tests expect of an import that the API's module does at start instead (test-only; nothing here is
in the API).

The old `llmhub_inference` opened the debug log file when it was imported; in the API it is opened when the service starts
(`NlpModule.startup`). The old tests import the module and then write log lines, so each time the module is imported here
the file is opened (a no-op when `LOG_FILE` is empty). The old `main` also had `service_auth` imported under that name.
"""

from __future__ import annotations


def install() -> None:
    return None


def loaded(alias: str, module) -> None:
    if alias == "llmhub_inference":
        module.setup_debug_log()
    elif alias == "main":  # the old `main` imported `service_auth` by its name, and its tests mint tokens through `sys.modules`
        import importlib
        importlib.import_module("service_auth")
        importlib.import_module("llmhub_inference")  # (the old `main` imported it, and some tests read it from sys.modules)
