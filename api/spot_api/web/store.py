"""The website's MongoDB stores: the client, the indexes with their expiry (TTL), and the disk limit.

Ported from the website's `lib/mongoClient.ts`, `lib/db.ts` and `lib/diskLimit.ts`, with the same settings, read when
the API starts:

- `MONGODB_URI`, `MONGODB_DBNAME`, `MONGODB_MAX_POOL_SIZE` (10) and `MONGODB_SERVER_SELECTION_TIMEOUT_MS` (5 s): the
  website's own database (the NLP's `MONGO_*` settings are another one).
- `SESSION_TTL_DAYS` (30; `keep`, `never` or `off` keeps them), `ERROR_RECORD_TTL_DAYS` and `REQUEST_LOG_TTL_DAYS`
  (unset keeps them): a TTL index on the store's `date`, made once per process (a changed number of days is applied
  with `collMod`; an unset setting drops an expiry index an earlier start made). The website does the same for the
  stores it still writes; both read the same settings, so they must be given the same values.
- `LOG_DISK_LIMIT` (`5%` of the disk, or a size like `1GB`) and `LOG_PRUNE_INTERVAL_SECONDS` (30): after a write the
  store is checked, at most once per interval and in the background (a write never waits for it), and its oldest
  records are deleted until its data size is under the limit; the newest record always stays.

A junk value of any of these stops the start with its name, as it stopped the website's.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping

log = logging.getLogger("spot.api.web")

DEFAULT_SESSION_TTL_DAYS = 30
DEFAULT_LIMIT = "5%"

# What each collection's retention setting deletes by (lib/db.ts RETENTION).
RETENTION = (
    ("ERROR_RECORD_TTL_DAYS", "errors", "date"),
    ("SESSION_TTL_DAYS", "sessions", "date"),
    ("REQUEST_LOG_TTL_DAYS", "requests", "date"),
)

# Every store that keeps records, and the date its oldest are found by (lib/diskLimit.ts STORES).
STORES = {
    "requests": "date",
    "errors": "date",
    "sessions": "date",
    "feedback": "date",
    "flag_reports": "date",
    "signals": "date",
    "consents": "date",
    "signin_attempts": "resetAt",
}

_DECIMAL = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")


def js_number(raw: str) -> float:
    """JavaScript's `Number(text)` for a setting (trimmed by the caller): NaN for what it does not read."""
    text = raw.strip()
    if text == "":
        return 0.0
    if text in ("Infinity", "+Infinity"):
        return math.inf
    if text == "-Infinity":
        return -math.inf
    for prefix, base in (("0x", 16), ("0o", 8), ("0b", 2)):
        if text[:2].lower() == prefix:
            try:
                return float(int(text[2:], base)) if text[2:] and "_" not in text else math.nan
            except ValueError:
                return math.nan
    return float(text) if _DECIMAL.match(text) else math.nan


def ttl_days(name: str, env: Mapping[str, str]) -> float | None:
    """lib/db.ts ttlDays: a positive number of days, None when unset; ValueError (the start stops) otherwise."""
    raw = (env.get(name) or "").strip()
    if not raw:
        return None
    days = js_number(raw)
    if not math.isfinite(days) or days <= 0:
        raise ValueError("%s=%s is not a number of days above 0; unset it to keep records" % (name, raw))
    return days


def session_ttl_days(env: Mapping[str, str]) -> float | None:
    raw = (env.get("SESSION_TTL_DAYS") or "").strip().lower()
    if not raw:
        return DEFAULT_SESSION_TTL_DAYS
    if raw in ("keep", "never", "off"):
        return None
    days = ttl_days("SESSION_TTL_DAYS", env)
    return DEFAULT_SESSION_TTL_DAYS if days is None else days


_UNITS = {"B": 1, "KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12, "KIB": 2 ** 10, "MIB": 2 ** 20, "GIB": 2 ** 30,
          "TIB": 2 ** 40}
_SIZE = re.compile(r"^(\d+(?:\.\d+)?)\s*(B|KB|MB|GB|TB|KIB|MIB|GIB|TIB)?$", re.I)


@dataclass(frozen=True)
class DiskLimit:
    percent: float | None = None
    bytes: int | None = None

    def text(self) -> str:
        return "%s%%" % _num(self.percent) if self.percent is not None else "%d bytes" % self.bytes


def _num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(value)


def parse_disk_limit(raw: str | None) -> DiskLimit:
    """LOG_DISK_LIMIT: unset or empty is 5 %; zero, negative or junk is a ValueError."""
    text = (raw or "").strip() or DEFAULT_LIMIT
    bad = ValueError('LOG_DISK_LIMIT="%s" is not a share like 10%% or a size like 5GB (above 0)' % text)
    if text.endswith("%"):
        percent = js_number(text[:-1])  # Number(): white space around it is allowed
        if not math.isfinite(percent) or percent <= 0 or percent > 100:
            raise bad
        return DiskLimit(percent=percent)
    match = _SIZE.match(text)
    if not match:
        raise bad
    size = math.floor(float(match.group(1)) * _UNITS[(match.group(2) or "B").upper()])
    if size <= 0:
        raise bad
    return DiskLimit(bytes=size)


def limit_bytes(limit: DiskLimit, disk_total: float | None) -> int | None:
    if limit.bytes is not None:
        return limit.bytes
    return max(1, math.floor(disk_total * limit.percent / 100)) if disk_total else None


def prune_interval_seconds(env: Mapping[str, str]) -> float:
    raw = env.get("LOG_PRUNE_INTERVAL_SECONDS")
    seconds = js_number(raw) if raw is not None else math.nan
    return seconds if (raw or "").strip() and math.isfinite(seconds) and seconds >= 0 else 30.0


def positive_int(raw: str | None, fallback: int) -> int:
    value = js_number(raw) if raw is not None else math.nan
    return int(value) if math.isfinite(value) and value.is_integer() and value > 0 else fallback


def start_problems(env: Mapping[str, str]) -> list[str]:
    """What stopped the website's start (instrumentation.ts): the disk limit, the retention settings, the Mongo
    numbers."""
    problems = []
    try:
        parse_disk_limit(env.get("LOG_DISK_LIMIT"))
    except ValueError as exc:
        problems.append(str(exc))
    for setting, _, _ in RETENTION:
        try:
            session_ttl_days(env) if setting == "SESSION_TTL_DAYS" else ttl_days(setting, env)
        except ValueError as exc:
            problems.append(str(exc))
    for name in ("UPSTREAM_TIMEOUT_MS", "TAG_SEARCH_TIMEOUT_MS", "MONGODB_SERVER_SELECTION_TIMEOUT_MS", "MONGODB_MAX_POOL_SIZE"):
        raw = (env.get(name) or "").strip()
        if raw:
            value = js_number(raw)
            if not (math.isfinite(value) and value.is_integer() and value > 0):
                problems.append("%s=%s is not a whole number above 0 (unset it for the default)" % (name, raw))
    return problems


class WebStore:
    """The website's database for the routes: the client on first use, the indexes once, the disk limit after a
    write. `client_factory` is for tests (a fake client)."""

    def __init__(self, env: Mapping[str, str], client_factory: Callable[..., Any] | None = None):
        self.env = dict(env)
        self.uri = env.get("MONGODB_URI") or ""
        self.db_name = env.get("MONGODB_DBNAME") or None
        self.pool = positive_int(env.get("MONGODB_MAX_POOL_SIZE"), 10)
        self.timeout_ms = positive_int(env.get("MONGODB_SERVER_SELECTION_TIMEOUT_MS"), 5000)
        self.disk_limit_raw = env.get("LOG_DISK_LIMIT")
        self.prune_interval = prune_interval_seconds(env)
        self._factory = client_factory
        self._client = None
        self._lock = threading.Lock()
        self._indexes_done = False
        self._indexes_lock = threading.Lock()
        self._last_prune: dict[str, float] = {}
        self._pruning: set[str] = set()
        self._prune_lock = threading.Lock()

    # --- the client ---
    def database(self):
        with self._lock:
            if self._client is None:
                factory = self._factory
                if factory is None:
                    from pymongo import MongoClient
                    factory = MongoClient
                if not self.uri and self._factory is None:
                    raise RuntimeError("MONGODB_URI is not set")
                self._client = factory(self.uri, maxPoolSize=self.pool, serverSelectionTimeoutMS=self.timeout_ms,
                                       tz_aware=True)
            client = self._client
        # client.db(MONGODB_DBNAME): the URI's database when the setting is not there, as the Node driver
        return client[self.db_name] if self.db_name else client.get_default_database(default="test")

    def close(self) -> None:
        with self._lock:
            client, self._client = self._client, None
        if client is not None:
            client.close()

    # --- indexes (lib/db.ts ensureIndexes) ---
    def ensure_indexes(self, db) -> None:
        with self._indexes_lock:
            if self._indexes_done:
                return
            self._indexes_done = True
        from pymongo import ASCENDING, DESCENDING, IndexModel

        for name, keys in (
            ("errors", [[("date", DESCENDING)], [("errorType", ASCENDING), ("date", DESCENDING)],
                        [("severity", ASCENDING), ("date", DESCENDING)], [("userId", ASCENDING), ("date", DESCENDING)]]),
            ("requests", [[("date", DESCENDING)], [("path", ASCENDING), ("date", DESCENDING)]]),
        ):
            try:
                db[name].create_indexes([IndexModel(k) for k in keys])
            except Exception as exc:  # noqa: BLE001 - logged, as the website logged it
                log.error("ensureIndexes failed: %s", exc)
        for setting, collection, field in RETENTION:
            days = session_ttl_days(self.env) if setting == "SESSION_TTL_DAYS" else ttl_days(setting, self.env)
            if days is None:
                self.drop_ttl_index(db, collection, field)
                continue
            try:
                self.ensure_ttl_index(db, collection, field, days)
            except Exception as exc:  # noqa: BLE001
                log.error("%s: the TTL index on %s.%s failed: %s", setting, collection, field, exc)

    @staticmethod
    def ensure_ttl_index(db, collection: str, field: str, days: float) -> None:
        name = "%s_ttl" % field
        seconds = max(1, round_half_up(days * 86_400))
        try:
            db[collection].create_index([(field, 1)], name=name, expireAfterSeconds=seconds)
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "code", None)
            if code not in (85, 86):  # IndexOptionsConflict, IndexKeySpecsConflict: another expiry
                raise
            db.command({"collMod": collection, "index": {"name": name, "expireAfterSeconds": seconds}})

    @staticmethod
    def drop_ttl_index(db, collection: str, field: str) -> bool:
        name = "%s_ttl" % field
        try:
            found = next((ix for ix in db[collection].list_indexes()
                          if ix.get("name") == name and isinstance(ix.get("expireAfterSeconds"), (int, float))), None)
            if not found:
                return False
            db[collection].drop_index(name)
            log.warning("%s: the retention setting is unset, dropped the expiry index %s (%s s); records are no longer "
                        "deleted by age", collection, name, found.get("expireAfterSeconds"))
            return True
        except Exception as exc:  # noqa: BLE001
            if getattr(exc, "code", None) not in (26, 27):  # NamespaceNotFound, IndexNotFound: nothing to drop
                log.error("%s: dropping the expiry index %s failed: %s", collection, name, exc)
            return False

    def session_expired(self, saved_at: Any, now: float | None = None) -> bool:
        """lib/db.ts sessionExpired: a share link stops working SESSION_TTL_DAYS after it was saved."""
        import datetime as dt

        days = session_ttl_days(self.env)
        if days is None or not saved_at:
            return False
        if isinstance(saved_at, dt.datetime):
            saved = saved_at if saved_at.tzinfo else saved_at.replace(tzinfo=dt.timezone.utc)
            saved_ms = saved.timestamp() * 1000
        elif isinstance(saved_at, str):
            try:
                saved_ms = dt.datetime.fromisoformat(saved_at.replace("Z", "+00:00")).timestamp() * 1000
            except ValueError:
                return False
        else:
            return False
        now_ms = (time.time() if now is None else now) * 1000
        return now_ms - saved_ms > days * 86_400_000

    # --- the disk limit (lib/diskLimit.ts) ---
    def prune_after_write(self, db, collection: str) -> None:
        """Starts the check of one store and returns at once (a write never waits for it)."""
        field = STORES.get(collection)
        if field is None:
            return
        with self._prune_lock:  # not due: no thread at all (the check itself is repeated inside)
            last = self._last_prune.get(collection)
            if (last is not None and time.time() - last < self.prune_interval) or collection in self._pruning:
                return
        threading.Thread(target=self.enforce_disk_limit, args=(db, collection, field), daemon=True,
                         name="disk-limit-%s" % collection).start()

    def store_statuses(self, db) -> list[dict]:
        """Size, limit and share used of every store, read only (`storeStatuses`: the health report, for the monitor)."""
        try:
            limit = parse_disk_limit(self.disk_limit_raw)
        except ValueError as exc:
            return [{"store": "*", "error": str(exc)}]
        try:
            disk_total = _number(db.command({"dbStats": 1}).get("fsTotalSize")) or None
        except Exception:  # noqa: BLE001
            disk_total = None
        top = limit_bytes(limit, disk_total)
        out: list[dict] = []
        for collection in STORES:
            try:
                stats = db.command({"collStats": collection})
                size, count = _number(stats.get("size")), _number(stats.get("count"))
                entry: dict = {"store": collection, "sizeBytes": _int_if_whole(size), "records": _int_if_whole(count),
                               "limitBytes": top, "limit": limit.text()}
                if top:
                    entry["shareUsed"] = math.floor(size / top * 10_000 + 0.5) / 10_000
                if disk_total:
                    entry["diskTotalBytes"] = _int_if_whole(disk_total)
                out.append(entry)
            except Exception as exc:  # noqa: BLE001
                message = str(exc)
                if re.search("ns not found|not found", message, re.I):  # nothing stored yet
                    out.append({"store": collection, "sizeBytes": 0, "records": 0, "limitBytes": top,
                                "limit": limit.text(), "shareUsed": 0})
                else:
                    out.append({"store": collection, "error": message})
        return out

    def enforce_disk_limit(self, db, collection: str, field: str, now: float | None = None) -> int:
        """Checks one store and prunes it when it is over the limit; at most once per interval, one at a time,
        never raises. Returns the number deleted."""
        now = time.time() if now is None else now
        with self._prune_lock:
            last = self._last_prune.get(collection)
            if last is not None and now - last < self.prune_interval:
                return 0
            if collection in self._pruning:
                return 0
            self._last_prune[collection] = now
            self._pruning.add(collection)
        try:
            limit = parse_disk_limit(self.disk_limit_raw)
            stats = db.command({"dbStats": 1})
            disk_total = _number(stats.get("fsTotalSize")) or None
            max_bytes = limit_bytes(limit, disk_total)
            if not max_bytes:
                return 0
            return prune_collection(db, collection, field, max_bytes)
        except Exception as exc:  # noqa: BLE001
            log.error("disk limit of %s failed: %s", collection, exc)
            return 0
        finally:
            with self._prune_lock:
                self._pruning.discard(collection)


def _int_if_whole(value: float):
    return int(value) if float(value).is_integer() else value


def round_half_up(value: float) -> int:
    """Math.round."""
    return math.floor(value + 0.5)


def _number(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


MAX_BATCHES = 200
BATCH = 500


def prune_collection(db, collection: str, field: str, max_bytes: int) -> int:
    """Deletes the oldest records until the store's data size is within the limit; the newest record never goes.
    Records without the date count as the oldest."""
    deleted = 0
    for _ in range(MAX_BATCHES):
        stats = db.command({"collStats": collection})
        size = _number(stats.get("size"))
        count = int(_number(stats.get("count")))
        if size <= max_bytes or count <= 1:
            break
        average = max(1, math.floor(size / max(count, 1)))
        want = min(BATCH, max(1, math.ceil((size - max_bytes) / average)), count - 1)
        ids = [d["_id"] for d in db[collection].find({}, {"_id": 1}).sort(field, 1).limit(want)]
        newest = [d["_id"] for d in db[collection].find({}, {"_id": 1}).sort(field, -1).limit(1)]
        batch = [i for i in ids if not newest or i != newest[0]]
        if not batch:
            break
        result = db[collection].delete_many({"_id": {"$in": batch}})
        deleted += result.deleted_count
        if not result.deleted_count:
            break
    if deleted > 0:
        log.warning("%s: reached the disk limit of %d bytes, deleted the %d oldest records", collection, max_bytes,
                    deleted)
    return deleted
