"""INF20: this benchmark's copy of the IMR schema, the gold IMRs against it, `e2e schema`."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import pytest

from e2e import cases, schema
from e2e.config import REPO_DIR, Settings

OUTLINE = {"type": "Polygon", "coordinates": [[[7.0, 50.7], [7.2, 50.7], [7.2, 50.8], [7.0, 50.7]]]}


def gold_imrs():
    out = []
    for name in cases.available_sets():
        for case in cases.load_cases(cases.set_path(name)):
            imr = (case.info.get("gold") or {}).get("imr")
            if imr:
                out.append((f"{name}/{case.id}", imr))
    return out


def test_the_copy_is_the_query_apis_schema():
    source = os.getenv("IMR_SCHEMA_SOURCE")
    source = Path(source) if source else REPO_DIR.parent / "kid2-spot-osm-query-api" / "app" / "schemas" / "imr.v2.json"
    if not source.exists():
        pytest.skip(f"the query API's schema is not checked out at {source} (set IMR_SCHEMA_SOURCE)")
    assert schema.COPY.read_bytes() == source.read_bytes()


def test_every_gold_imr_fits_the_schema():
    jsonschema = pytest.importorskip("jsonschema")
    imr = schema.load()
    draft = jsonschema.Draft7Validator(schema.draft_schema(imr))
    resolved = jsonschema.Draft7Validator(imr)
    found = gold_imrs()
    assert len(found) >= 165
    for where, gold in found:
        assert draft.is_valid(gold), (where, [e.message for e in draft.iter_errors(gold)][:3])
        # once the frontend has the area's outline (or the map's box) it can run
        ready = copy.deepcopy(gold)
        area = ready["area"]
        for part in area.get("areas") or [area]:   # several areas (CAP-c3): each part
            if part["type"] == "area":
                part["geometry"] = OUTLINE
            elif part["type"] == "circle":
                part["center"] = [7.1, 50.7]
            elif part["type"] == "along":
                part["geometry"] = {"type": "LineString", "coordinates": [[7.0, 50.7], [7.2, 50.8]]}
            else:
                part["bbox"] = [7.0, 50.7, 7.2, 50.8]
        assert resolved.is_valid(ready), (where, [e.message for e in resolved.iter_errors(ready)][:3])


def _tree(tmp_path: Path, contents: dict[str, bytes | None], vectors: dict[str, bytes | None] | None = None) -> Settings:
    root = tmp_path / "lodestar"
    for repository, relative in (schema.SOURCE, *schema.COPIES):
        if repository in ("kid2-spot-benchmark", "Spot-Chatbot"):
            continue
        data = contents.get(repository, b"{}")
        if data is not None:
            path = root / repository / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    own = schema.VECTORS_COPY.read_bytes()
    for repository, relative in (schema.VECTORS_SOURCE, *schema.VECTORS_COPIES):
        data = (vectors or {}).get(repository, own)
        if repository != "kid2-spot-benchmark" and data is not None:
            path = root / repository / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    auth = schema.E2E_DIR.joinpath("service_auth.py").read_bytes()
    for repository, relative in (schema.AUTH_SOURCE, *schema.AUTH_COPIES):
        if repository == "kid2-spot-benchmark":
            continue
        base = tmp_path / "Spot-Chatbot" if repository == "Spot-Chatbot" else root / repository
        (base / relative).parent.mkdir(parents=True, exist_ok=True)
        (base / relative).write_bytes(auth)
    speed = (REPO_DIR / "stack" / "loader" / "sql" / "speed.sql").read_bytes()
    for repository, relative in (schema.SPEED_SOURCE, *schema.SPEED_COPIES):
        if repository != "kid2-spot-benchmark":
            (root / repository / relative).parent.mkdir(parents=True, exist_ok=True)
            (root / repository / relative).write_bytes(speed)
    for repository, relative in (schema.TAG_LIST_SOURCE, *schema.TAG_LIST_COPIES):
        base = tmp_path / "Spot-Chatbot" if repository == "Spot-Chatbot" else root / repository
        (base / relative).parent.mkdir(parents=True, exist_ok=True)
        (base / relative).write_bytes(b"index,descriptors,area/point,core/prop,tags\n")
    chat = tmp_path / "Spot-Chatbot" / "schemas" / "imr.v2.json"
    chat.parent.mkdir(parents=True, exist_ok=True)
    chat.write_bytes(contents.get("Spot-Chatbot", b"{}"))
    return Settings(root=root)


def test_check_names_each_copy(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SPOT_CHATBOT_DIR", str(tmp_path / "Spot-Chatbot"))
    own = schema.COPY.read_bytes()
    settings = _tree(tmp_path, {"kid2-spot-osm-query-api": own, "kid2-spot-central-nlp-api": own,
                                "kid2-spot-frontend": b'{"edited": true}', "Spot-Chatbot": own})
    states = {repository: state for repository, _, state in schema.check(settings)}
    assert states == {"kid2-spot-osm-query-api": "source", "kid2-spot-central-nlp-api": "same",
                      "kid2-spot-frontend": "differs", "Spot-Chatbot": "same", "kid2-spot-benchmark": "same"}
    assert schema.main(settings) == 1
    assert "differs  kid2-spot-frontend" in capsys.readouterr().out


def test_check_passes_when_all_copies_agree(tmp_path, monkeypatch):
    monkeypatch.setenv("SPOT_CHATBOT_DIR", str(tmp_path / "Spot-Chatbot"))
    own = schema.COPY.read_bytes()
    settings = _tree(tmp_path, {name: own for name, _ in (schema.SOURCE, *schema.COPIES)})
    assert schema.main(settings) == 0


def test_check_names_a_speed_sql_copy_that_differs(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SPOT_CHATBOT_DIR", str(tmp_path / "Spot-Chatbot"))
    settings = _tree(tmp_path, {})
    (settings.root / "SPOT-osm2pgsql-docker" / "sql" / "speed.sql").write_bytes(b"-- edited")
    states = {r: s for r, _, s in schema.check(settings, "speed_sql")}
    assert states == {"kid2-spot-osm-query-api": "source", "SPOT-osm2pgsql-docker": "differs", "kid2-spot-benchmark": "same"}
    assert schema.main(settings, families=("speed_sql",)) == 1


def test_a_missing_source_fails(tmp_path, monkeypatch):
    monkeypatch.setenv("SPOT_CHATBOT_DIR", str(tmp_path / "Spot-Chatbot"))
    settings = _tree(tmp_path, {"kid2-spot-osm-query-api": None})
    states = dict((r, s) for r, _, s in schema.check(settings))
    assert states["kid2-spot-osm-query-api"] == "missing"
    assert schema.main(settings) == 1


def test_the_length_vectors_are_the_query_apis():
    source = os.getenv("LENGTH_VECTORS_SOURCE")
    source = Path(source) if source else REPO_DIR.parent.joinpath("kid2-spot-osm-query-api", *schema.VECTORS_SOURCE[1].split("/"))
    if not source.exists():
        pytest.skip(f"the query API's length vectors are not checked out at {source} (set LENGTH_VECTORS_SOURCE)")
    assert schema.VECTORS_COPY.read_bytes() == source.read_bytes()


def test_check_names_a_length_vectors_copy_that_differs(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SPOT_CHATBOT_DIR", str(tmp_path / "Spot-Chatbot"))
    own = schema.COPY.read_bytes()
    settings = _tree(tmp_path, {name: own for name, _ in (schema.SOURCE, *schema.COPIES)},
                     {"kid2-spot-central-nlp-api": b'{"edited": true}'})
    states = {repository: state for repository, _, state in schema.check(settings, "lengths")}
    assert states == {"kid2-spot-osm-query-api": "source", "kid2-spot-central-nlp-api": "differs",
                      "kid2-spot-frontend": "same", "kid2-spot-benchmark": "same"}
    assert schema.main(settings) == 1
    assert "not in line with the query API's length vectors" in capsys.readouterr().out


def test_the_draft_form_keeps_the_definitions():
    imr = schema.load()
    draft = schema.draft_schema(imr)
    assert draft["required"] == ["area", "nodes"]
    assert draft["definitions"] is imr["definitions"]
    assert json.dumps(draft)  # plain JSON, usable by any validator


def test_check_names_a_tag_list_copy_that_differs(tmp_path, monkeypatch):
    """TagList-umbrella-copy, TagList-chat-copy: the umbrella's and the chat's tag lists are copies
    of the tag search's list, byte for byte."""
    monkeypatch.setenv("SPOT_CHATBOT_DIR", str(tmp_path / "Spot-Chatbot"))
    settings = _tree(tmp_path, {})
    (settings.root / "kid2-spot" / "SPOT_OSM-tag-bundles.csv").write_bytes(b"edited by hand\n")
    states = {r: s for r, _, s in schema.check(settings, "tag_list")}
    assert states == {"kid2-spot-osm-tag-search-api": "source", "kid2-spot": "differs", "Spot-Chatbot": "same"}
    assert schema.main(settings, families=("tag_list",)) == 1
