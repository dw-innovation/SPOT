"""The tag search: bundles of OSM tags found by word, by the fusion of BM25 and the sentence transformer's cosine.

    from spot_api.tagsearch import TagSearchModule      # create_app([TagSearchModule(), ...])
    from spot_api.tagsearch import search               # search("cafe", limit=5): the other modules' call, no HTTP

Importing the package loads nothing (no model, no Elasticsearch client, no settings); see `main.py`.
"""

from __future__ import annotations


def __getattr__(name: str):
    if name == "TagSearchModule":
        from .main import TagSearchModule
        return TagSearchModule
    raise AttributeError(name)


def search(word: str, limit: int = 1) -> list[dict]:
    """The best bundles for a word (what `GET /search_osm_tag_v2` answers), by a plain call. A blank word is no match."""
    from . import main
    word = " ".join(word.split())
    return main.find_bundles(word, limit) if word else []


def color(word: str) -> list | dict:
    """What `GET /color_mapping?color=` answers."""
    from . import main
    return main.func_color_mapping(word)


def check() -> str:
    """Whether the search index answers (what the NLP's health check asks), without loading the model."""
    from . import main
    return main._check_elasticsearch()
