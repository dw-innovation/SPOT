"""Reindexing fills a new index and swaps an alias, so the search never goes down.

Before, a run deleted the live index (`--clear_index`) and refilled it for minutes, a run
without that flag appended a second copy of every entry, and bulk errors were ignored. The
invented Elasticsearch below keeps indices, aliases and documents in memory, as the real one does.
"""

from datetime import datetime, timezone

import pytest

from app.search_engine.index import manual_mapping_documents
from app.search_engine.index_colors import colour_documents
from app.search_engine.reindex import IndexingError, document_id, rebuild


class Indices:
    def __init__(self, es):
        self.es = es

    def exists(self, index):
        return index in self.es.docs or index in self.es.aliases

    def exists_alias(self, name):
        return name in self.es.aliases

    def get_alias(self, name):
        return {index: {"aliases": {name: {}}} for index in self.es.aliases[name]}

    def get(self, index, **_):
        prefix = index.rstrip("*")
        return {name: {} for name in self.es.docs if name.startswith(prefix)}

    def create(self, index, settings=None, mappings=None):
        assert index not in self.es.docs and index not in self.es.aliases
        self.es.docs[index] = {}
        self.es.log.append(("create", index))

    def delete(self, index, **_):
        self.es.docs.pop(index, None)
        self.es.log.append(("delete", index))

    def refresh(self, index):
        pass

    def update_aliases(self, actions):
        self.es.log.append(("aliases", actions))
        for action in actions:  # applied together: the service never sees a state in between
            (kind, args), = action.items()
            if kind == "add":
                self.es.aliases.setdefault(args["alias"], set()).add(args["index"])
            elif kind == "remove":
                self.es.aliases[args["alias"]].discard(args["index"])
            elif kind == "remove_index":
                self.es.docs.pop(args["index"])


class InventedElasticsearch:
    def __init__(self, fail_after=None):
        self.docs, self.aliases, self.log, self.fail_after = {}, {}, [], fail_after
        self.indices = Indices(self)

    def bulk(self, operations):
        items = []
        for action, doc in zip(operations[::2], operations[1::2]):
            index, doc_id = action["index"]["_index"], action["index"]["_id"]
            if self.fail_after is not None and len(self.docs[index]) >= self.fail_after:
                items.append({"index": {"_id": doc_id, "error": {"type": "mapper_parsing_exception"}}})
                continue
            self.docs[index][doc_id] = doc
            items.append({"index": {"_id": doc_id, "result": "created"}})
        return {"errors": any("error" in item["index"] for item in items), "items": items}

    def count(self, index):
        return {"count": sum(len(self.docs[i]) for i in self.aliases.get(index, {index}))}

    def search_target(self, alias):
        return sorted(self.aliases.get(alias, {alias} if alias in self.docs else set()))


def at(second):
    return datetime(2026, 11, 27, 9, 0, second, tzinfo=timezone.utc)


DOCS = [(document_id("b1", word), {"name": word}) for word in ("pub", "bar", "tavern")]


def test_a_run_fills_a_new_index_and_points_the_alias_at_it():
    es = InventedElasticsearch()
    result = rebuild(es, "tags", iter(DOCS), now=at(0))
    assert result["index"] == "tags-20261127090000" and result["count"] == 3
    assert es.search_target("tags") == ["tags-20261127090000"]


def test_a_second_run_does_not_duplicate_and_keeps_one_version_to_roll_back():
    es = InventedElasticsearch()
    for second in (0, 1, 2):
        rebuild(es, "tags", iter(DOCS), now=at(second))
    assert es.count("tags") == {"count": 3}
    assert es.search_target("tags") == ["tags-20261127090002"]
    assert sorted(es.docs) == ["tags-20261127090001", "tags-20261127090002"]


def test_the_alias_moves_in_one_step():
    es = InventedElasticsearch()
    rebuild(es, "tags", iter(DOCS), now=at(0))
    rebuild(es, "tags", iter(DOCS), now=at(1))
    _, actions = [entry for entry in es.log if entry[0] == "aliases"][-1]
    assert actions == [{"add": {"index": "tags-20261127090001", "alias": "tags"}},
                       {"remove": {"index": "tags-20261127090000", "alias": "tags"}}]


def test_an_index_filled_before_the_change_is_replaced_in_the_same_step():
    es = InventedElasticsearch()
    es.docs["tags"] = {"old": {"name": "pub"}}  # the concrete index the old script filled
    result = rebuild(es, "tags", iter(DOCS), now=at(0))
    assert result["before"] == ["tags"]
    _, actions = [entry for entry in es.log if entry[0] == "aliases"][-1]
    assert {"remove_index": {"index": "tags"}} in actions and len(actions) == 2
    assert es.search_target("tags") == ["tags-20261127090000"]


def test_a_failed_document_stops_the_run_and_the_old_index_keeps_serving():
    es = InventedElasticsearch()
    rebuild(es, "tags", iter(DOCS), now=at(0))
    es.fail_after = 1
    with pytest.raises(IndexingError, match="2 of 3 documents failed"):
        rebuild(es, "tags", iter(DOCS), now=at(1))
    assert es.search_target("tags") == ["tags-20261127090000"]
    assert sorted(es.docs) == ["tags-20261127090000"]


def test_an_id_sent_twice_is_a_wrong_count():
    es = InventedElasticsearch()
    with pytest.raises(IndexingError, match="holds 3 documents, 4 were sent"):
        rebuild(es, "tags", iter(DOCS + DOCS[:1]), now=at(0))
    assert es.docs == {} and es.aliases == {}


def test_large_inputs_go_in_batches():
    es = InventedElasticsearch()
    many = [(document_id(n), {"name": str(n)}) for n in range(1203)]
    calls = []
    original = es.bulk
    es.bulk = lambda operations: calls.append(len(operations) // 2) or original(operations)
    assert rebuild(es, "tags", iter(many), now=at(0))["count"] == 1203
    assert calls == [500, 500, 203]


class Model:
    def encode(self, text):
        return [0.0]


def test_manual_mapping_ids_are_the_bundle_and_the_descriptor():
    rows = [{"cluster_id": "b1", "key": " Pub ", "imr": [{"key": "amenity", "operator": "=", "value": "***ANY***"}],
             "descriptors": ["pub"]}]
    [(doc_id, doc)] = manual_mapping_documents(rows, Model())
    assert doc_id == document_id("b1", "pub") and doc["name"] == "pub"
    assert doc["imr"][0]["value"] == "***any***"


def test_a_colour_written_twice_in_a_row_is_one_document():
    rows = [{"Colour Descriptors": "red, dark red, dark red", "Colour Values": "red, #ff0000"}]
    names = [doc["name"] for _, doc in colour_documents(rows)]
    assert names == ["red", "dark red"]
