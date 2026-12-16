"""The NLP: a sentence into an IMR with the LLM hub.

    from spot_api.nlp import NlpModule      # create_app([NlpModule(), ...])

Importing the package loads nothing (no LLM client, no Mongo driver, no prompt, no settings); see `module.py` and `main.py`.
"""

from __future__ import annotations


def __getattr__(name: str):
    if name == "NlpModule":
        from .module import NlpModule
        return NlpModule
    raise AttributeError(name)
