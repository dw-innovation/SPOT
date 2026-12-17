"""Session 23b: the monitor and dashboard. Everything runs against dummy servers on 127.0.0.1 and invented
figures; nothing reaches a real service and nothing calls the hub."""

import base64
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from e2e import net
from e2e.cases import load_cases
from e2e.geocode import GeocodeCache
from spotbench.monitor import alerts, canary, checks, config, dashboard, server
from spotbench.monitor.loop import Monitor
from spotbench.monitor.store import Store


class Fake:
    """A dummy service: answers `status` with `body`, remembers the requests it got."""

    def __init__(self, status=200, body=None, port=0):
        self.status, self.body, self.requests = status, body if body is not None else {"status": "ok"}, []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                fake.requests.append({"method": self.command, "path": self.path, "headers": dict(self.headers),
                                      "body": self.rfile.read(length).decode() if length else ""})
                raw = json.dumps(fake.body).encode()
                self.send_response(fake.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = _answer

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture(autouse=True)
def no_real_nightly_run(monkeypatch):
    """A test never starts a real `./bench` child: tick() starts the nightly run once the clock is past the
    hour, and that child inherits LODESTAR_WORK and deletes the scorer's report of the run that is testing."""
    monkeypatch.setattr(Monitor, "nightly", lambda self, kind="offline": {})


@pytest.fixture
def settings(tmp_path):
    s = config.load(environ={"MONITOR_FOLDER": str(tmp_path), "MONITOR_TOKEN": "invented-monitor-token"},
                    env_file=tmp_path / "none.env")
    s.min_gap, s.timeout = 0.0, 2.0
    return s


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.sqlite", None)
    yield s
    s.close()


def nlp_health(hub_ok=True, stores=None):
    return {"status": "ok" if hub_ok else "degraded", "checks": {
        "tagSearch": {"ok": True, "latencyMs": 5, "critical": True},
        "llmHub": {"ok": hub_ok, "latencyMs": 40, "critical": True, "detail": "reachable" if hub_ok else "no answer"}},
        "stores": stores or []}


# -- settings ------------------------------------------------------------------------------

def test_defaults_are_the_plans_defaults(tmp_path):
    s = config.load(environ={"MONITOR_FOLDER": str(tmp_path)}, env_file=tmp_path / "none.env")
    assert (s.check_interval, s.canary_interval) == (300, 3600)
    assert s.canary and s.nightly_offline and not s.nightly_quick
    assert not s.alerts_on and s.dashboard_password == "" and s.warn_at == 0.7 and s.min_gap == 1.0
    assert s.disk_limit == "5%"


def test_env_file_then_environment(tmp_path):
    env = tmp_path / "m.env"
    env.write_text('# c\nMONITOR_CHECK_INTERVAL=60\nMONITOR_DASHBOARD_PASSWORD="a:b c"\nMONITOR_WARN_AT=0.5\n')
    s = config.load(env, environ={"MONITOR_FOLDER": str(tmp_path), "MONITOR_WARN_AT": "0.6"})
    assert s.check_interval == 60 and s.dashboard_password == "a:b c" and s.warn_at == 0.6


@pytest.mark.parametrize("text", ["0", "-5%", "abc", "5 parsecs", ""])
def test_a_junk_limit_is_refused(text):
    with pytest.raises(ValueError):
        config.parse_limit(text, 1000)


def test_limits_are_shares_or_sizes():
    assert config.parse_limit("5%", 1000) == 50 and config.parse_limit("2MB", 0) == 2_000_000


# -- the disk limit of the monitor's own store ---------------------------------------------

def test_the_oldest_results_go_first(tmp_path):
    s = Store(tmp_path / "limit.sqlite", 60_000)
    for i in range(3000):
        s.add_check(float(i), "nlp", True, 200, 1.0, "x" * 50)
    assert s.used_bytes() > 60_000
    deleted = s.prune()
    left = s.rows("select min(ts) lo, max(ts) hi, count(*) n from checks")[0]
    assert deleted > 0 and s.used_bytes() <= 60_000
    assert left["hi"] == 2999.0 and left["lo"] > 0 and left["n"] < 3000      # the newest stay
    s.close()


def test_the_newest_row_of_every_table_stays_even_over_the_limit(tmp_path):
    s = Store(tmp_path / "tiny.sqlite", 1)          # a limit no store can meet
    s.add_check(1.0, "nlp", True, 200, 1.0)
    s.add_check(2.0, "nlp", True, 200, 1.0)
    s.add_canary({"run_id": "r", "ts": 3.0, "passed": 1, "total": 1, "f1": 1, "seconds": 1, "ok": True}, [])
    s.prune()
    assert [r["ts"] for r in s.rows("select ts from checks")] == [2.0]
    assert s.last_ts("canary_runs") == 3.0
    s.close()


def test_no_limit_deletes_nothing(store):
    for i in range(50):
        store.add_check(float(i), "nlp", True, 200, 1.0)
    assert store.prune() == 0 and store.record_count() == 50


# -- the warning on a store's disk use -------------------------------------------------------

@pytest.mark.parametrize("share,bad", [(0.5, False), (0.69, False), (0.7, True), (0.95, True), (None, False)])
def test_a_store_warns_at_70_percent_of_its_limit(share, bad):
    found = alerts.store_findings([{"source": "nlp", "store": "nlpRequests", "shareUsed": share}], 0.7)
    assert found[0][2] is bad and found[0][0] == "store:nlp/nlpRequests"


def test_the_warning_level_is_a_setting():
    found = alerts.store_findings([{"source": "a", "store": "b", "shareUsed": 0.5}], 0.4)
    assert found[0][2] is True


def test_days_left_at_the_rate_of_the_week():
    day = 86400
    series = [{"ts": i * day, "size": 100 + 10 * i} for i in range(7)]         # +10 per day, 160 now
    assert dashboard.days_left(series, 260, 6 * day) == pytest.approx(10, abs=0.01)
    assert dashboard.days_left([{"ts": i * day, "size": 100} for i in range(7)], 260, 6 * day) is None   # not growing
    assert dashboard.days_left(series, None, 6 * day) is None                                          # no limit


# -- alerts ----------------------------------------------------------------------------------

def test_a_service_turns_red_after_two_bad_checks_and_green_again(settings, store):
    receiver = Fake()
    settings.alert_webhook = receiver.url + "/hook"
    a = alerts.Alerter(settings, store)
    assert a.observe("service:nlp", "the service nlp", True, "HTTP 503") is None        # one bad check: no alert
    assert a.observe("service:nlp", "the service nlp", True, "HTTP 503") == "red"
    assert a.observe("service:nlp", "the service nlp", True, "HTTP 503") is None        # still red: no new message
    assert a.observe("service:nlp", "the service nlp", False) == "green"
    assert a.observe("service:nlp", "the service nlp", False) is None
    bodies = [json.loads(r["body"]) for r in receiver.requests]
    assert [b["state"] for b in bodies] == ["red", "green"]
    assert "RED" in bodies[0]["text"] and "HTTP 503" in bodies[0]["text"] and "green again" in bodies[1]["text"]
    receiver.stop()


def test_a_dropped_request_is_no_alert(settings, store):
    a = alerts.Alerter(settings, store)
    for bad in (True, False, True, False, True, False):
        assert a.observe("service:chat", "chat", bad) is None
    assert store.recent_events() == []


def test_alerts_are_off_without_a_target(settings, store):
    assert not settings.alerts_on
    a = alerts.Alerter(settings, store)
    a.observe("canary", "the canary", True, after=1)
    event = store.recent_events()[0]
    assert event["state"] == "red" and event["delivered"] == "off"      # still written down, nothing sent


def test_an_alert_that_cannot_be_sent_is_logged_not_raised(settings, store):
    settings.alert_webhook = "http://127.0.0.1:9/never"
    a = alerts.Alerter(settings, store)
    a.observe("canary", "the canary", True, after=1)
    assert "failed" in store.recent_events()[0]["delivered"]


# -- availability: a service broken on purpose turns red and back ----------------------------

def test_a_broken_service_is_red_and_back_to_green(settings, store):
    nlp, chat, tag, query = Fake(body=nlp_health()), Fake(), Fake(), Fake(body={"checks": {"database": {"ok": True, "latencyMs": 1, "detail": "SELECT 1 ok"}}})
    settings.nlp, settings.chat, settings.tagsearch, settings.query = nlp.url, chat.url, tag.url, query.url
    receiver = Fake()
    settings.alert_webhook = receiver.url
    settings.alert_after = 1
    monitor = Monitor(settings, log=lambda t: None)
    states = lambda: {p.service: p.ok for p in monitor.check()}      # noqa: E731
    assert all(states().values())
    chat.stop()                                                      # broken on purpose
    now = states()
    assert now["chat"] is False and now["nlp"] is True
    chat2 = Fake(port=chat.port)                                     # repaired
    assert all(states().values())
    texts = [json.loads(r["body"]) for r in receiver.requests]
    assert [(t["key"], t["state"]) for t in texts] == [("service:chat", "red"), ("service:chat", "green")]
    # every request was labelled as the monitor's, with its token
    for fake in (nlp, tag, query):
        assert all(r["headers"]["X-Spot-User"] == "monitor" and r["headers"]["Authorization"] == "Bearer invented-monitor-token"
                   for r in fake.requests)
    for fake in (nlp, tag, query, chat2, receiver):
        fake.stop()


def test_the_hub_and_the_database_are_read_from_the_answers(settings):
    nlp = Fake(status=503, body=nlp_health(hub_ok=False))
    query = Fake(status=503, body={"checks": {"database": {"ok": False, "latencyMs": 0, "detail": "down"}}})
    ok = Fake()
    settings.nlp, settings.query, settings.chat, settings.tagsearch = nlp.url, query.url, ok.url, ok.url
    by = {p.service: p for p in checks.probe_all(settings)}
    assert not by["llmhub"].ok and by["llmhub"].detail == "no answer" and not by["database"].ok
    assert by["nlp"].ok is False and "llmHub: no answer" in by["nlp"].detail and by["chat"].ok
    for f in (nlp, query, ok):
        f.stop()


def test_a_service_that_does_not_answer_is_down_with_the_reason(settings):
    dead = Fake()
    dead.stop()
    settings.nlp = settings.chat = settings.tagsearch = settings.query = dead.url
    by = {p.service: p for p in checks.probe_all(settings)}
    assert not by["nlp"].ok and by["nlp"].status == 0 and "URLError" in by["nlp"].detail
    assert "did not answer" in by["llmhub"].detail          # derived: not alerted twice


def test_the_pacer_keeps_one_second_between_requests_to_one_service():
    now, slept = [0.0], []
    pacer = checks.Pacer(1.0, clock=lambda: now[0], sleep=lambda x: (slept.append(x), now.__setitem__(0, now[0] + x)))
    pacer.wait("http://a:1/x")
    pacer.wait("http://a:1/y")
    pacer.wait("http://b:2/x")
    assert slept == [1.0]


def test_stores_are_recorded_from_the_services_answers(settings, store):
    stores = [{"store": "nlpRequests", "sizeBytes": 700, "limitBytes": 1000, "shareUsed": 0.7, "records": 12}]
    nlp = Fake(body=nlp_health(stores=stores))
    settings.nlp = nlp.url
    settings.chat = settings.tagsearch = settings.query = nlp.url
    checks.record(store, checks.probe_all(settings), 100.0)
    row = next(r for r in store.latest_stores() if r["source"] == "nlp")
    assert (row["source"], row["store"], row["size"], row["lim"], row["share"], row["records"]) == ("nlp", "nlpRequests", 700, 1000, 0.7, 12)
    nlp.stop()


# -- the dashboard ----------------------------------------------------------------------------

def test_the_dashboard_shows_services_stores_canary_benchmark_and_alerts(settings, store):
    store.limit_bytes = 10_000_000
    for i in range(6):
        store.add_check(1000.0 + i * 300, "nlp", i != 3, 200 if i != 3 else 503, 20.0 + i, "")
    store.add_stores(1000.0, "nlp", [{"store": "nlpRequests", "sizeBytes": 800, "limitBytes": 1000, "shareUsed": 0.8, "records": 5},
                                     {"store": "debug", "sizeBytes": 5, "limitBytes": None, "shareUsed": None, "records": 1}])
    store.add_canary({"run_id": "r1", "ts": 1900.0, "passed": 1, "total": 2, "f1": 0.5, "seconds": 9, "ok": False, "detail": ""},
                     [{"case_id": "c1", "path": "chat", "ok": True, "status": "ok", "f1": 1.0, "returned": 19, "seconds": 3.1},
                      {"case_id": "c2", "path": "oneshot", "ok": False, "status": "failed", "f1": None, "returned": 0, "seconds": 2.0,
                       "failed_hop": "run", "error": "<script>x</script>"}])
    store.add_bench(1950.0, "offline", "n1", True, "fine", "Layer 1 ok\n<b>raw</b>")
    store.add_event(1960.0, "service:nlp", "red", "SPOT monitor: the service nlp is RED", "off")
    store.set_state("service:nlp", "red", 1900.0, 2, "HTTP 503")
    page = dashboard.render(settings, store, 2000.0)
    for needle in ("Services", "nlp", "Disk use of the stores", "80.0% (warning)", "no limit", "Canary", "1 of 2 passed", "FAIL",
                   "Benchmark", "Layer 1 ok", "Latest alerts", "Red: nlp", "monitor/results"):
        assert needle in page, needle
    assert "<script>" not in page and "&lt;script&gt;" in page and "&lt;b&gt;raw" in page    # nothing is injected


def test_an_empty_store_still_renders(settings, store):
    assert "No check has run yet" in dashboard.render(settings, store, 5.0)


# -- the page behind a password ---------------------------------------------------------------

def get(port, auth=None):
    request = urllib.request.Request(f"http://127.0.0.1:{port}/", headers={"Authorization": auth} if auth else {})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def basic(user, password):
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


def test_the_dashboard_is_behind_a_password(settings, store):
    settings.dashboard_port = 0
    settings.dashboard_dir.mkdir(parents=True, exist_ok=True)
    (settings.dashboard_dir / "index.html").write_text("<p>page</p>")
    settings.dashboard_password = ""
    closed = server.serve(settings)
    assert get(closed.server_address[1], basic("spot", ""))[0] == 503          # closed without a password
    closed.shutdown()
    settings.dashboard_password = "pa:ss word"                                   # a colon is allowed
    httpd = server.serve(settings)
    port = httpd.server_address[1]
    assert get(port)[0] == 401
    assert get(port, basic("spot", "wrong"))[0] == 401
    assert get(port, basic("other", "pa:ss word"))[0] == 401
    assert get(port, "Basic !!!not-base64")[0] == 401
    assert get(port, basic("spot", "pa:ss word")) == (200, b"<p>page</p>")
    httpd.shutdown()


# -- the canary ---------------------------------------------------------------------------------

def test_the_canary_cases_are_valid_and_their_areas_are_recorded():
    cases = load_cases(config.CANARY_FILE)
    cache = GeocodeCache(config.CANARY_GEOCODE)
    assert len(cases) == 6
    weak = [c for c in cases if c.info.get("known_weak")]
    assert [c.id for c in weak] == ["c6"] and not weak[0].turns[0].isascii()     # a non-Latin weakness stays visible
    assert sum(not c.turns[0].isascii() or not c.info["areas"][0].isascii() for c in cases if c not in weak) >= 1
    for case in cases:
        assert case.info["expect"]["ids"], case.id
        for area in case.info["areas"]:
            assert cache.has(area), area                                         # the shipped geocoding covers every case
        assert cache.lookup(case.info["areas"][0]) is not None


def row(path, status, ids, seconds=1.0, query=None):
    return {"path": path, "status": status, "seconds": seconds, "failed_hop": None if status == "ok" else "run", "error": None,
            "final": {"result": {"features": [{"osm_ids": [i]} for i in ids]}, "query": query or {}}}


def test_a_case_passes_with_an_f1_against_its_expected_ids():
    case = type("C", (), {"id": "c1", "info": {"expect": {"ids": ["node/1", "node/2", "node/3", "node/4"]}}})
    ok = canary.evaluate(case, row("chat", "ok", ["node/1", "node/2", "node/3", "node/4"]), 0.8)
    assert ok["ok"] and ok["f1"] == 1.0
    partial = canary.evaluate(case, row("chat", "ok", ["node/1", "node/2", "node/3", "node/9"]), 0.8)
    assert partial["ok"] is False and partial["f1"] == 0.75 and "F1 0.75" in partial["error"]
    empty = canary.evaluate(case, row("oneshot", "ok", []), 0.8)
    assert empty["ok"] is False and empty["f1"] == 0.0
    failed = canary.evaluate(case, row("oneshot", "failed", []), 0.8)
    assert failed["ok"] is False and failed["failed_hop"] == "run"


def test_a_case_without_ids_needs_a_count_and_the_tags():
    case = type("C", (), {"id": "c9", "info": {"expect": {"min_count": 2, "tags": [["amenity", "cinema"]]}}})
    query = {"nodes": [{"filters": [{"or": [{"key": "amenity", "operator": "=", "value": "cinema"}]}]}]}
    assert canary.evaluate(case, row("chat", "ok", ["n/1", "n/2"], query=query), 0.8)["ok"]
    assert not canary.evaluate(case, row("chat", "ok", ["n/1"], query=query), 0.8)["ok"]
    assert not canary.evaluate(case, row("chat", "ok", ["n/1", "n/2"], query={"nodes": []}), 0.8)["ok"]


def test_every_canary_request_is_the_monitors_with_its_token(monkeypatch):
    seen = []

    def fake_call(method, url, body=None, headers=None, timeout=90.0, auth=True):
        seen.append({"url": url, "body": body, "headers": headers or {}, "auth": auth})
        return net.Response(200, {"imr": {"nodes": [{"id": 0}]}, "query": {}, "results": {"features": []}}, 0.01)

    monkeypatch.setattr(net, "call", fake_call)
    from e2e.config import Settings
    hops = canary.MonitorHops(Settings(), None, None, "tok-123", chat_key="", pacer=checks.Pacer(0.0))
    hops.nlp("cinemas in Koeln", "rid")
    hops.chat("cinemas in Koeln", None, [], "rid")
    hops.validate({"area": {}}, "rid")
    hops.run({"area": {}}, "rid")
    assert len(seen) == 4
    for call in seen:
        assert call["headers"]["Authorization"] == "Bearer tok-123" and call["headers"]["X-Spot-User"] == "monitor"
        assert call["auth"] is False                         # the harness' own e2e token is never added
    assert seen[0]["body"]["username"] == "monitor"


# -- when things are due ----------------------------------------------------------------------

def test_a_restart_does_not_repeat_a_canary_and_the_nightly_run_is_once_a_day(settings):
    t = [1_700_000_000.0]
    settings.canary_interval = 3600
    settings.nightly_quick = True
    m = Monitor(settings, log=lambda x: None, clock=lambda: t[0])
    assert set(m.due()) >= {"check", "canary"}
    m.store.add_check(t[0], "nlp", True, 200, 1.0)
    m.store.add_canary({"run_id": "r", "ts": t[0], "passed": 1, "total": 1, "f1": 1, "seconds": 1, "ok": True}, [])
    t[0] += 301
    assert m.due().count("canary") == 0 and "check" in m.due()                   # not before the hour
    t[0] += 3600
    assert "canary" in m.due()
    # the nightly run: after the hour of the day, once a day; quick only when switched on
    from datetime import datetime, timezone
    midnight = datetime.fromtimestamp(t[0], timezone.utc).replace(hour=0, minute=0, second=0).timestamp()
    t[0] = midnight + 3600 * (settings.nightly_hour - 1)
    assert "offline" not in m.due()
    t[0] = midnight + 3600 * settings.nightly_hour + 60
    assert "offline" in m.due() and "quick" in m.due()
    m.store.add_bench(t[0], "offline", "n", True, "")
    assert "offline" not in m.due() and "quick" in m.due()
    settings.nightly_quick = False
    assert "quick" not in m.due()
    t[0] += 86400
    assert "offline" in m.due()


def test_a_canary_whose_result_failed_to_store_is_not_run_again_at_once(settings, monkeypatch):
    t = [1_700_000_000.0]
    settings.canary_interval = 3600
    m = Monitor(settings, log=lambda x: None, clock=lambda: t[0])
    runs = []
    def broken():
        runs.append(t[0])
        raise OSError("disk full")
    monkeypatch.setattr(m, "canary", broken)
    m.store.add_check(t[0], "nlp", True, 200, 1.0)
    assert "canary" in m.tick()
    m._busy["canary"].join(5)
    t[0] += 10
    assert "canary" not in m.due() and len(runs) == 1                           # not back to back
    t[0] += 3600
    assert "canary" in m.due()


def test_a_known_weak_case_is_shown_but_does_not_turn_the_canary_red(settings, tmp_path, monkeypatch):
    lines = [{"id": "a", "sentence": "x", "expect": {"ids": ["node/1"]}},
             {"id": "w", "sentence": "y", "expect": {"ids": ["node/2"]}, "known_weak": "the model misreads it"}]
    file = tmp_path / "canary.jsonl"
    file.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    monkeypatch.setattr(canary, "run_case", lambda case, path, hops: row(path, "ok", ["node/1"]))
    summary, verdicts, _ = canary.run_canary(settings, paths=("oneshot",), cases_file=file, hops=object(), log=lambda x: None)
    assert summary["ok"] and (summary["passed"], summary["total"]) == (1, 1) and summary["detail"] == ""
    assert [(v["case_id"], v["ok"], v["weak"]) for v in verdicts] == [("a", True, False), ("w", False, True)]
    monkeypatch.setattr(canary, "run_case", lambda case, path, hops: row(path, "ok", []))
    summary, _, _ = canary.run_canary(settings, paths=("oneshot",), cases_file=file, hops=object(), log=lambda x: None)
    assert not summary["ok"] and summary["detail"].startswith("oneshot/a:") and "/w:" not in summary["detail"]


def test_the_token_and_the_secret_are_not_on_the_docker_command_line(monkeypatch, tmp_path):
    from e2e.config import Settings
    from e2e.frontend import FrontendBridge
    monkeypatch.setenv("BRIDGE_AUTHORIZATION", "Bearer tok-secret-123")
    monkeypatch.setattr(net, "service_secret", lambda: "the-services-secret")
    bridge = FrontendBridge(Settings(node="docker", frontend=tmp_path))
    args = bridge.command()
    assert not any("tok-secret-123" in a or "the-services-secret" in a for a in args)
    assert "BRIDGE_AUTHORIZATION" in args and bridge._env["BRIDGE_AUTHORIZATION"] == "Bearer tok-secret-123"
