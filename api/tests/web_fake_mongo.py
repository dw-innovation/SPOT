"""A small in-memory MongoDB for the website's routes: the Python twin of the website's
`frontend/tests/unit/helpers/fakeMongo.ts`, with pymongo's names (insert_one, find_one by fields, update_one with $set
and $push and upsert, count_documents, the disk limit's find/sort/limit and delete_many, the index calls, and
collStats/dbStats answered as MongoDB answers them, a document's size being the length of its JSON)."""

from __future__ import annotations

import datetime as dt
import itertools

from spot_api.web.jsjson import stringify

DISK_BYTES = 10_000_000
_ids = itertools.count(1)


def _matches(doc: dict, filt: dict) -> bool:
    for key, want in filt.items():
        have = doc.get(key)
        if isinstance(want, dict):
            if "$gte" in want:
                if not (isinstance(have, dt.datetime) and have >= want["$gte"]):
                    return False
                continue
            if "$lte" in want:
                if not (isinstance(have, dt.datetime) and have <= want["$lte"]):
                    return False
                continue
            if "$in" in want:
                if have not in want["$in"]:
                    return False
                continue
        if have != want or (key not in doc and want is not None):
            return False
    return True


class _Result:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class _Cursor:
    def __init__(self, docs):
        self.docs = list(docs)

    def sort(self, field, direction=1):
        def key(d):
            value = d.get(field)
            if value is None:
                return (0, 0)
            return (1, value.timestamp() if isinstance(value, dt.datetime) else value)
        self.docs.sort(key=key, reverse=direction < 0)
        return self

    def limit(self, n):
        self.docs = self.docs[:n]
        return self

    def __iter__(self):
        return iter([{"_id": d.get("_id")} for d in self.docs])


class FakeCollection:
    def __init__(self, store, name):
        self.store, self.name = store, name
        self.indexes: list = []

    @property
    def docs(self) -> list:
        return self.store.docs(self.name)

    def insert_one(self, doc):
        if self.store.fail:
            raise RuntimeError(self.store.fail)
        doc.setdefault("_id", "oid-%d" % next(_ids))
        self.docs.append(dict(doc))
        return _Result(inserted_id=doc["_id"], acknowledged=True)

    def find_one(self, filt):
        if self.store.fail:
            raise RuntimeError(self.store.fail)
        return next((d for d in self.docs if _matches(d, filt)), None)

    def count_documents(self, filt):
        if self.store.fail:
            raise RuntimeError(self.store.fail)
        return sum(1 for d in self.docs if _matches(d, filt))

    def update_one(self, filt, update, upsert=False):
        if self.store.fail:
            raise RuntimeError(self.store.fail)
        doc = next((d for d in self.docs if _matches(d, filt)), None)
        if doc is None and upsert:
            doc = dict(filt)
            self.docs.append(doc)
        if doc is None:
            return _Result(matched_count=0)
        doc.update(update.get("$set", {}))
        for key, value in update.get("$push", {}).items():
            each = value.get("$each", [value]) if isinstance(value, dict) else [value]
            items = list(doc.get(key) or []) + list(each)
            if isinstance(value, dict) and "$slice" in value:
                items = items[value["$slice"]:]
            doc[key] = items
        return _Result(matched_count=1)

    def find(self, filt=None, projection=None):
        return _Cursor([d for d in self.docs if _matches(d, filt or {})])

    def delete_many(self, filt):
        ids = filt["_id"]["$in"]
        before = len(self.docs)
        self.docs[:] = [d for d in self.docs if d.get("_id") not in ids]
        return _Result(deleted_count=before - len(self.docs))

    def create_indexes(self, models):
        self.indexes.extend(models)
        return []

    def create_index(self, keys, **options):
        self.store.ttl.append({"collection": self.name, "options": options})
        return options.get("name", "ok")

    def list_indexes(self):
        return [o["options"] for o in self.store.ttl if o["collection"] == self.name]

    def drop_index(self, name):
        self.store.ttl[:] = [o for o in self.store.ttl if not (o["collection"] == self.name and o["options"].get("name") == name)]


class FakeDb:
    def __init__(self, store):
        self.store = store

    def __getitem__(self, name):
        return self.store.collection(name)

    def command(self, cmd):
        if "collStats" in cmd:
            docs = self.store.docs(cmd["collStats"])
            return {"size": sum(len(stringify(d)) for d in docs), "count": len(docs)}
        if "dbStats" in cmd:
            return {"fsTotalSize": DISK_BYTES}
        return {"ok": 1}


class FakeMongo:
    """`FakeMongo().factory` is the WebStore's client factory; `docs(name)` is the store's list of documents."""

    def __init__(self):
        self._docs: dict[str, list] = {}
        self._collections: dict[str, FakeCollection] = {}
        self.ttl: list = []
        self.fail: str | None = None  # every call raises this, when set (a database that is down)
        self.db = FakeDb(self)
        self.calls: list = []

    def docs(self, name):
        return self._docs.setdefault(name, [])

    def collection(self, name):
        if name not in self._collections:
            self._collections[name] = FakeCollection(self, name)
        return self._collections[name]

    # the client
    def factory(self, uri, **options):
        self.calls.append((uri, options))
        return self

    def __getitem__(self, name):
        return self.db

    def get_default_database(self, default=None):
        return self.db

    def close(self):
        pass
