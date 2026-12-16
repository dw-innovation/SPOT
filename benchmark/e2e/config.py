"""Where the harness finds the local stack, the frontend checkout and its work folder.

Every value can be overridden by an environment variable; the defaults match `stack.sh` and
`compose.lodestar.yml` (all services on 127.0.0.1, see README.md).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

E2E_DIR = Path(__file__).resolve().parent
REPO_DIR = E2E_DIR.parent


def _root() -> Path:
    return Path(os.getenv("LODESTAR_ROOT", REPO_DIR.parent))


def _work() -> Path:
    chatbot = Path(os.getenv("SPOT_CHATBOT_DIR", _root() / "api" / "tools" / "chat"))
    return Path(os.getenv("LODESTAR_WORK", chatbot / "data" / "work"))


@dataclass
class Settings:
    nlp: str = "http://127.0.0.1:5812"
    chat: str = "http://127.0.0.1:5813"
    tagsearch: str = "http://127.0.0.1:5810"
    query: str = "http://127.0.0.1:5811"
    jwt_secret: str = "lodestar-local-only"
    chat_key: str = "lodestar-local-only"
    # What the frontend sends to the NLP (src/app/api/transformSentence/route.ts): the model
    # comes from its NLP_MODEL setting; production uses the LLM hub.
    nlp_model: str = "llmhub"
    nlp_environment: str = "production"
    # Seconds a hop may take before the harness gives up on it. The frontend's routes stop at
    # 60 s (maxDuration); the harness waits longer so the report can show the tail.
    hop_timeout: float = 90.0
    root: Path = field(default_factory=_root)
    work: Path = field(default_factory=_work)
    frontend: Path | None = None
    # "docker" runs the frontend code in the node image the frontend pins (.nvmrc); anything
    # else is taken as the path of a local node binary (22 or newer).
    node: str = "docker"
    node_image: str = "node:22.21.1"

    def __post_init__(self) -> None:
        if self.frontend is None:
            self.frontend = self.root / "kid2-spot-frontend"

    @property
    def geocode_dir(self) -> Path:
        return self.work / "e2e" / "geocode" / "nominatim"

    @property
    def runs_dir(self) -> Path:
        return self.work / "e2e" / "runs"


def load_settings() -> Settings:
    env = os.getenv
    settings = Settings(
        nlp=env("LODESTAR_NLP_URL", Settings.nlp),
        chat=env("LODESTAR_CHAT_URL", Settings.chat),
        tagsearch=env("LODESTAR_TAGSEARCH_URL", Settings.tagsearch),
        query=env("LODESTAR_QUERY_URL", Settings.query),
        jwt_secret=env("LODESTAR_JWT_SECRET", Settings.jwt_secret),
        chat_key=env("LODESTAR_CHAT_KEY", Settings.chat_key),
        nlp_model=env("LODESTAR_NLP_REQUEST_MODEL", Settings.nlp_model),
        hop_timeout=float(env("LODESTAR_HOP_TIMEOUT", Settings.hop_timeout)),
        node=env("LODESTAR_NODE", Settings.node),
        node_image=env("LODESTAR_NODE_IMAGE", Settings.node_image),
    )
    if env("LODESTAR_FRONTEND"):
        settings.frontend = Path(env("LODESTAR_FRONTEND"))
    return settings
