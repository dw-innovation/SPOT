"""A day without request records is found (scripts/log_check.py). Invented records."""

import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tools" / "nlp"))

import log_check  # noqa: E402

TODAY = date(2026, 8, 12)


def at(day, hour=10):
    return {"createdAt": datetime(2026, 8, day, hour, tzinfo=timezone.utc)}


def test_a_week_with_records_every_day_is_ok():
    records = [at(day) for day in range(5, 12)]
    result = log_check.check(records, TODAY, days=7, minimum=1)
    assert result["ok"] is True
    assert list(result["days"]) == [f"2026-08-{day:02d}" for day in range(5, 12)]
    assert result["daysBelowMinimum"] == []


def test_days_without_records_fail_the_check():
    records = [at(5), at(6), at(10), at(11), at(11)]
    result = log_check.check(records, TODAY, days=7, minimum=1)
    assert result["ok"] is False
    assert result["daysBelowMinimum"] == ["2026-08-07", "2026-08-08", "2026-08-09"]
    assert result["days"]["2026-08-11"] == 2


def test_today_does_not_count_and_a_minimum_can_be_set():
    records = [at(day) for day in range(5, 12)] + [at(12)] * 5
    assert "2026-08-12" not in log_check.check(records, TODAY, 7, 1)["days"]
    assert log_check.check(records, TODAY, 7, 2)["daysBelowMinimum"] == [
        f"2026-08-{day:02d}" for day in range(5, 12)]


def test_old_records_are_dated_by_their_timestamp_text_and_the_frontend_log_by_date():
    records = [{"timestamp": "2026-08-10 23:59:00"}, {"date": datetime(2026, 8, 11, 1)},
               {"timestamp": "junk"}, {}]
    result = log_check.check(records, TODAY, days=2, minimum=1)
    assert result == {"ok": True, "minimum": 1,
                      "days": {"2026-08-10": 1, "2026-08-11": 1}, "daysBelowMinimum": []}


def test_a_time_with_an_offset_counts_on_its_utc_day():
    from datetime import timedelta
    late = datetime(2026, 8, 11, 0, 30, tzinfo=timezone(timedelta(hours=2)))  # 10 Aug 22:30 UTC
    assert log_check.record_day({"createdAt": late}) == date(2026, 8, 10)
