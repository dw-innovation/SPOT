"""Every store that keeps records has a disk limit; the oldest records go
first and the newest stay. The limit parser, the pruning on a fake collection, the debug log's
size limit and the createdAt backfill. A real MongoDB is used by
NLP_TEST_MONGO=mongodb://127.0.0.1:27018 (the stack's; the tests below use a throw-away database)."""

import importlib
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP))
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tools" / "nlp"))  # backfill_created_at.py, a command-line tool
import backfill_created_at  # noqa: E402
import disk_limit  # noqa: E402


class FakeCursor:
    def __init__(self, docs):
        self.docs = docs

    def sort(self, field, direction):
        # a missing field sorts first, as in MongoDB
        self.docs = sorted(self.docs, key=lambda d: (field in d, d.get(field)), reverse=direction < 0)
        return self

    def limit(self, n):
        self.docs = self.docs[:n]
        return self

    def __iter__(self):
        return iter([{"_id": d["_id"]} for d in self.docs])


class FakeCollection:
    name = "nlpRequests"

    def __init__(self, docs=(), disk=1_000_000):
        self.docs, self.disk, self.deleted_batches = list(docs), disk, []
        self.database = self

    def size(self):
        return sum(len(str(d)) for d in self.docs)

    def command(self, name, *args, **kw):
        if name == "collStats":
            return {"size": self.size(), "count": len(self.docs)}
        if name == "dbStats":
            return {"fsTotalSize": self.disk}
        raise AssertionError(name)

    def find(self, query=None, projection=None):
        return FakeCursor(list(self.docs))

    def delete_many(self, query):
        ids = set(query["_id"]["$in"])
        self.deleted_batches.append(len(ids))
        self.docs = [d for d in self.docs if d["_id"] not in ids]

        class Result:
            deleted_count = len(ids)

        return Result

    def insert_one(self, doc):
        self.docs.append(dict(doc))


def records(n, start=datetime(2026, 1, 1, tzinfo=timezone.utc)):
    return [{"_id": i, "createdAt": start + timedelta(hours=i), "pad": "x" * 100} for i in range(n)]


# --- the setting -------------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    (None, (5.0, None)), ("", (5.0, None)), ("10%", (10.0, None)), ("0.5%", (0.5, None)),
    ("5GB", (None, 5 * 10**9)), ("500 MB", (None, 500 * 10**6)), ("2gib", (None, 2 * 2**30)),
    ("1048576", (None, 1048576)),
])
def test_the_limit_is_read(raw, expected):
    limit = disk_limit.parse_limit(raw)
    assert (limit.percent, limit.size_bytes) == expected


@pytest.mark.parametrize("raw", ["0", "0%", "-5%", "101%", "0GB", "-1GB", "junk", "5 parsecs", "%", "ten%"])
def test_zero_negative_and_junk_are_refused(raw):
    with pytest.raises(ValueError):
        disk_limit.parse_limit(raw)


def test_a_share_is_of_the_disk_and_a_size_is_a_size():
    assert disk_limit.parse_limit("10%").bytes_for(1000) == 100
    assert disk_limit.parse_limit("10%").bytes_for(None) is None  # the disk is not known: no pruning
    assert disk_limit.parse_limit("5GB").bytes_for(1000) == 5 * 10**9


# --- pruning -----------------------------------------------------------------------------------

def test_the_oldest_go_first_and_the_newest_stay_under_the_limit():
    store = FakeCollection(records(100))
    limit = store.size() // 2
    deleted = disk_limit.prune_collection(store, limit)
    assert deleted > 0 and store.size() <= limit
    remaining = sorted(d["_id"] for d in store.docs)
    assert remaining == list(range(100 - len(remaining), 100))  # a tail of the newest, none missing in it
    assert 99 in remaining


def test_a_store_under_the_limit_loses_nothing():
    store = FakeCollection(records(10))
    assert disk_limit.prune_collection(store, store.size() * 2) == 0 and len(store.docs) == 10


def test_the_newest_record_is_kept_whatever_the_limit():
    store = FakeCollection(records(5))
    disk_limit.prune_collection(store, 1)
    assert [d["_id"] for d in store.docs] == [4]


def test_records_without_createdAt_are_the_oldest():
    old = [{"_id": 1000 + i, "timestamp": "2020-01-01 00:00:00", "pad": "x" * 100} for i in range(5)]
    store = FakeCollection(old + records(5))
    disk_limit.prune_collection(store, store.size() // 2)
    assert all(d["_id"] < 1000 for d in store.docs)


def test_a_write_after_the_limit_is_stored_and_the_store_is_pruned_after_it():
    store = FakeCollection(records(50))
    limit = disk_limit.DiskLimit(size_bytes=store.size() // 2)
    pruner = disk_limit.StorePruner(store, limit, interval=0)
    store.insert_one({"_id": 500, "createdAt": datetime(2027, 1, 1, tzinfo=timezone.utc), "pad": "y" * 100})
    pruner.after_write()
    assert 500 in [d["_id"] for d in store.docs] and store.size() <= limit.size_bytes


def test_pruning_runs_at_most_once_every_interval():
    now = [100.0]
    store = FakeCollection(records(20))
    pruner = disk_limit.StorePruner(store, disk_limit.DiskLimit(size_bytes=10), interval=30, clock=lambda: now[0])
    assert pruner.after_write() > 0
    store.docs = records(20)
    assert pruner.after_write() == 0  # too soon
    now[0] += 31
    assert pruner.after_write() > 0


def test_pruning_never_raises():
    class Broken(FakeCollection):
        def command(self, *args, **kw):
            raise RuntimeError("mongo down")

    assert disk_limit.prune_collection(Broken(records(3)), 1) == 0
    assert "error" in disk_limit.StorePruner(Broken(), disk_limit.DiskLimit(percent=5)).status()


def test_the_status_reports_size_limit_and_share():
    store = FakeCollection(records(10), disk=100_000)
    status = disk_limit.StorePruner(store, disk_limit.parse_limit("10%")).status()
    assert status["limitBytes"] == 10_000 and status["records"] == 10
    assert status["shareUsed"] == round(store.size() / 10_000, 4)


# --- the service's write path ------------------------------------------------------------------

def load_main(monkeypatch, tmp_path, **env):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("invented prompt")
    base = {"PROMPT_FILE": str(prompt), "LLMHUB_MODEL": "m", "LLMHUB_ENDPOINT": "http://127.0.0.1:9/v1",
            "LLMHUB_KEY": "k", "MONGO_URI": "mongodb://127.0.0.1:9/?serverSelectionTimeoutMS=100",
            "MONGO_DB_NAME": "invented", "MONGO_COLLECTION_NAME": "invented", "LOG_FILE": ""}
    for name, value in {**base, **env}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.syspath_prepend(str(APP))
    for name in ("main", "llmhub_inference", "imr_check", "adopt_generation"):
        sys.modules.pop(name, None)
    return importlib.import_module("main")


def test_a_junk_limit_stops_the_start(monkeypatch, tmp_path):
    with pytest.raises(ValueError, match="LOG_DISK_LIMIT"):
        load_main(monkeypatch, tmp_path, LOG_DISK_LIMIT="lots")
    with pytest.raises(ValueError, match="LOG_DISK_LIMIT"):
        load_main(monkeypatch, tmp_path, LOG_DISK_LIMIT="0")
    for name in ("main", "llmhub_inference", "imr_check", "adopt_generation"):
        sys.modules.pop(name, None)


def test_a_write_never_waits_for_a_database_that_is_down(monkeypatch, tmp_path):
    import asyncio

    main = load_main(monkeypatch, tmp_path, LOG_WAIT_SECONDS="0.1")

    def slow_insert(doc):
        time.sleep(1.5)

    monkeypatch.setattr(main.collection, "insert_one", slow_insert)
    async def timed():
        started = time.monotonic()
        await main.record({"status": "success", "inputSentence": "x"}, True)
        return time.monotonic() - started

    assert asyncio.run(timed()) < 0.8  # the answer is not held up for the database's 1.5 s
    for name in ("main", "llmhub_inference", "imr_check", "adopt_generation"):
        sys.modules.pop(name, None)


def test_the_health_report_lists_the_store(monkeypatch, tmp_path):
    main = load_main(monkeypatch, tmp_path)
    monkeypatch.setattr(main.pruner, "status", lambda: {"store": "x", "sizeBytes": 1, "limitBytes": 10})

    async def checks(client):
        return {"status": "ok", "checks": {}}, True

    monkeypatch.setattr(main, "run_health_checks", checks)
    from fastapi.testclient import TestClient

    body = TestClient(main.app).get("/health").json()
    assert body["stores"] == [{"store": "x", "sizeBytes": 1, "limitBytes": 10}]
    for name in ("main", "llmhub_inference", "imr_check", "adopt_generation"):
        sys.modules.pop(name, None)


# --- the debug log -----------------------------------------------------------------------------

def test_the_debug_log_files_stay_within_the_limit_oldest_first(monkeypatch, tmp_path):
    main = load_main(monkeypatch, tmp_path)  # imports llmhub_inference with the log off
    llmhub = sys.modules["llmhub_inference"]
    files = []
    for n in range(5):
        path = tmp_path / f"log.{n}"
        path.write_bytes(b"x" * 100)
        os.utime(path, (1000 + n, 1000 + n))
        files.append(path)
    llmhub.log_retention(250)(files)
    assert [p.exists() for p in files] == [False, False, False, True, True]
    llmhub.log_retention(1)(files[3:])
    assert files[4].exists() and not files[3].exists()  # the newest file is always kept
    for name in ("main", "llmhub_inference", "imr_check", "adopt_generation"):
        sys.modules.pop(name, None)


def test_the_log_rotates_daily_and_by_size(monkeypatch, tmp_path):
    main = load_main(monkeypatch, tmp_path)
    llmhub = sys.modules["llmhub_inference"]
    import io

    class Message(str):
        def __new__(cls, text, day):
            obj = str.__new__(cls, text)
            obj.record = {"time": datetime(2026, 1, day)}
            return obj

    rotate = llmhub.log_rotation(100)
    file = io.StringIO()
    assert rotate(Message("a" * 10, 1), file) is False
    file.write("a" * 10)
    assert rotate(Message("a" * 10, 1), file) is False
    assert rotate(Message("a" * 10, 2), file) is True      # a new day
    file.write("a" * 90)
    assert rotate(Message("a" * 10, 2), file) is True      # the file would pass its share
    for name in ("main", "llmhub_inference", "imr_check", "adopt_generation"):
        sys.modules.pop(name, None)


# --- the backfill ----------------------------------------------------------------------------

def test_created_at_is_read_from_the_timestamp_text():
    assert backfill_created_at.created_at_of("2026-08-11 10:00:00+0200") == datetime(2026, 8, 11, 8, tzinfo=timezone.utc)
    assert backfill_created_at.created_at_of("2026-08-11 10:00:00") == datetime(2026, 8, 11, 10, tzinfo=timezone.utc)
    assert backfill_created_at.created_at_of("yesterday") is None and backfill_created_at.created_at_of(None) is None


def test_the_backfill_fills_only_records_without_created_at_and_counts_first():
    class Collection:
        def __init__(self, docs):
            self.docs = docs

        def find(self, query, projection=None):
            return [d for d in self.docs if "createdAt" not in d]

        def update_one(self, flt, update):
            next(d for d in self.docs if d["_id"] == flt["_id"]).update(update["$set"])

    keep = datetime(2026, 9, 1, tzinfo=timezone.utc)
    docs = [{"_id": 1, "timestamp": "2026-08-11 10:00:00+0000"}, {"_id": 2, "timestamp": "??"},
            {"_id": 3, "createdAt": keep, "timestamp": "2020-01-01 00:00:00"}]
    collection = Collection(docs)
    dry = backfill_created_at.backfill(collection)
    assert dry["withoutCreatedAt"] == 2 and dry["unreadable"] == 1 and "createdAt" not in docs[0]
    done = backfill_created_at.backfill(collection, apply=True)
    assert docs[0]["createdAt"] == datetime(2026, 8, 11, 10, tzinfo=timezone.utc)
    assert "createdAt" not in docs[1] and docs[2]["createdAt"] == keep and done["filled"] == 1


# --- a real MongoDB (the stack's), when NLP_TEST_MONGO is set -----------------------------------

MONGO = os.getenv("NLP_TEST_MONGO")


@pytest.mark.skipif(not MONGO, reason="NLP_TEST_MONGO is not set (the stack's MongoDB)")
def test_on_a_real_mongo_the_oldest_go_first(monkeypatch, tmp_path):
    from pymongo import MongoClient

    client = MongoClient(MONGO, serverSelectionTimeoutMS=3000)
    db = client["lodestar_test_23"]
    client.drop_database("lodestar_test_23")
    try:
        collection = db["records"]
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        collection.insert_many([{"n": i, "createdAt": start + timedelta(minutes=i), "pad": "x" * 500}
                                for i in range(400)])
        collection.insert_many([{"n": -1 - i, "timestamp": "2020-01-01 00:00:00", "pad": "x" * 500} for i in range(20)])
        size = db.command("collStats", "records")["size"]
        deleted = disk_limit.prune_collection(collection, size // 2)
        after = db.command("collStats", "records")
        assert deleted > 0 and after["size"] <= size // 2
        assert collection.count_documents({"n": {"$lt": 0}}) == 0       # the records without createdAt went first
        newest = collection.find_one(sort=[("createdAt", -1)])
        assert newest["n"] == 399                                          # the newest stays
        oldest_kept = collection.find_one({"createdAt": {"$exists": True}}, sort=[("createdAt", 1)])
        assert collection.count_documents({"n": {"$gte": oldest_kept["n"]}}) == after["count"]  # no gap
        # a write while pruning
        collection.insert_one({"n": 1000, "createdAt": start + timedelta(days=1)})
        assert collection.count_documents({"n": 1000}) == 1

        # the backfill on the real collection
        collection.insert_one({"n": 2000, "timestamp": "2026-08-11 10:00:00+0200"})
        result = backfill_created_at.backfill(collection, apply=True)
        assert result["filled"] == 1
        assert collection.find_one({"n": 2000})["createdAt"] == datetime(2026, 8, 11, 8, 0)
        for name in ("main", "llmhub_inference", "imr_check", "adopt_generation"):
            sys.modules.pop(name, None)
    finally:
        client.drop_database("lodestar_test_23")


def test_a_store_that_does_not_answer_holds_up_health_only_briefly(monkeypatch, tmp_path):
    main = load_main(monkeypatch, tmp_path)
    monkeypatch.setattr(main.health_checks, "TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr(main.pruner, "status", lambda: time.sleep(1.5) or {"store": "x"})

    async def checks(client):
        return {"status": "ok", "checks": {}}, True

    monkeypatch.setattr(main, "run_health_checks", checks)
    from fastapi.testclient import TestClient

    body = TestClient(main.app).get("/health").json()
    # the answer does not wait for it (the test client itself waits for the thread when it closes its loop)
    assert body["stores"][0]["error"] == "the store's size did not come in time"
    assert main.client.options.server_selection_timeout == 5.0   # not the driver's 30 s
    for name in ("main", "llmhub_inference", "imr_check", "adopt_generation"):
        sys.modules.pop(name, None)


def test_two_prunes_never_run_at_once():
    import threading

    store = FakeCollection(records(20))
    pruner = disk_limit.StorePruner(store, disk_limit.DiskLimit(size_bytes=10), interval=0)
    inside, release = threading.Event(), threading.Event()
    real = disk_limit.prune_collection

    def slow(*args, **kwargs):
        inside.set()
        release.wait(5)
        return real(*args, **kwargs)

    disk_limit.prune_collection = slow
    try:
        first = threading.Thread(target=pruner.after_write)
        first.start()
        assert inside.wait(5)
        assert pruner.after_write() == 0          # the second write does not start its own prune
        release.set()
        first.join(5)
    finally:
        disk_limit.prune_collection = real
    assert len(store.docs) >= 1
