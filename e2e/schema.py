"""The IMR schema imr.v1 (INF20) and its copies in the Lodestar checkouts.

The query API owns `app/schemas/imr.v1.json`, the contract it enforces. The NLP API, the
frontend, the chat API and this benchmark keep byte-identical copies, each with its own drift
test; `python -m e2e schema` compares all of them with the source in one go (exit 1 when a copy
differs or is missing). The gold IMRs of the case sets are checked against this benchmark's
copy in e2e/tests/test_schema.py.

The schema's root is the form the query API runs (area resolved, at least one node);
`definitions.Draft` is the form before the area is resolved, which the NLP and the frontend's
chat conversion produce and /validate-spot-query accepts.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .config import E2E_DIR, REPO_DIR, Settings

COPY = E2E_DIR / "schemas" / "imr.v1.json"
SOURCE = ("kid2-spot-osm-query-api", "app/schemas/imr.v1.json")
COPIES = (
    ("kid2-spot-central-nlp-api", "app/schemas/imr.v1.json"),
    ("kid2-spot-frontend", "schemas/imr.v1.json"),
    ("Spot-Chatbot", "schemas/imr.v1.json"),
    ("kid2-spot", "e2e/schemas/imr.v1.json"),
)


def load(path: Path = COPY) -> dict:
    return json.loads(path.read_text("utf-8"))


def draft_schema(schema: dict) -> dict:
    """`definitions.Draft` as a schema of its own (its references point into `definitions`)."""
    return {**schema["definitions"]["Draft"], "definitions": schema["definitions"]}


def checkout(settings: Settings, repository: str) -> Path:
    if repository == "kid2-spot":
        return REPO_DIR
    if repository == "Spot-Chatbot":
        return Path(os.getenv("SPOT_CHATBOT_DIR", settings.root.parent / "Spot-Chatbot"))
    return settings.root / repository


def check(settings: Settings) -> list[tuple[str, Path, str]]:
    """(repository, file, state) for the source and every copy; state is "source", "same",
    "differs" or "missing" ("missing" for the source too when its checkout lacks it)."""
    source = checkout(settings, SOURCE[0]) / SOURCE[1]
    rows = [(SOURCE[0], source, "source" if source.exists() else "missing")]
    reference = source.read_bytes() if source.exists() else None
    for repository, relative in COPIES:
        path = checkout(settings, repository) / relative
        if not path.exists():
            state = "missing"
        elif reference is None:
            state = "differs"
        else:
            state = "same" if path.read_bytes() == reference else "differs"
        rows.append((repository, path, state))
    return rows


def main(settings: Settings) -> int:
    rows = check(settings)
    for repository, path, state in rows:
        print(f"{state:8s} {repository:28s} {path}")
    bad = [row for row in rows if row[2] in ("differs", "missing")]
    if bad:
        print(f"{len(bad)} of {len(rows)} not in line with the query API's schema: copy "
              f"{SOURCE[0]}/{SOURCE[1]} over them")
        return 1
    print(f"all {len(rows) - 1} copies equal the query API's schema")
    return 0
