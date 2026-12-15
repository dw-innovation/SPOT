"""The copy of the query API's IMR schema (schemas/imr.v2.json) and the chat's vocabulary.

The query API owns the schema; this repository keeps a byte-identical copy. The chat writes
its own query format, which the frontend converts to an IMR, so what must agree with the
schema is the chat's vocabulary: operators, relation types and cluster sizes.
"""

import json
import os
from pathlib import Path

import pytest

from spot_chat import query, schema

ROOT = Path(__file__).resolve().parents[1]
COPY = ROOT / "schemas" / "imr.v2.json"
IMR = json.loads(COPY.read_text("utf-8"))
DEFS = IMR["definitions"]


def test_the_copy_is_the_query_apis_schema():
    source = os.getenv("IMR_SCHEMA_SOURCE")
    source = Path(source) if source else ROOT.parent / "kid2-spot-osm-query-api" / "app" / "schemas" / "imr.v2.json"
    if not source.exists():
        pytest.skip(f"the query API's schema is not checked out at {source} (set IMR_SCHEMA_SOURCE)")
    assert COPY.read_bytes() == source.read_bytes(), f"{COPY} differs from {source}: copy the query API's file"


def test_the_copy_is_version_1():
    assert IMR["$id"] == "urn:spot:imr:v2"


def test_the_chat_uses_the_schemas_operators():
    assert set(schema.OPERATORS) == set(DEFS["Condition"]["properties"]["operator"]["enum"])


def test_the_chat_writes_only_the_schemas_relation_types():
    allowed = {DEFS["DistanceEdge"]["properties"]["type"]["const"], DEFS["ContainsEdge"]["properties"]["type"]["const"]}
    ids = {0, 1}
    written = {query.normalize_relation({"source": 0, "target": 1, "type": t, "value": "100 m"}, ids)["type"]
               for t in ("distance", "contains")}
    assert written == allowed
    with pytest.raises(query.QueryError):
        query.normalize_relation({"source": 0, "target": 1, "type": "touches"}, ids)


def test_chat_clusters_fit_the_schema():
    cluster = query.normalize_entity({"name": "bench", "type": "cluster", "minPoints": 2}, 0)
    rule = DEFS["Cluster"]["properties"]["minPoints"]
    assert rule["type"] == "integer" and isinstance(cluster["minPoints"], int)
    assert cluster["minPoints"] >= rule["minimum"]
    assert cluster.get("maxDistance", schema.DEFAULT_CLUSTER_DISTANCE)
