"""Weekly counts from the frontend's request records, for the status page (decision P4 and Q3 of the Lodestar plan):
how many messages the chat declined per week and category (`requests.refusal`), and how many were flagged as self-harm per
week and rule (`requests.selfHarmRecord.rule`; a spike means over-flagging). Counts only: the monitor reads three fields
of a record (its date, its refusal category and its rule), never the text, and keeps nothing of them. It needs
`MONITOR_MONGO_URI` and `MONITOR_MONGO_DB`; without them the page says the counts are off."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .config import MonitorSettings

SELF_HARM = "self_harm"


def week_of(when: datetime) -> str:
    """The ISO week of a date, `2026-W48`."""
    iso = when.astimezone(timezone.utc).isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def weekly_counts(docs, weeks: int = 8, now: datetime | None = None) -> dict:
    """{"weeks": [...], "refusals": {category: [count per week]}, "rules": {rule: [count per week]}} from records with
    `date`, `refusal` and `selfHarmRecord.rule`; the last `weeks` weeks including the current one."""
    now = now or datetime.now(timezone.utc)
    names = [week_of(now - timedelta(weeks=n)) for n in range(weeks - 1, -1, -1)]
    index = {name: i for i, name in enumerate(names)}
    refusals: dict[str, list[int]] = {}
    rules: dict[str, list[int]] = {}
    for doc in docs:
        when = doc.get("date")
        if not isinstance(when, datetime) or doc.get("userId") == "monitor":
            continue
        i = index.get(week_of(when if when.tzinfo else when.replace(tzinfo=timezone.utc)))
        if i is None:
            continue
        category = doc.get("refusal")
        if category:
            refusals.setdefault(str(category), [0] * weeks)[i] += 1
        rule = (doc.get("selfHarmRecord") or {}).get("rule")
        if rule or category == SELF_HARM:
            rules.setdefault(str(rule or "unknown"), [0] * weeks)[i] += 1
    return {"weeks": names, "refusals": dict(sorted(refusals.items())), "rules": dict(sorted(rules.items()))}


def fetch(s: MonitorSettings, weeks: int = 8, now: datetime | None = None, client=None) -> dict | None:
    """The weekly counts from the database, None when not set up; {"error": text} when it cannot be read."""
    if not (s.mongo_uri and s.mongo_db):
        return None
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(weeks=weeks)
    try:
        if client is None:
            from pymongo import MongoClient   # only this module needs it; the monitor's other parts use the standard library
            client = MongoClient(s.mongo_uri, serverSelectionTimeoutMS=3000)
        try:
            docs = list(client[s.mongo_db]["requests"].find(
                {"date": {"$gte": since}, "$or": [{"refusal": {"$exists": True}}, {"selfHarmRecord": {"$exists": True}}]},
                {"_id": 0, "date": 1, "refusal": 1, "userId": 1, "selfHarmRecord.rule": 1}))
        finally:
            client.close()
    except Exception as exc:   # an unreachable database must not stop the monitor
        return {"error": f"{type(exc).__name__}: {exc}"[:200]}
    return weekly_counts(docs, weeks, now)
