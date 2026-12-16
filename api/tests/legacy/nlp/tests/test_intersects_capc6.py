"""The one-shot may write a relation of type 'intersects' (two things that meet or cross); it passes through
and the final check reads it (imr.v2)."""

import asyncio
import copy
import importlib
import sys
from pathlib import Path

import pytest

from app import adopt_generation as adopt

API = Path(__file__).resolve().parents[4]
ROOT = API / "data" / "nlp"   # the prompt and the schema (the old service's folder held them beside app/)
STREET = [{"or": [{"key": "highway", "operator": "=", "value": "residential"}]}]
RIVER = [{"or": [{"key": "waterway", "operator": "=", "value": "river"}]}]


@pytest.fixture(autouse=True)
def invented_services(monkeypatch):
    index = {"street": STREET, "river": RIVER}

    async def search(word):
        return [{"imr": copy.deepcopy(index[word])}] if word in index else []

    monkeypatch.setattr(adopt, "search_osm_tag", search)


def parsed(relation):
    return {"area": {"type": "area", "value": "invented town"},
            "entities": [{"id": 0, "name": "street", "type": "nwr"}, {"id": 1, "name": "river", "type": "nwr"}],
            "relations": [relation]}


def test_an_intersects_relation_passes_through_and_the_final_check_reads_it():
    imr = asyncio.run(adopt.adopt_generation(parsed({"source": 0, "target": 1, "type": "intersects"})))["imr"]
    assert imr["edges"] == [{"source": 0, "target": 1, "type": "intersects"}]
    sys.path.insert(0, str(ROOT / "app"))
    try:
        assert importlib.import_module("imr_check").imr_problem(imr) is None
    finally:
        sys.path.pop(0)


def test_the_prompt_teaches_it():
    prompt = (ROOT / "data" / "prompt.txt").read_text(encoding="utf-8")
    assert '"intersects"' in prompt and "where two named streets meet" in prompt
