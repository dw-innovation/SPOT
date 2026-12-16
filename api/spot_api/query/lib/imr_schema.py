"""The IMR contract: schemas/imr.v2.json, in its two forms.

- `RESOLVED` (the schema's root): what /run-spot-query and /get-pg-query accept. The area is
  resolved to a GeoJSON geometry or a box, and there is at least one node.
- `DRAFT` (`definitions.Draft`): what /validate-spot-query accepts, the form the NLP API and the
  frontend's chat conversion produce before the frontend resolves the area: an area by name, a
  bbox area whose box is the map view still to come, and no nodes for an answer with nothing
  to search.

Other services keep byte-identical copies of the file (see the README); change the version in
its `$id` and file name for a change that rejects what the previous version accepted.
"""

import json
from pathlib import Path

from jsonschema import Draft7Validator
from jsonschema.exceptions import ValidationError, best_match

from ..assets import assets_dir

SCHEMA_FILE = assets_dir() / "schemas" / "imr.v2.json"

with open(SCHEMA_FILE, "r", encoding="utf-8") as file:
    SCHEMA = json.load(file)


def draft_schema(schema: dict) -> dict:
    """`definitions.Draft` as a schema of its own (its references point into `definitions`)."""
    return {**schema["definitions"]["Draft"], "definitions": schema["definitions"]}


RESOLVED = Draft7Validator(SCHEMA)
DRAFT = Draft7Validator(draft_schema(SCHEMA))


def _check(validator: Draft7Validator, spot_query) -> None:
    # as jsonschema.validate does: raise the most relevant error, not the first one found
    error = best_match(validator.iter_errors(spot_query))
    if error is not None:
        raise error


def check_resolved(spot_query) -> None:
    """Raise jsonschema's ValidationError unless the query can run."""
    _check(RESOLVED, spot_query)


def check_draft(spot_query) -> None:
    """Raise jsonschema's ValidationError unless the query is a valid draft."""
    _check(DRAFT, spot_query)


def error_message(error) -> str:
    """The text a 400 answers with: a jsonschema error as one line with its place, any other
    error (a ValueError with its code first) as it is.

    jsonschema's own text appends the whole failing part of the schema and of the query, many
    lines the frontend showed to the user as they were.
    """
    if isinstance(error, ValidationError):
        place = "/".join(str(part) for part in error.absolute_path) or "the query"
        return f"schemaInvalid: {error.message} (at {place})"
    return str(error)
