"""Days without request records (INF25).

From 1 June to 11 August 2026 the NLP API logged no prompt at all, and nobody noticed for ten
weeks. This check counts the records per UTC day over the last days and exits with 1 when a
full day has fewer than `--min` records, so a monitor or a cron job can raise an alert.

    python scripts/log_check.py [--days 7] [--min 1] [--collection nlpRequests]

Reads MONGO_URI, MONGO_DB_NAME and MONGO_COLLECTION_NAME as the service does (`--collection`
overrides the last; the frontend's request log is the collection `requests`, with `date`).
Records written before the Lodestar branch have no `createdAt`: their `timestamp` text
("2026-08-11 10:00:00") is read instead. Prints one JSON object; reads only.
"""

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, Optional


def record_day(record: dict) -> Optional[date]:
    """The UTC day of a record: `createdAt` or `date` (a datetime), else the `timestamp` text."""
    for field in ("createdAt", "date"):
        value = record.get(field)
        if isinstance(value, datetime):
            if value.tzinfo is not None:
                value = value.astimezone(timezone.utc)
            return value.date()
    text = record.get("timestamp")
    if isinstance(text, str) and len(text) >= 10:
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None
    return None


def count_per_day(records: Iterable[dict], first: date, last: date) -> dict:
    """Records per day from `first` to `last` (both included), days without any as 0."""
    counts = {first + timedelta(days=n): 0 for n in range((last - first).days + 1)}
    for record in records:
        day = record_day(record)
        if day in counts:
            counts[day] += 1
    return counts


def days_below(counts: dict, minimum: int) -> list:
    """The days with fewer than `minimum` records, oldest first."""
    return [day for day, count in sorted(counts.items()) if count < minimum]


def check(records: Iterable[dict], today: date, days: int, minimum: int) -> dict:
    """The verdict over the `days` full days before `today` (today is not over yet)."""
    first, last = today - timedelta(days=days), today - timedelta(days=1)
    counts = count_per_day(records, first, last)
    low = days_below(counts, minimum)
    return {
        "ok": not low,
        "minimum": minimum,
        "days": {day.isoformat(): count for day, count in sorted(counts.items())},
        "daysBelowMinimum": [day.isoformat() for day in low],
    }


def fetch(collection, since: datetime) -> list:
    """The records since `since`, only the fields that date them."""
    query = {"$or": [
        {"createdAt": {"$gte": since}},
        {"date": {"$gte": since}},
        {"createdAt": {"$exists": False}, "date": {"$exists": False},
         "timestamp": {"$gte": f"{since:%Y-%m-%d}"}},
    ]}
    return list(collection.find(query, {"_id": 0, "createdAt": 1, "date": 1, "timestamp": 1}))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--days", type=int, default=7, help="full days to check (default 7)")
    parser.add_argument("--min", type=int, default=1, help="records a day needs (default 1)")
    parser.add_argument("--collection", default=os.getenv("MONGO_COLLECTION_NAME"))
    args = parser.parse_args(argv)
    if args.days < 1 or args.min < 0 or not args.collection:
        parser.error("--days must be 1 or more, --min 0 or more, and a collection is needed")

    from pymongo import MongoClient

    client = MongoClient(os.getenv("MONGO_URI"), serverSelectionTimeoutMS=10_000)
    collection = client[os.getenv("MONGO_DB_NAME")][args.collection]
    today = datetime.now(timezone.utc).date()
    since = datetime.combine(today - timedelta(days=args.days), datetime.min.time(), timezone.utc)
    result = check(fetch(collection, since), today, args.days, args.min)
    print(json.dumps({"collection": args.collection, **result}))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
