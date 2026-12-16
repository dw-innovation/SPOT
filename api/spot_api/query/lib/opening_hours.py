"""The tests "open now", "open Sunday", "open at 14:30", "open Friday 22:00" on `opening_hours`.

The need is a condition `opening_hours = "open now"` (or `open 14:30`, `open sunday`, `open sunday 14:30`; the
words "on" and "at" and the English day names, full or short, are read). The tag is read by the SQL function
`spot_open_at` (sql/opening_hours.sql): the usual subset of OSM's opening_hours, `24/7`, day lists and ranges,
several time ranges, `off`, rules that run past midnight, later rules replacing earlier ones. A value in a form it
does not read is never open. `opening_hours = 24/7` and any other value that is not a need stays the plain equality
it was.

`now` is read when the SQL is built, in `OPENING_HOURS_TIMEZONE` (default Europe/Berlin: the time zone of an object is
not in the data, and the instances serve Central Europe); `OPENING_HOURS_NOW` (ISO, local time) pins it for tests and
the benchmark stack.

`OPENING_HOURS` (default `auto`): `auto` installs the function when the database lacks it and the role may create it
(the first search that needs it), `off` never installs (a search that needs it then answers 400 `openingHoursUnavailable`
with the file to run).
"""

import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import NamedTuple, Optional
from zoneinfo import ZoneInfo

from psycopg2 import sql

from ..assets import assets_dir
from .errors import SpotQueryError

log = logging.getLogger(__name__)

KEY = "opening_hours"
FUNCTION = "spot_open_at"
SQL_FILE = assets_dir() / "sql" / "opening_hours.sql"

DAYS = {
    0: ("monday", "mon", "mo"), 1: ("tuesday", "tues", "tue", "tu"), 2: ("wednesday", "wed", "we"),
    3: ("thursday", "thurs", "thur", "thu", "th"), 4: ("friday", "fri", "fr"), 5: ("saturday", "sat", "sa"),
    6: ("sunday", "sun", "su"),
}
DAY_OF = {name: number for number, names in DAYS.items() for name in names}

_TIME = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$")


class Need(NamedTuple):
    """A day (0 Monday ... 6 Sunday, None: any day) and a minute after midnight (None: at some time of the day)."""
    day: Optional[int]
    minute: Optional[int]


def _clock(token: str) -> Optional[int]:
    """Minutes after midnight of "14:30", "9:05", "3pm", "11:15 am"; None when it is not a time."""
    match = _TIME.match(token)
    # A bare number ("14") is not a time: it needs minutes or am/pm.
    if not match or not (match.group(2) or match.group(3)):
        return None
    hour, minute, suffix = int(match.group(1)), int(match.group(2) or 0), match.group(3)
    if suffix:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if suffix == "pm" else 0)
    # 24:00 is allowed (closing at midnight), 24:30 is not.
    if hour > 24 or minute > 59 or (hour == 24 and minute):
        return None
    return hour * 60 + minute


_ALWAYS = re.compile(r"^(open\s+)?(24\s*/\s*7|24\s*hours|around the clock|always)$")


def always_open(value) -> bool:
    """"open 24/7", "24 hours", "always": the tag's own word for it is `24/7`, so the test is that equality."""
    return isinstance(value, str) and bool(_ALWAYS.match(" ".join(value.lower().split())))


def now() -> datetime:
    pinned = os.getenv("OPENING_HOURS_NOW", "").strip()
    zone = ZoneInfo(os.getenv("OPENING_HOURS_TIMEZONE", "Europe/Berlin").strip() or "Europe/Berlin")
    if pinned:
        return datetime.fromisoformat(pinned).replace(tzinfo=zone)
    return datetime.now(zone)


def parse_need(value) -> Optional[Need]:
    """The need a value says, or None when it is not one ("24/7", "Mo-Fr 08:00-18:00", "yes").

    Raises SpotQueryError "invalidOpeningHours" for a value that starts with "open" or is "now" but cannot be read.
    """
    if not isinstance(value, str) or always_open(value):
        return None
    text = " ".join(value.lower().replace(",", " ").split())
    starts_open = text == "open" or text.startswith("open ") or text == "now"
    if not starts_open:
        return None
    words = [word for word in text.split() if word not in ("open", "on", "at", "is", "from")]
    # "3 pm" is one time
    tokens, index = [], 0
    while index < len(words):
        if index + 1 < len(words) and words[index + 1] in ("am", "pm") and words[index].isdigit():
            tokens.append(words[index] + words[index + 1])
            index += 2
        else:
            tokens.append(words[index])
            index += 1
    day, minute, is_now = None, None, False
    for token in tokens:
        if token == "now":
            is_now = True
        elif token == "today":
            day = now().weekday()
        elif token in DAY_OF and day is None:
            day = DAY_OF[token]
        elif _clock(token) is not None and minute is None:
            minute = _clock(token)
        else:
            raise SpotQueryError("invalidOpeningHours", f"'{value}' is not an opening-hours need; use 'open now', "
                                 "'open 14:30', 'open Sunday' or 'open Sunday 14:30'")
    if is_now:
        if day is not None or minute is not None:
            raise SpotQueryError("invalidOpeningHours", f"'{value}' mixes 'now' with a day or a time")
        moment = now()
        return Need(moment.weekday(), moment.hour * 60 + moment.minute)
    if day is None and minute is None:
        raise SpotQueryError("invalidOpeningHours", f"'{value}' names no day and no time")
    if day is None:                      # a time alone: today
        day = now().weekday()
    return Need(day, minute)


def open_at_sql(need: Need):
    """The test on the tag: present, and open at the need."""
    return sql.SQL("(tags ? {key} AND {function}(tags->>{key}, {day}, {minute}) IS TRUE)").format(
        key=sql.Literal(KEY), function=sql.SQL(FUNCTION), day=sql.Literal(need.day),
        minute=sql.Literal(need.minute))


def needs_function(spot_query) -> bool:
    """True when a condition of the query is an opening-hours need."""
    def walk(filters):
        for item in filters or []:
            if not isinstance(item, dict):
                continue
            if "and" in item or "or" in item:
                if walk(item.get("and") or item.get("or")):
                    return True
            elif item.get("key") == KEY and item.get("operator") in ("=", "~") and parse_need(item.get("value")):
                return True
        return False
    return any(walk(node.get("filters")) for node in spot_query.get("nodes", []))


def ensure_function(connection, spot_query) -> None:
    """Make sure the database has `spot_open_at` when the query needs it: install it (`OPENING_HOURS=auto`) or say
    what to run. A database that has it is not touched."""
    if not needs_function(spot_query):
        return
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regproc(%s) IS NOT NULL", (FUNCTION,))
        present = cursor.fetchone()[0]
    connection.rollback()
    if present:
        return
    if os.getenv("OPENING_HOURS", "auto").strip().lower() not in ("off", "false", "0", "no"):
        try:
            with connection.cursor() as cursor:
                cursor.execute(SQL_FILE.read_text())
            connection.commit()
            log.info("installed %s", FUNCTION)
            return
        except Exception as exc:  # noqa: BLE001 - a role that may not create it, or a read replica
            connection.rollback()
            log.warning("could not install %s: %s", FUNCTION, exc)
            # another process may have made it meanwhile
            with connection.cursor() as cursor:
                cursor.execute("SELECT to_regproc(%s) IS NOT NULL", (FUNCTION,))
                if cursor.fetchone()[0]:
                    connection.rollback()
                    return
            connection.rollback()
    raise SpotQueryError("openingHoursUnavailable", f"the database has no function {FUNCTION}; run the query API's "
                         "sql/opening_hours.sql on it once (psql -f sql/opening_hours.sql)")
