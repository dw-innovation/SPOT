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
    # the private server's own names stay out of the tracked files, this one included: one regex per line in the
    # git-ignored deploy/private-patterns.local, where it exists
    local = REPO / "deploy" / "private-patterns.local"
    private = [l.strip() for l in local.read_text().splitlines() if l.strip() and not l.startswith("#")] if local.exists() else []
    bad = private + [r"\$2[aby]\$\d\d\$", r"\b(?!10\.|127\.0\.0\.1\b|0\.0\.0\.0\b|192\.168\.)\d{1,3}(?:\.\d{1,3}){3}\b", r"sk-[A-Za-z0-9]{16,}",
           r"(?i)(password|secret|token|key)\s*[:=]\s*[A-Za-z0-9+/=_\-]{24,}$"]
    for path in tracked_deploy_files():
        if path.suffix in (".pmtiles", ".gz", ".tar") or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in bad:
            if path.suffix == ".svg" and pattern.startswith(r"\b(?!10"):
                continue   # an SVG path's numbers ("2.02.67.53") look like an address
            if path.name == "test_gate.py" and pattern.startswith(r"\$2"):
                continue   # its HASH is the test vector of "right-password", no real password
            assert not re.search(pattern, text, re.M), f"{path.relative_to(REPO)} matches {pattern}"


# -- the compose files are valid with the placeholder files --------------------------------------------------------------

def compose_config(folder, env_files, extra_env=None):
    import os
    import shutil
    if not shutil.which("docker"):
        pytest.skip("no docker")
    env = {**os.environ, **{f"TAG_{n}": "x" for n in ("TAGSEARCH", "OSMQUERY", "NLP", "CHAT", "FRONTEND", "ANALYTICS", "MONITOR")}, **(extra_env or {})}
    command = ["docker", "compose"] + [a for f in env_files for a in ("--env-file", str(REPO / "deploy" / f))] + \
              ["-f", str(REPO / "deploy" / folder / "compose.yaml"), "config", "-q"]
    return subprocess.run(command, capture_output=True, text=True, env=env, cwd=REPO / "deploy" / folder)


def test_the_demo_compose_is_valid_with_the_placeholder_env_file():
    filled = {"PG_PASSWORD": "p", "ES_PASSWORD": "e", "SERVICE_TOKEN_SECRET": "s" * 32, "NEXTAUTH_SECRET": "n", "APP_SALT": "a",
              "HEALTH_TOKEN": "h", "LLM_BASE_URL": "http://hub.invalid", "LLM_API_KEY": "k", "LLM_MODEL": "m"}
    done = compose_config("demo", ["demo/.env.example"], filled)
    assert done.returncode == 0, done.stderr


def test_the_monitor_compose_is_valid_with_the_placeholder_env_file(tmp_path):
    import shutil
    real = REPO / "deploy" / "monitor" / "monitor.env"
    made = not real.exists()
    if made:
        shutil.copy(REPO / "deploy" / "monitor" / "monitor.env.example", real)
    try:
        done = compose_config("monitor", ["demo/.env.example"])
    finally:
        if made:
            real.unlink()
    assert done.returncode == 0, done.stderr


def test_no_pipeline_service_publishes_a_port_and_every_one_has_a_memory_limit_in_the_budget():
    import json
    import os
    import shutil
    if not shutil.which("docker"):
        pytest.skip("no docker")
    env = {**os.environ, **{f"TAG_{n}": "x" for n in ("TAGSEARCH", "OSMQUERY", "NLP", "CHAT", "FRONTEND", "ANALYTICS")},
           "PG_PASSWORD": "p", "ES_PASSWORD": "e", "SERVICE_TOKEN_SECRET": "s" * 32, "NEXTAUTH_SECRET": "n", "APP_SALT": "a",
           "HEALTH_TOKEN": "h", "LLM_BASE_URL": "http://hub.invalid", "LLM_API_KEY": "k", "LLM_MODEL": "m", "FRONT_NETWORK": "front-net",
           "ANALYTICS_INTERNAL_AUTH": "a:b", "NEXTAUTH_URL": "http://x"}
    out = subprocess.run(["docker", "compose", "-f", "compose.yaml", "config", "--format", "json"], capture_output=True, text=True,
                         env=env, cwd=REPO / "deploy" / "demo", check=True).stdout
    services = json.loads(out)["services"]
    total = 0
    for name, service in services.items():
        assert not service.get("ports"), f"{name} publishes a port"
        assert service.get("mem_limit"), f"{name} has no memory limit"
        assert service.get("healthcheck") or name in ("tagsearch", "osmquery", "nlp", "chat", "spot-frontend"), f"{name} has no health check"
        assert service.get("restart") == "unless-stopped", name
        total += int(service["mem_limit"])
    assert total <= 5.5 * 1024 ** 3, f"the limits add up to {total / 1024 ** 3:.2f} GB"
    on_front = {n for n, s in services.items() if "front" in (s.get("networks") or {})}
    assert on_front == {"spot-frontend", "spot-analytics", "spot-tiles"}
