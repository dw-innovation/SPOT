"""Fill in `createdAt` on request records written before it existed (NLP24, session 23).

Records of the first versions carry only `timestamp`, a local-time text ("2026-08-11 10:00:00+0200").
Without `createdAt` the disk limit (LOG_DISK_LIMIT, disk_limit.py) has no order for them (it treats them as the oldest, which is right,
but a real date makes the order exact).

    python scripts/backfill_created_at.py [--apply] [--collection nlpRequests]

Without `--apply` it only counts (a dry run). Reads MONGO_URI, MONGO_DB_NAME and
MONGO_COLLECTION_NAME as the service does. A record whose `timestamp` cannot be read is left alone
and counted. Safe to run again: it touches only records without `createdAt`. Prints one JSON object.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from typing import Optional

FORMATS = ("%Y-%m-%d %H:%M:%S%z", "%Y-%m-%d %H:%M:%S")


def created_at_of(timestamp) -> Optional[datetime]:
    """The record's time as a UTC datetime, or None when the text cannot be read. A text without a
    zone is read as UTC (the services run in UTC in the container)."""
    if not isinstance(timestamp, str):
        return None
    for form in FORMATS:
        try:
            value = datetime.strptime(timestamp.strip(), form)
        except ValueError:
            continue
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


def backfill(collection, apply: bool = False, batch: int = 1000) -> dict:
    """Set `createdAt` from `timestamp` on every record without it; returns the counts."""
    counts = {"withoutCreatedAt": 0, "filled": 0, "unreadable": 0}
    for record in collection.find({"createdAt": {"$exists": False}}, {"timestamp": 1}):
        counts["withoutCreatedAt"] += 1
        created = created_at_of(record.get("timestamp"))
        if created is None:
            counts["unreadable"] += 1
        elif apply:
            collection.update_one({"_id": record["_id"], "createdAt": {"$exists": False}},
                                  {"$set": {"createdAt": created}})
            counts["filled"] += 1
        else:
            counts["filled"] += 1  # would be filled
    counts["applied"] = apply
    return counts


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--apply", action="store_true", help="write createdAt (default: only count)")
    parser.add_argument("--collection", default=os.getenv("MONGO_COLLECTION_NAME"))
    args = parser.parse_args(argv)
    if not args.collection:
        parser.error("a collection is needed (--collection or MONGO_COLLECTION_NAME)")

    from pymongo import MongoClient

    client = MongoClient(os.getenv("MONGO_URI"), serverSelectionTimeoutMS=10_000)
    collection = client[os.getenv("MONGO_DB_NAME")][args.collection]
    print(json.dumps({"collection": args.collection, **backfill(collection, args.apply)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
