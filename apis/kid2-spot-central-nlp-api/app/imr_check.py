"""The final IMR is checked against the IMR contract before it is sent on.

`schemas/imr.v2.json` is a byte-identical copy of the query API's
`app/schemas/imr.v2.json`, which owns it (tests/test_imr_check.py fails when the two drift).
The NLP's answer is a draft in that schema's terms: the frontend resolves the area later, so
the check uses `definitions.Draft`, the form /validate-spot-query accepts. An answer with no
nodes (nothing to search) is a valid draft.
"""

import json
from pathlib import Path

from jsonschema import Draft7Validator
from jsonschema.exceptions import best_match

SCHEMA_FILE = Path(__file__).resolve().parent / "schemas" / "imr.v2.json"

with open(SCHEMA_FILE, "r", encoding="utf-8") as file:
    SCHEMA = json.load(file)

# `definitions` is copied in, so the $ref pointers inside Draft resolve.
DRAFT = Draft7Validator({**SCHEMA["definitions"]["Draft"], "definitions": SCHEMA["definitions"]})


def imr_problem(imr) -> str | None:
    """None when the IMR is a valid draft, else where and why it is not, in one line."""
    error = best_match(DRAFT.iter_errors(imr))
    if error is None:
        return None
    where = "/".join(str(part) for part in error.absolute_path) or "(the IMR)"
    return f"{where}: {error.message}"
