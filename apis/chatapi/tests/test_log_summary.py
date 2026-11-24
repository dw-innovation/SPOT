"""Tests for log_summary.py (weekly numbers from the API log)."""

from log_summary import count, flags, report


def line(day, outcome):
    return f"{day} 10:15:02,113 INFO spot.api: chat outcome={outcome} locked=False limitations=- tools=1"


def test_counts_per_week_and_flags_a_jump():
    lines = ([line("2026-11-02", "ok")] * 95 + [line("2026-11-03", "crime")] * 5
             + [line("2026-11-10", "ok")] * 80 + [line("2026-11-11", "crime")] * 20
             + ["2026-11-11 10:00:00,000 WARNING spot.api: SPOT_API_KEY is not set", "noise"])
    periods = count(lines)
    assert list(periods) == ["2026-W45", "2026-W46"]
    assert periods["2026-W46"]["crime"] == 20
    assert flags(periods) == ["crime: 20 in 2026-W46 (20.0% of turns, before 5.0%)"]
    text = report(periods)
    assert "2026-W46" in text and "20.0%" in text and "Stands out" in text


def test_quiet_weeks_and_days():
    lines = [line("2026-11-02", "ok"), line("2026-11-02", "off_topic"), line("2026-11-03", "ok")]
    assert list(count(lines, "day")) == ["2026-11-02", "2026-11-03"]
    assert "Nothing stands out" in report(count(lines))
    assert report({}) == "No chat lines found."
