"""Availability: each service's health endpoint, one GET each, a timeout, no retries, at most one request
per second to one service. Read-only; every request is labelled as monitor traffic."""

from __future__ import annotations

import json
import contextlib
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlsplit

from .config import MonitorSettings
from .store import Store

USER_AGENT = "spot-monitor/0.1"


class Pacer:
    """At most one request per `gap` seconds to one host:port (the services' limit for the monitor).

    One Pacer is shared by everything the monitor sends (the checks, the canary and the frontend
    bridge), whatever thread it runs in: the gap is kept per host, not per caller. A caller that
    sends several requests in one go (the bridge's tag lookups) holds the host with `hold`, so no
    other request goes to it meanwhile and the next one waits the gap after the last of them."""

    def __init__(self, gap: float, clock=time.monotonic, sleep=time.sleep):
        self.gap, self.clock, self.sleep = gap, clock, sleep
        self._last: dict[str, float] = {}
        self._locks: dict[str, threading.RLock] = {}
        self._lock = threading.Lock()

    def _host_lock(self, host: str) -> threading.RLock:
        with self._lock:
            return self._locks.setdefault(host, threading.RLock())

    def _pace(self, host: str) -> None:
        ready = self._last.get(host, float("-inf")) + self.gap
        now = self.clock()
        if ready > now:
            self.sleep(ready - now)
        self._last[host] = max(now, ready)

    def wait(self, url: str) -> None:
        host = urlsplit(url).netloc
        with self._host_lock(host):
            self._pace(host)

    @contextlib.contextmanager
    def hold(self, url: str):
        """The host for a series of requests made by someone else (the bridge keeps its own 1 s gap
        inside the series): waits the gap first, blocks other requests to the host meanwhile, and
        counts the end of the series as the last request."""
        host = urlsplit(url).netloc
        with self._host_lock(host):
            self._pace(host)
            try:
                yield
            finally:
                self._last[host] = self.clock()


@dataclass
class Probe:
    service: str
    ok: bool
    status: int
    ms: float
    detail: str
    body: dict | None = None


def get(url: str, headers: dict, timeout: float, pacer: Pacer | None = None) -> tuple[int, float, object, str]:
    """(status, milliseconds, parsed JSON or None, error). Status 0 when no HTTP answer came."""
    if pacer:
        pacer.wait(url)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "X-Spot-User": "monitor", **headers})
    start = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, raw, error = response.status, response.read(200_000), ""
    except urllib.error.HTTPError as exc:
        status, raw, error = exc.code, exc.read(200_000), f"HTTP {exc.code}"
    except Exception as exc:   # refused, reset, timed out, DNS
        return 0, (time.monotonic() - start) * 1000, None, f"{type(exc).__name__}: {exc}"[:200]
    try:
        body = json.loads(raw)
    except ValueError:
        body = None
    return status, (time.monotonic() - start) * 1000, body, error


def targets(s: MonitorSettings) -> list[tuple[str, str, dict]]:
    """(service, URL, headers). The NLP's `/health` is the one that reads the hub; the query API's
    `/health` is the database."""
    auth = {"Authorization": f"Bearer {s.token}"} if s.token else {}
    out = [("nlp", f"{s.nlp}/health", auth), ("chat", f"{s.chat}/health", {**auth, **({"X-API-Key": s.chat_key} if s.chat_key else {})}),
           ("tagsearch", f"{s.tagsearch}/health", auth), ("queryapi", f"{s.query}/health", auth)]
    if s.frontend:
        deep = bool(s.frontend_health_token)
        out.insert(0, ("frontend", f"{s.frontend}/api/health" + ("?deep=1" if deep else ""),
                       {"X-Health-Token": s.frontend_health_token} if deep else {}))
    return out


def part(body: dict | None, name: str) -> dict | None:
    checks = (body or {}).get("checks") if isinstance(body, dict) else None
    entry = checks.get(name) if isinstance(checks, dict) else None
    return entry if isinstance(entry, dict) else None


def probe_all(s: MonitorSettings, pacer: Pacer | None = None) -> list[Probe]:
    """One observation per service, plus two read from the answers: `database` (the query API's
    SELECT 1) and `llmhub` (the NLP's reach of the hub). A part the answer does not carry is not reported."""
    pacer = pacer or Pacer(s.min_gap)
    results: list[Probe] = []
    for service, url, headers in targets(s):
        status, ms, body, error = get(url, headers, s.timeout, pacer)
        ok = status == 200
        detail = error or ("" if ok else f"HTTP {status}")
        if body is not None and isinstance(body, dict) and not ok:
            bad = [f"{k}: {v.get('detail', '')}" for k, v in (body.get("checks") or {}).items()
                   if isinstance(v, dict) and not v.get("ok") and v.get("critical", True)]
            detail = "; ".join([detail] + bad)[:300]
        results.append(Probe(service, ok, status, round(ms, 1), detail, body if isinstance(body, dict) else None))
    by_name = {p.service: p for p in results}
    database = part(by_name["queryapi"].body, "database") if "queryapi" in by_name else None
    if database is not None:
        results.append(Probe("database", bool(database.get("ok")), 200 if database.get("ok") else 503,
                             float(database.get("latencyMs") or 0), str(database.get("detail", ""))))
    elif "queryapi" in by_name and not by_name["queryapi"].ok:
        results.append(Probe("database", False, 0, 0.0, "the query API did not answer, so the database is unknown"))
    hub = part(by_name["nlp"].body, "llmHub") if "nlp" in by_name else None
    if hub is not None:
        results.append(Probe("llmhub", bool(hub.get("ok")), 200 if hub.get("ok") else 503,
                             float(hub.get("latencyMs") or 0), str(hub.get("detail", ""))))
    elif "nlp" in by_name and not by_name["nlp"].ok:
        results.append(Probe("llmhub", False, 0, 0.0, "the NLP did not answer, so the hub is unknown"))
    return results


def stores_of(probes: list[Probe]) -> list[tuple[str, list[dict]]]:
    """(source, stores) for each answer that lists `stores` (the NLP and the frontend)."""
    return [(p.service, p.body["stores"]) for p in probes
            if p.body and isinstance(p.body.get("stores"), list) and p.body["stores"]]


def record(store: Store, probes: list[Probe], ts: float | None = None) -> None:
    ts = ts or time.time()
    for p in probes:
        store.add_check(ts, p.service, p.ok, p.status, p.ms, p.detail)
    for source, stores in stores_of(probes):
        store.add_stores(ts, source, stores)
