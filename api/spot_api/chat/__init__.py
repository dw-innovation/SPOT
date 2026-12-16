"""The chat: a sentence (and the query so far) into the next query, with the tools, the policy and the guard.

    from spot_api.chat import ChatModule      # create_app([ChatModule(), ...])

Importing the package loads nothing (no settings, no model client, no tag list); see `module.py` and `main.py`.
"""

from __future__ import annotations

from ..common import service_auth  # noqa: F401  (the chat's own copy of the token check is the API's one; the old tests read it here)


def __getattr__(name: str):
    if name == "ChatModule":
        from .module import ChatModule
        return ChatModule
    raise AttributeError(name)
