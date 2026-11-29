"""Session 36a: the status page's tabs and weekly counts, and what the demo's files must not hold."""

import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from spotbench.config import REPO
from spotbench.monitor import config, dashboard, usage
from spotbench.monitor.store import Store

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def settings(tmp_path):
    return config.load(environ={"MONITOR_FOLDER": str(tmp_path), "MONITOR_TOKEN": "invented"}, env_file=tmp_path / "none.env")


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.sqlite", None)
    yield s
    s.close()


def docs():
    d = lambda day, **kw: {"date": datetime(2026, 11, day, 9, tzinfo=timezone.utc), **kw}   # noqa: E731
    return [d(23, refusal="off_topic"), d(24, refusal="off_topic"), d(25, refusal="self_harm", selfHarmRecord={"rule": "R1"}),
            d(28, refusal="self_harm", selfHarmRecord={"rule": "R2"}), d(16, refusal="self_harm", selfHarmRecord={"rule": "R1"}),
            d(26, refusal="prompt_injection", userId="monitor"), d(27), {"refusal": "x"}, d(1, refusal="old")]


def test_weekly_counts_per_category_and_self_harm_rule():
    got = usage.weekly_counts(docs(), weeks=3, now=NOW)
    assert got["weeks"] == ["2026-W46", "2026-W47", "2026-W48"]
    assert got["refusals"] == {"off_topic": [0, 0, 2], "self_harm": [0, 1, 2]}     # the monitor's own record, the one without date, and the old week are left out
    assert got["rules"] == {"R1": [0, 1, 1], "R2": [0, 0, 1]}


def test_counts_are_off_without_a_database_and_an_unreachable_one_is_not_fatal(settings):
    assert usage.fetch(settings) is None
    settings.mongo_uri, settings.mongo_db = "mongodb://127.0.0.1:1/", "x"
    assert "error" in usage.fetch(settings, client=type("C", (), {"__getitem__": lambda self, k: (_ for _ in ()).throw(OSError("down"))})())


def test_fetch_reads_three_fields_and_never_the_text(settings):
    asked = {}

    class Col:
        def find(self, query, projection):
            asked.update(query=query, projection=projection)
            return iter(docs())

    class Client:
        def __getitem__(self, name):
            return {"requests": Col()}

        def close(self):
            pass

    settings.mongo_uri, settings.mongo_db = "mongodb://x/", "db"
    usage.fetch(settings, weeks=3, now=NOW, client=Client())
    assert set(asked["projection"]) == {"_id", "date", "refusal", "userId", "selfHarmRecord.rule"}
    assert "prompt" not in asked["projection"]


def test_the_status_page_has_two_tabs_the_counts_and_a_link_from_a_red_moment(settings, store):
    settings.analytics_url = "/analytics/"
    store.add_event(1_800_000_000.0, "service:nlp", "red", "the service nlp is RED", "off")
    page = dashboard.render(settings, store, 1_800_000_100.0, usage.weekly_counts(docs(), 3, NOW))
    assert 'aria-current="page">Status</span><a href="/analytics/">Analytics</a>' in page
    assert "Refused messages per week" in page and "off_topic" in page and "over-flagging" in page
    assert 'href="/analytics/?startDate=2027-01-15&amp;endDate=2027-01-15#errors"' in page


def test_without_an_analytics_address_there_is_no_tab_and_no_link(settings, store):
    store.add_event(1000.0, "service:nlp", "red", "RED", "off")
    page = dashboard.render(settings, store, 1100.0)
    assert "<nav" not in page and "errors of that day" not in page and "Off (no database" in page


# -- tracked files hold no secret, no address of the server, no hash ----------------------------

def tracked_deploy_files():
    out = subprocess.run(["git", "ls-files", "deploy"], cwd=REPO, capture_output=True, text=True, check=True).stdout.split()
    return [REPO / f for f in out]


def test_no_tracked_deploy_file_names_the_server_a_domain_a_secret_or_a_hash():
    bad = [r"private-server", r"\$2[aby]\$\d\d\$", r"\b\d{1,3}(?:\.\d{1,3}){3}\b(?<!127\.0\.0\.1)(?<!0\.0\.0\.0)", r"sk-[A-Za-z0-9]{16,}",
           r"(?i)(password|secret|token|key)\s*[:=]\s*[A-Za-z0-9+/=_\-]{24,}$"]
    for path in tracked_deploy_files():
        if path.suffix in (".pmtiles", ".gz", ".tar") or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in bad:
            assert not re.search(pattern, text, re.M), f"{path.relative_to(REPO)} matches {pattern}"
