"""The monitor's store: one SQLite file in the results folder (git-ignored, no expiry by default). Like
the services' stores (the user's decision I) it has a disk limit and the oldest results go first."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
create table if not exists checks (ts real, service text, ok integer, status integer, ms real, detail text);
create index if not exists checks_service_ts on checks (service, ts);
create table if not exists stores (ts real, source text, store text, size integer, lim integer, share real, records integer);
create index if not exists stores_key_ts on stores (source, store, ts);
create table if not exists canary_runs (run_id text primary key, ts real, passed integer, total integer, f1 real,
                                        seconds real, ok integer, detail text);
create table if not exists canary_cases (run_id text, ts real, case_id text, path text, ok integer, status text,
                                         f1 real, precision real, recall real, returned integer, seconds real,
                                         failed_hop text, error text);
create index if not exists canary_cases_ts on canary_cases (ts);
create table if not exists bench_runs (ts real, kind text, name text, ok integer, detail text, summary text);
create table if not exists events (ts real, key text, state text, text text, delivered text);
create table if not exists state (key text primary key, state text, since real, fails integer, detail text);
"""

# the tables pruned oldest first, with their time column
PRUNED = ("checks", "stores", "canary_cases", "canary_runs", "bench_runs", "events")


class Store:
    def __init__(self, path: Path, limit_bytes: int | None = None):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.limit_bytes = limit_bytes
        self._lock = threading.RLock()
        fresh = not path.exists()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        if fresh:
            self.db.execute("pragma auto_vacuum = incremental")
        self.db.executescript(SCHEMA)
        self.db.commit()

    # -- writes -----------------------------------------------------------------------------
    def _run(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cursor = self.db.execute(sql, args)
            self.db.commit()
            return cursor

    def add_check(self, ts: float, service: str, ok: bool, status: int, ms: float, detail: str = "") -> None:
        self._run("insert into checks values (?,?,?,?,?,?)", (ts, service, int(ok), status, ms, detail[:500]))

    def add_stores(self, ts: float, source: str, stores: list[dict]) -> None:
        with self._lock:
            for s in stores:
                self.db.execute("insert into stores values (?,?,?,?,?,?,?)", (
                    ts, source, str(s.get("store")), s.get("sizeBytes"), s.get("limitBytes"),
                    s.get("shareUsed"), s.get("records")))
            self.db.commit()

    def add_canary(self, run: dict, cases: list[dict]) -> None:
        with self._lock:
            self.db.execute("insert or replace into canary_runs values (?,?,?,?,?,?,?,?)", (
                run["run_id"], run["ts"], run["passed"], run["total"], run.get("f1"), run.get("seconds"),
                int(run["ok"]), run.get("detail", "")))
            for c in cases:
                self.db.execute("insert into canary_cases values (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    run["run_id"], run["ts"], c["case_id"], c["path"], int(c["ok"]), c["status"], c.get("f1"),
                    c.get("precision"), c.get("recall"), c.get("returned"), c.get("seconds"),
                    c.get("failed_hop"), (c.get("error") or "")[:300]))
            self.db.commit()

    def add_bench(self, ts: float, kind: str, name: str, ok: bool, detail: str, summary: str = "") -> None:
        self._run("insert into bench_runs values (?,?,?,?,?,?)", (ts, kind, name, int(ok), detail[:500], summary))

    def add_event(self, ts: float, key: str, state: str, text: str, delivered: str) -> None:
        self._run("insert into events values (?,?,?,?,?)", (ts, key, state, text, delivered))

    def get_state(self, key: str) -> sqlite3.Row | None:
        with self._lock:
            return self.db.execute("select * from state where key=?", (key,)).fetchone()

    def set_state(self, key: str, state: str, since: float, fails: int, detail: str = "") -> None:
        self._run("insert or replace into state values (?,?,?,?,?)", (key, state, since, fails, detail[:300]))

    # -- reads ------------------------------------------------------------------------------
    def rows(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def services(self) -> list[str]:
        return [r["service"] for r in self.rows("select distinct service from checks order by service")]

    def latest_check(self, service: str) -> dict | None:
        rows = self.rows("select * from checks where service=? order by ts desc limit 1", (service,))
        return rows[0] if rows else None

    def uptime(self, service: str, since: float) -> float | None:
        row = self.rows("select count(*) n, sum(ok) up from checks where service=? and ts>=?", (service, since))[0]
        return None if not row["n"] else row["up"] / row["n"]

    def series(self, service: str, since: float) -> list[dict]:
        return self.rows("select ts, ok, ms from checks where service=? and ts>=? order by ts", (service, since))

    def latest_stores(self) -> list[dict]:
        return self.rows("""select s.* from stores s join (select source, store, max(ts) ts from stores group by source, store) m
                            on s.source=m.source and s.store=m.store and s.ts=m.ts order by s.source, s.store""")

    def store_series(self, source: str, store: str, since: float) -> list[dict]:
        return self.rows("select ts, size from stores where source=? and store=? and ts>=? order by ts", (source, store, since))

    def last_ts(self, table: str, where: str = "1", args: tuple = ()) -> float | None:
        row = self.rows(f"select max(ts) t from {table} where {where}", args)[0]
        return row["t"]

    def canary_runs(self, since: float) -> list[dict]:
        return self.rows("select * from canary_runs where ts>=? order by ts", (since,))

    def latest_canary(self) -> tuple[dict | None, list[dict]]:
        runs = self.rows("select * from canary_runs order by ts desc limit 1")
        if not runs:
            return None, []
        return runs[0], self.rows("select * from canary_cases where run_id=? order by case_id, path", (runs[0]["run_id"],))

    def case_history(self, since: float) -> list[dict]:
        return self.rows("select ts, case_id, path, ok, f1, seconds from canary_cases where ts>=? order by ts", (since,))

    def latest_bench(self, kind: str) -> dict | None:
        rows = self.rows("select * from bench_runs where kind=? order by ts desc limit 1", (kind,))
        return rows[0] if rows else None

    def recent_events(self, n: int = 20) -> list[dict]:
        return self.rows("select * from events order by ts desc limit ?", (n,))

    # -- size and the disk limit -------------------------------------------------------------
    def used_bytes(self) -> int:
        with self._lock:
            pages = self.db.execute("pragma page_count").fetchone()[0]
            free = self.db.execute("pragma freelist_count").fetchone()[0]
            size = self.db.execute("pragma page_size").fetchone()[0]
        return (pages - free) * size

    def record_count(self) -> int:
        return sum(self.rows(f"select count(*) n from {t}")[0]["n"] for t in PRUNED)

    def prune(self, batch_fraction: float = 0.1) -> int:
        """Deletes the oldest results, a tenth of every table at a time, until the store is under its
        limit. Returns the rows deleted. State (the current colour of each check) and the newest row
        of every table are never deleted."""
        if not self.limit_bytes:
            return 0
        deleted = 0
        while self.used_bytes() > self.limit_bytes:
            progress = 0
            for table in PRUNED:
                n = self.rows(f"select count(*) n from {table}")[0]["n"]
                if n <= 1:
                    continue   # the newest row of a table always stays
                cut = min(max(1, int(n * batch_fraction)), n - 1)
                with self._lock:
                    cursor = self.db.execute(
                        f"delete from {table} where rowid in (select rowid from {table} order by ts limit ?)", (cut,))
                    self.db.commit()
                progress += cursor.rowcount
            deleted += progress
            if progress == 0:
                break
            with self._lock:
                self.db.execute("pragma incremental_vacuum")
                self.db.commit()
        return deleted

    def status(self) -> dict:
        """The store's own entry for the disk list, in the services' shape."""
        used = self.used_bytes()
        limit = self.limit_bytes
        return {"store": "results", "sizeBytes": used, "limitBytes": limit, "shareUsed": round(used / limit, 4) if limit else None,
                "records": self.record_count()}

    def close(self) -> None:
        with self._lock:
            self.db.close()


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def now() -> float:
    return time.time()
