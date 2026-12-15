"""Session 27a, point 7 of the M7 review: the monitor's one request per second is one pace shared by the
checks, the canary and the frontend bridge (whatever thread they run in), the canary's token reaches the
bridge without ever entering this process's environment (a nightly run is its child), and a canary
without a token sends no blank Authorization header. Invented data; no service is called."""

import os
import sys
from pathlib import Path
import threading
import time

import pytest

from e2e import net
from e2e.config import Settings
from e2e.frontend import FrontendBridge
from spotbench.monitor import canary, checks
from spotbench.monitor.loop import Monitor

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_monitor as base  # noqa: E402

settings = base.settings


def test_threads_share_one_pace_per_host():
    pacer = checks.Pacer(0.05)
    stamps, lock = [], threading.Lock()

    def send(url):
        pacer.wait(url)
        with lock:
            stamps.append(time.monotonic())

    threads = [threading.Thread(target=send, args=("http://svc:1/x",)) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    stamps.sort()
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    assert len(stamps) == 6 and min(gaps) >= 0.045, gaps      # one pace, not one per thread


def test_a_held_host_is_closed_to_the_others_and_the_gap_counts_from_the_end():
    pacer = checks.Pacer(0.1)
    events = []

    def other():
        pacer.wait("http://svc:1/health")
        events.append(("other", time.monotonic()))

    with pacer.hold("http://svc:1"):
        t = threading.Thread(target=other)
        t.start()
        time.sleep(0.15)                      # the bridge's series of lookups takes a while
        assert events == []                    # nobody else sent to the host meanwhile
        events.append(("series ends", time.monotonic()))
    t.join(2)
    kinds = [kind for kind, _ in events]
    assert kinds == ["series ends", "other"]
    assert events[1][1] - events[0][1] >= 0.09   # the gap after the last lookup of the series


def test_the_canary_uses_the_monitors_pacer_and_keeps_the_token_out_of_the_environment(settings, monkeypatch, tmp_path):
    seen = {}
    monkeypatch.delenv("BRIDGE_AUTHORIZATION", raising=False)
    monkeypatch.delenv("SERVICE_TOKEN_SECRET", raising=False)

    class FakeBridge:
        def __init__(self, settings_, extra_env=None, **kw):
            seen["extra_env"] = extra_env

        def start(self):
            seen["environ_at_start"] = os.environ.get("BRIDGE_AUTHORIZATION")

        def close(self):
            pass

    class StopHere(Exception):
        pass

    class Hops:
        bridge = None

        def __init__(self, settings_, bridge, geocoder, token, chat_key="", pacer=None):
            seen["pacer"], seen["token"] = pacer, token
            raise StopHere

    monkeypatch.setattr(canary, "FrontendBridge", FakeBridge)
    monkeypatch.setattr(canary, "MonitorHops", Hops)
    shared = checks.Pacer(1.0)
    with pytest.raises(StopHere):
        canary.run_canary(settings, paths=("chat",), pacer=shared, log=lambda x: None)
    assert seen["pacer"] is shared and seen["token"] == settings.token
    assert seen["extra_env"]["BRIDGE_AUTHORIZATION"] == f"Bearer {settings.token}"
    assert os.environ.get("BRIDGE_AUTHORIZATION") is None and seen["environ_at_start"] is None
    assert os.environ.get("SERVICE_TOKEN_SECRET") is None       # a nightly run would have inherited both


def test_the_monitor_hands_its_one_pacer_to_the_canary(settings, monkeypatch):
    m = Monitor(settings, log=lambda x: None)
    got = []
    monkeypatch.setattr(canary, "run_canary", lambda s, log=None, pacer=None: got.append(pacer) or (
        {"run_id": "r", "ts": 1.0, "passed": 1, "total": 1, "f1": 1.0, "seconds": 1.0, "ok": True, "detail": ""}, [], []))
    m.canary()
    assert got == [m.pacer]                                       # the checks use m.pacer too


def test_a_bridge_op_holds_the_tag_search_host(monkeypatch):
    held = []

    class Pacer:
        def hold(self, url):
            held.append(url)
            import contextlib
            return contextlib.nullcontext()

    class Bridge:
        def request(self, op, request_id, **payload):
            return {"ok": True, "result": {"x": 1}, "fetches": []}, 0.1

    hops = canary.MonitorHops(Settings(tagsearch="http://tags.invalid:5810"), Bridge(), None, "tok", pacer=Pacer())
    assert hops.convert({"entities": []}, "rid").ok
    assert held == ["http://tags.invalid:5810"]


def test_a_canary_without_a_token_sends_no_blank_authorization_header(monkeypatch):
    seen = []

    def fake_call(method, url, body=None, headers=None, timeout=90.0, auth=True):
        seen.append(headers or {})
        return net.Response(401, {"detail": "missing token"}, 0.01)

    monkeypatch.setattr(net, "call", fake_call)
    hops = canary.MonitorHops(Settings(), None, None, "", pacer=checks.Pacer(0.0))
    hops.nlp("cinemas", "rid")
    assert "Authorization" not in seen[0] and seen[0]["X-Spot-User"] == "monitor"
