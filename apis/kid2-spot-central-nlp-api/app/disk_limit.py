"""A disk limit for every store that keeps records (decided on 27 Nov 2026).

Records are kept with no expiry until the store reaches its limit; then the oldest are deleted
first (by `createdAt`, in batches) and the newest are kept, so a new record is always stored. The
limit is one setting across the services, `LOG_DISK_LIMIT`: a share of the disk ("5%") or a size
("5GB", "500MB"). Unset means the default (5%); zero, negative or junk is refused at start.

How it is measured: the store's data size (MongoDB's `collStats.size`, the uncompressed BSON
bytes, which falls when documents are deleted; the allocated file size does not) against the
limit. A share is a share of the disk the database runs on (`dbStats.fsTotalSize`). The size is
checked after writes, at most once every `LOG_PRUNE_INTERVAL_SECONDS` (default 30), in a
background task: a write never waits for the cap and never fails because of it. Why a pruning
step and not a capped collection: `convertToCapped` needs a new collection for the existing
data, blocks writes while it copies, forbids deleting or growing a document, and a share of the
disk cannot be expressed in it.
"""

import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from loguru import logger

DEFAULT_LIMIT = "5%"
_SIZE = re.compile(r"^(\d+(?:\.\d+)?)\s*(B|KB|MB|GB|TB|KIB|MIB|GIB|TIB)?$", re.IGNORECASE)
# KB, MB, GB and TB are powers of 1000; KiB, MiB, GiB and TiB are powers of 1024.
_UNITS = {"B": 1, "KB": 10**3, "MB": 10**6, "GB": 10**9, "TB": 10**12,
          "KIB": 2**10, "MIB": 2**20, "GIB": 2**30, "TIB": 2**40}


@dataclass(frozen=True)
class DiskLimit:
    percent: Optional[float] = None
    size_bytes: Optional[int] = None

    def bytes_for(self, disk_total: Optional[int]) -> Optional[int]:
        """The limit in bytes; a share needs the disk's size (None when it is not known)."""
        if self.size_bytes is not None:
            return self.size_bytes
        if disk_total:
            return max(1, int(disk_total * self.percent / 100))
        return None

    def __str__(self) -> str:
        return f"{self.percent:g}%" if self.percent is not None else f"{self.size_bytes} bytes"


def parse_limit(raw: Optional[str]) -> DiskLimit:
    """LOG_DISK_LIMIT as a limit: unset or empty is the default; zero, negative or junk raises."""
    text = (raw or "").strip() or DEFAULT_LIMIT
    if text.endswith("%"):
        try:
            percent = float(text[:-1])
        except ValueError:
            raise ValueError(f"LOG_DISK_LIMIT={text!r} is not a share like 10% or a size like 5GB") from None
        if not 0 < percent <= 100:
            raise ValueError(f"LOG_DISK_LIMIT={text!r}: a share must be above 0% and at most 100%")
        return DiskLimit(percent=percent)
    match = _SIZE.match(text)
    if not match:
        raise ValueError(f"LOG_DISK_LIMIT={text!r} is not a share like 10% or a size like 5GB")
    size = int(float(match.group(1)) * _UNITS[(match.group(2) or "B").upper()])
    if size <= 0:
        raise ValueError(f"LOG_DISK_LIMIT={text!r} must be more than 0")
    return DiskLimit(size_bytes=size)


def limit_from_env(env=os.environ) -> DiskLimit:
    return parse_limit(env.get("LOG_DISK_LIMIT"))


def prune_collection(collection, limit_bytes: int, field: str = "createdAt", batch: int = 500,
                     max_batches: int = 200) -> int:
    """Delete the oldest records until the collection's data size is within the limit; returns how
    many were deleted. Records without `field` count as the oldest. The newest record is never
    deleted. Never raises: a failed pruning is logged and the next write tries again."""
    deleted = 0
    try:
        for _ in range(max_batches):
            stats = collection.database.command("collStats", collection.name)
            size, count = int(stats.get("size", 0)), int(stats.get("count", 0))
            if size <= limit_bytes or count <= 1:
                break
            average = max(1, size // max(count, 1))
            # enough records to get under the limit, at least one, and the newest always stays
            want = min(batch, max(1, -(-(size - limit_bytes) // average)), count - 1)
            ids = [d["_id"] for d in collection.find({}, {"_id": 1}).sort(field, 1).limit(want)]
            if not ids:
                break
            deleted += collection.delete_many({"_id": {"$in": ids}}).deleted_count
    except Exception as exc:  # noqa: BLE001 - pruning must never break a write
        logger.error(f"Pruning {getattr(collection, 'name', '?')} failed: {exc}")
    if deleted:
        logger.warning(f"{collection.name}: reached the disk limit of {limit_bytes} bytes, deleted the "
                       f"{deleted} oldest records")
    return deleted


def disk_total_of(collection) -> Optional[int]:
    """The size of the disk the database runs on (dbStats.fsTotalSize), or None."""
    try:
        return int(collection.database.command("dbStats").get("fsTotalSize") or 0) or None
    except Exception:  # noqa: BLE001
        return None


class StorePruner:
    """Prunes one collection after writes, at most once every `interval` seconds."""

    def __init__(self, collection, limit: DiskLimit, field: str = "createdAt",
                 interval: Optional[float] = None, clock: Callable[[], float] = time.monotonic):
        self.collection, self.limit, self.field, self.clock = collection, limit, field, clock
        self.interval = float(os.getenv("LOG_PRUNE_INTERVAL_SECONDS", "30")) if interval is None else interval
        self.last = None
        self._lock = threading.Lock()   # one prune at a time: a second one on stale counts could take the newest

    def due(self) -> bool:
        return self.last is None or self.clock() - self.last >= self.interval

    def after_write(self) -> int:
        """Called in a thread after an insert."""
        if not self._lock.acquire(blocking=False):
            return 0
        try:
            if not self.due():
                return 0
            # Set before pruning, so a slow or failed prune is not retried within the interval.
            self.last = self.clock()
            limit_bytes = self.limit.bytes_for(disk_total_of(self.collection))
            if not limit_bytes:
                return 0
            return prune_collection(self.collection, limit_bytes, self.field)
        finally:
            self._lock.release()

    def status(self) -> dict:
        """Size, limit and share used (read only), for a health or status page."""
        try:
            stats = self.collection.database.command("collStats", self.collection.name)
            size = int(stats.get("size", 0))
            disk_total = disk_total_of(self.collection)
            limit_bytes = self.limit.bytes_for(disk_total)
            return {"store": self.collection.name, "sizeBytes": size, "limitBytes": limit_bytes,
                    "limit": str(self.limit), "shareUsed": round(size / limit_bytes, 4) if limit_bytes else None,
                    "records": int(stats.get("count", 0)), "diskTotalBytes": disk_total}
        except Exception as exc:  # noqa: BLE001
            return {"store": getattr(self.collection, "name", "?"), "error": f"{type(exc).__name__}: {exc}"}

