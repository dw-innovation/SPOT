"""The IMR schema imr.v2 (INF20), the number rules' test vectors, and their copies in the
Lodestar checkouts.

The query API owns `app/schemas/imr.v2.json`, the contract it enforces. The NLP API, the
frontend, the chat API and this benchmark keep byte-identical copies, each with its own drift
test; `python -m e2e schema` compares all of them with the source in one go (exit 1 when a copy
differs or is missing). The gold IMRs of the case sets are checked against this benchmark's
copy in e2e/tests/test_schema.py.

The query API also owns `app/tests/data/length_vectors.v1.json`, the test vectors of how numbers
and lengths are read ("1,100 m" is 1100 m); the NLP, the frontend and this benchmark keep
byte-identical copies and run every vector against their own reader. `python -m e2e schema`
compares those copies too.

The schema's root is the form the query API runs (area resolved, at least one node);
`definitions.Draft` is the form before the area is resolved, which the NLP and the frontend's
chat conversion produce and /validate-spot-query accepts.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .config import E2E_DIR, REPO_DIR, Settings

COPY = E2E_DIR / "schemas" / "imr.v2.json"
SOURCE = ("kid2-spot-osm-query-api", "app/schemas/imr.v2.json")
COPIES = (
    ("kid2-spot-central-nlp-api", "app/schemas/imr.v2.json"),
    ("kid2-spot-frontend", "schemas/imr.v2.json"),
    ("Spot-Chatbot", "schemas/imr.v2.json"),
    ("kid2-spot-benchmark", "e2e/schemas/imr.v2.json"),
)

VECTORS_COPY = E2E_DIR / "tests" / "data" / "length_vectors.v1.json"
VECTORS_SOURCE = ("kid2-spot-osm-query-api", "app/tests/data/length_vectors.v1.json")
VECTORS_COPIES = (
    ("kid2-spot-central-nlp-api", "tests/data/length_vectors.v1.json"),
    ("kid2-spot-frontend", "tests/unit/fixtures/length_vectors.v1.json"),
    ("kid2-spot-benchmark", "e2e/tests/data/length_vectors.v1.json"),
)

# The service token (session 19): one file, run by every service and by this harness.
AUTH_SOURCE = ("kid2-spot-osm-query-api", "app/service_auth.py")
AUTH_COPIES = (
    ("kid2-spot-central-nlp-api", "app/service_auth.py"),
    ("kid2-spot-osm-tag-search-api", "app/service_auth.py"),
    ("Spot-Chatbot", "spot_chat/service_auth.py"),
    ("kid2-spot-benchmark", "e2e/service_auth.py"),
)

# The speed indexes (session 22): the query API's copy is the source (the expressions must be the ones
# its SQL writes); the GitHub importer and this benchmark's loader run their copies after an import.
SPEED_SOURCE = ("kid2-spot-osm-query-api", "app/tests/data/speed.sql")
SPEED_COPIES = (
    ("SPOT-osm2pgsql-docker", "sql/speed.sql"),
    ("kid2-spot-benchmark", "stack/loader/sql/speed.sql"),
)

# The tag list (session 23a, the user's decision B): the tag search's list is the one master; the
# umbrella and the chat ship copies made by their scripts/tag_list.py.
TAG_LIST_SOURCE = ("kid2-spot-osm-tag-search-api", "datasets/SPOT_OSM-tag-bundles.csv")
TAG_LIST_COPIES = (
    ("kid2-spot", "SPOT_OSM-tag-bundles.csv"),
    ("Spot-Chatbot", "data/SPOT_OSM-tag-bundles.csv"),
)

# what is compared: (label, source, copies)
FAMILIES = {
    "service_auth": ("the query API's service_auth.py", AUTH_SOURCE, AUTH_COPIES),
    "imr": ("the query API's schema", SOURCE, COPIES),
    "lengths": ("the query API's length vectors", VECTORS_SOURCE, VECTORS_COPIES),
    "speed_sql": ("the query API's speed.sql", SPEED_SOURCE, SPEED_COPIES),
    "tag_list": ("the tag search's tag list", TAG_LIST_SOURCE, TAG_LIST_COPIES),
}


def load(path: Path = COPY) -> dict:
    return json.loads(path.read_text("utf-8"))


def draft_schema(schema: dict) -> dict:
    """`definitions.Draft` as a schema of its own (its references point into `definitions`)."""
    return {**schema["definitions"]["Draft"], "definitions": schema["definitions"]}


def checkout(settings: Settings, repository: str) -> Path:
    if repository == "kid2-spot-benchmark":
        return REPO_DIR
    if repository == "Spot-Chatbot":
        return Path(os.getenv("SPOT_CHATBOT_DIR", settings.root.parent / "Spot-Chatbot"))
    return settings.root / repository


def check(settings: Settings, family: str = "imr") -> list[tuple[str, Path, str]]:
    """(repository, file, state) for the source and every copy of one family ("imr" or
    "lengths"); state is "source", "same", "differs" or "missing" ("missing" for the source too
    when its checkout lacks it)."""
    _, source_at, copies = FAMILIES[family]
    source = checkout(settings, source_at[0]) / source_at[1]
    rows = [(source_at[0], source, "source" if source.exists() else "missing")]
    reference = source.read_bytes() if source.exists() else None
    for repository, relative in copies:
        path = checkout(settings, repository) / relative
        if not path.exists():
            state = "missing"
        elif reference is None:
            state = "differs"
        else:
            state = "same" if path.read_bytes() == reference else "differs"
        rows.append((repository, path, state))
    return rows


def main(settings: Settings, families=tuple(FAMILIES)) -> int:
    failed = False
    for family in families:
        label, source_at, _ = FAMILIES[family]
        rows = check(settings, family)
        for repository, path, state in rows:
            print(f"{state:8s} {repository:28s} {path}")
        bad = [row for row in rows if row[2] in ("differs", "missing")]
        if bad:
            print(f"{len(bad)} of {len(rows)} not in line with {label}: copy "
                  f"{source_at[0]}/{source_at[1]} over them")
            failed = True
        else:
            print(f"all {len(rows) - 1} copies equal {label}")
    return 1 if failed else 0
