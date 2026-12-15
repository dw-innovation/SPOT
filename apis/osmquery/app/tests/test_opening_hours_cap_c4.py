"""Opening hours: "open now" and friends. The need is read in Python (`lib/opening_hours.py`), the tag by the SQL function
`spot_open_at` (sql/opening_hours.sql), checked against a plain Python reading of invented opening hours."""

import psycopg2
import pytest

from lib import opening_hours as oh
from lib.errors import SpotQueryError
from tests.test_db_queries import found, leaf, node, run


@pytest.fixture(autouse=True)
def pinned(monkeypatch):
    monkeypatch.setenv("OPENING_HOURS_NOW", "2026-11-30T10:30:00")      # a Monday
    monkeypatch.setenv("OPENING_HOURS_TIMEZONE", "Europe/Berlin")


@pytest.mark.parametrize("value, expected", [
    ("open now", oh.Need(0, 630)),
    ("Open Now", oh.Need(0, 630)),
    ("now", oh.Need(0, 630)),
    ("open 14:30", oh.Need(0, 870)),
    ("open at 3pm", oh.Need(0, 900)),
    ("open at 3 pm", oh.Need(0, 900)),
    ("open 12am", oh.Need(0, 0)),
    ("open sunday", oh.Need(6, None)),
    ("open on Sat", oh.Need(5, None)),
    ("open friday 22:00", oh.Need(4, 1320)),
    ("open today", oh.Need(0, None)),
])
def test_a_need_is_read(value, expected):
    assert oh.parse_need(value) == expected


@pytest.mark.parametrize("value", ["24/7", "Mo-Fr 08:00-18:00", "yes", "", "opening", None, 5])
def test_a_value_that_is_no_need_stays_an_equality(value):
    assert oh.parse_need(value) is None


@pytest.mark.parametrize("value", ["open", "open sometime", "open now monday", "open 25:00", "open monday tuesday"])
def test_a_need_that_cannot_be_read_is_named(value):
    with pytest.raises(SpotQueryError) as error:
        oh.parse_need(value)
    assert error.value.code == "invalidOpeningHours"


# ---------------------------------------------------------------------------------------------------------------
# the SQL function against a plain reading
# ---------------------------------------------------------------------------------------------------------------

CORPUS = [
    "24/7", "Mo-Su 00:00-24:00", "Mo-Fr 08:00-17:00", "Mo-Sa 08:00-20:00; Su,PH off", "Mo-Fr 09:00-12:00,13:00-18:00",
    "Mo-Fr 10:00-19:00; Sa 10:00-16:00", "Tu off", "Mo-Fr 08:00-18:00; We off", "Su 10:00-14:00; PH off",
    "Fr,Sa 22:00-02:00", "Mo-Su 18:00-03:00", "Sa-Mo 10:00-12:00", "Mo,We,Fr 07:30-09:15", "8:00-17:00",
    "Mo-Fr 08:00-18:00; PH off", "PH off", "Mo-Fr", "Sa,Su off", "Mo-Fr 08:00-12:00; Mo-Fr 13:00-17:00",
    "\"nach Vereinbarung\"", "Mo-Fr sunrise-sunset", "Mo-Fr 08:00-18:00+", "Jan-Mar Mo-Fr 08:00-18:00", "off", "",
    "Mo-Su 08:00-08:00", "Mo 24:00-24:00", " Mo-Fr  08:00 - 18:00 ", "mo-fr 08:00-18:00",
]
_DAYS = ["mo", "tu", "we", "th", "fr", "sa", "su"]


def reference(text, day, minute):
    """The same subset, read the plain way: a later rule replaces an earlier one for its days."""
    import re
    text = text.strip()
    if text.lower() == "24/7":
        return True
    today, yesterday = "", ""
    prev = (day + 6) % 7
    one = r"[0-2]?\d:[0-5]\d\s*-\s*[0-2]?\d:[0-5]\d"
    d = r"(?:mo|tu|we|th|fr|sa|su|ph)"
    pattern = re.compile(rf"^\s*({d}(?:\s*-\s*{d})?(?:\s*,\s*{d}(?:\s*-\s*{d})?)*)?\s*(off|closed|24/7|{one}(?:\s*,\s*{one})*)?\s*$")
    for rule in text.lower().split(";"):
        if not rule.strip():
            continue
        m = pattern.match(rule)
        if not m or (not m.group(1) and not m.group(2)):
            return False
        sel, times = (m.group(1) or "").strip(), (m.group(2) or "").strip()
        days = set()
        if sel:
            for item in sel.split(","):
                item = item.replace(" ", "")
                if item == "ph":
                    continue
                a, _, b = item.partition("-")
                a = _DAYS.index(a); b = _DAYS.index(b) if b else a
                days |= set(range(a, b + 1)) if a <= b else set(range(a, 7)) | set(range(0, b + 1))
            if not days:
                continue
        else:
            days = set(range(7))
        times = "00:00-24:00" if times in ("", "24/7") else "" if times in ("off", "closed") else times
        if day in days:
            today = times
        if prev in days:
            yesterday = times
    for part in (today.split(",") if today else []):
        (h1, m1), (h2, m2) = [tuple(map(int, x.split(":"))) for x in part.replace(" ", "").split("-")]
        s, e = h1 * 60 + m1, h2 * 60 + m2
        if s == e:
            continue
        if minute is None or (s < e and s <= minute < e) or (s > e and minute >= s):
            return True
    for part in (yesterday.split(",") if yesterday else []):
        (h1, m1), (h2, m2) = [tuple(map(int, x.split(":"))) for x in part.replace(" ", "").split("-")]
        s, e = h1 * 60 + m1, h2 * 60 + m2
        if s > e and (minute is None or minute < e):
            return True
    return False


@pytest.fixture
def installed(test_database):
    connection = psycopg2.connect(dbname=test_database["name"], user=test_database["user"],
                                  password=test_database["password"], host=test_database["host"],
                                  port=test_database["port"], connect_timeout=10)
    connection.autocommit = True
    cursor = connection.cursor()
    cursor.execute("DROP FUNCTION IF EXISTS spot_open_at(text, integer, integer)")
    cursor.execute(oh.SQL_FILE.read_text())
    yield cursor
    connection.close()


def test_the_function_reads_what_the_reference_reads(installed):
    points = [(day, minute) for day in range(7) for minute in (None, 0, 59, 60, 479, 480, 600, 719, 720, 779, 780,
                                                                 1019, 1020, 1079, 1080, 1199, 1200, 1319, 1320,
                                                                 1380, 1439)]
    wrong = []
    for text in CORPUS:
        for day, minute in points:
            installed.execute("SELECT spot_open_at(%s, %s, %s)", (text, day, minute))
            if installed.fetchone()[0] != reference(text, day, minute):
                wrong.append((text, day, minute))
    assert wrong == []


def test_a_few_readings_by_hand(installed):
    def at(text, day, minute):
        installed.execute("SELECT spot_open_at(%s, %s, %s)", (text, day, minute))
        return installed.fetchone()[0]
    assert at("Mo-Fr 08:00-12:00,14:00-18:00", 2, 13 * 60) is False       # the lunch break
    assert at("Mo-Fr 08:00-12:00,14:00-18:00", 2, 15 * 60) is True
    assert at("Fr 22:00-02:00", 5, 60) is True                              # Saturday 01:00, from Friday's rule
    assert at("Fr 22:00-02:00", 4, 60) is False
    assert at("Mo-Sa 08:00-20:00; Su,PH off", 6, 600) is False
    assert at("Mo-Fr 08:00-18:00; We off", 2, 600) is False                 # a later rule replaces
    assert at("\"nach Vereinbarung\"", 1, 600) is False
    assert at(None, 1, 600) is False
    assert at("24/7", 3, 5) is True


# ---------------------------------------------------------------------------------------------------------------
# the routes
# ---------------------------------------------------------------------------------------------------------------

KIOSKS = {971, 972, 973, 974, 975, 976}


def kiosks(value, operator="="):
    return [node(0, "kiosk", leaf("shop", "kiosk"), leaf("opening_hours", value, operator))]


def ids(answer):
    return {int(i.split("/")[1]) for i in found(answer).get("kiosk", set())}


def test_open_now_on_a_monday_morning(db_client, installed):
    assert ids(run(db_client, kiosks("open now"))) == {971, 972, 974}


def test_open_on_a_day_at_a_time(db_client, installed):
    assert ids(run(db_client, kiosks("open sunday 12:00"))) == {971}                 # 974 is off on Sundays
    assert ids(run(db_client, kiosks("open friday 23:00"))) == {971, 973}            # 973 is open past midnight, 974 closes at 22:00
    assert ids(run(db_client, kiosks("open saturday 01:00"))) == {971, 973}          # on Friday's rule; 972 opens at 8
    assert ids(run(db_client, kiosks("open wednesday 13:00"))) == {971, 974}         # 972 has its lunch break


def test_open_on_a_day_at_some_time(db_client, installed):
    assert ids(run(db_client, kiosks("open sunday"))) == {971, 973}              # 973: Saturday's rule runs to 02:00 on Sunday
    assert ids(run(db_client, kiosks("open saturday"))) == {971, 972, 973, 974}


def test_a_plain_opening_hours_value_is_still_an_equality(db_client, installed):
    assert ids(run(db_client, kiosks("24/7"))) == {971}
    assert ids(run(db_client, kiosks("***any***"))) == {971, 972, 973, 974, 975}


def test_a_need_that_cannot_be_read_is_a_400(db_client, installed):
    answer = run(db_client, kiosks("open sometime"))
    assert answer.status_code == 400
    assert "invalidOpeningHours" in str(answer.get_json())


@pytest.mark.parametrize("value", ["open 24/7", "24 hours", "Open 24 hours", "always", "around the clock"])
def test_open_around_the_clock_is_the_24_7_equality(db_client, installed, value):
    assert oh.always_open(value) is True
    assert ids(run(db_client, kiosks(value))) == {971}


def test_the_sql_of_a_search_names_the_function(db_client, installed):
    answer = run(db_client, kiosks("open now"), route="/get-pg-query")
    assert answer.status_code == 200 and "spot_open_at" in answer.get_data(as_text=True)


def test_the_function_is_installed_when_the_database_lacks_it(db_client, installed, monkeypatch):
    installed.execute("DROP FUNCTION spot_open_at(text, integer, integer)")
    monkeypatch.setenv("OPENING_HOURS", "auto")
    assert ids(run(db_client, kiosks("open now"))) == {971, 972, 974}


def test_without_the_function_and_without_installing_the_answer_says_what_to_run(db_client, installed, monkeypatch):
    installed.execute("DROP FUNCTION spot_open_at(text, integer, integer)")
    monkeypatch.setenv("OPENING_HOURS", "off")
    answer = run(db_client, kiosks("open now"))
    assert answer.status_code == 400
    assert "openingHoursUnavailable" in str(answer.get_json())
