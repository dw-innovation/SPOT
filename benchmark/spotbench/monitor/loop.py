"""The monitor's loop: availability every few minutes, the canary every hour, the nightly offline run, the
dashboard rewritten after each, the alerts. The canary and the nightly run go in their own threads so a slow
one never delays the availability checks. When each was last done is read from the store, so a restart does
not repeat a canary (which costs hub calls)."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from ..config import REPO, BenchSettings
from . import alerts, canary as canary_mod, checks, dashboard, usage as usage_mod
from .config import MonitorSettings
from .store import Store


class Monitor:
    def __init__(self, s: MonitorSettings, bench: BenchSettings | None = None, log=None, clock=time.time):
        self.s, self.bench = s, bench or BenchSettings()
        self.log = log or (lambda text: print(f"[monitor] {text}", file=sys.stderr, flush=True))
        self.clock = clock
        self.store = Store(s.db_path, s.disk_limit_bytes())
        self.alerter = alerts.Alerter(s, self.store, clock)
        self.pacer = checks.Pacer(s.min_gap)
        self._busy: dict[str, threading.Thread] = {}
        self._started: dict[str, float] = {}   # in memory too: a round whose result failed to store still counts
        self._render_lock = threading.Lock()
        self._usage: tuple[float, dict | None] = (0.0, None)

    # -- one round of each ------------------------------------------------------------------
    def check(self) -> list[checks.Probe]:
        probes = checks.probe_all(self.s, self.pacer)
        checks.record(self.store, probes, self.clock())
        alerts.observe_probes(self.alerter, probes)
        found = [{"source": src, **st} for src, stores in checks.stores_of(probes) for st in stores]
        found.append({"source": "monitor", **self.store.status()})
        for key, label, bad, detail in alerts.store_findings(found, self.s.warn_at):
            self.alerter.observe(key, label, bad, detail, after=1)
        self.store.prune()
        self.render()
        return probes

    def canary(self) -> dict:
        summary, verdicts, rows = canary_mod.run_canary(self.s, log=self.log, pacer=self.pacer)
        self.store.add_canary(summary, verdicts)
        self.alerter.observe("canary", "the canary", not summary["ok"], summary["detail"] or "too few cases passed")
        last = self.s.folder / "canary-last.jsonl"
        last.parent.mkdir(parents=True, exist_ok=True)
        import json
        last.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        self.render()
        return summary

    def nightly(self, kind: str = "offline") -> dict:
        name = f"monitor-{kind}-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}"
        command = ["./bench", kind, "--name", name] + (["--no-stack"] if kind == "quick" else [])
        self.log(f"nightly {kind}: {' '.join(command)}")
        try:
            done = subprocess.run(command, cwd=REPO, capture_output=True, text=True, timeout=self.s.nightly_timeout)
            ok, detail = done.returncode == 0, ("" if done.returncode == 0 else (done.stderr or done.stdout)[-300:])
        except (OSError, subprocess.TimeoutExpired) as exc:
            ok, detail = False, f"{type(exc).__name__}: {exc}"[:300]
        folder = self.bench.run_dir(name)
        summary = ""
        for part in ("summary.md", "tables.md"):
            if (folder / part).exists():
                summary += (folder / part).read_text(encoding="utf-8") + "\n"
        self.store.add_bench(self.clock(), kind, name, ok, detail or f"written to {folder}", summary[:60000])
        self.render()
        return {"name": name, "ok": ok}

    def usage(self) -> dict | None:
        """The weekly counts of refusals, read at most every 5 minutes (counts only, usage.py)."""
        when, found = self._usage
        if self.clock() - when >= 300:
            found = usage_mod.fetch(self.s)
            self._usage = (self.clock(), found)
        return found

    def render(self) -> None:
        with self._render_lock:
            dashboard.write(self.s, self.store, self.clock(), self.usage())

    # -- when ---------------------------------------------------------------------------------
    def due(self) -> list[str]:
        now = self.clock()
        out = []
        last = self.store.last_ts("checks")
        if last is None or now - last >= self.s.check_interval:
            out.append("check")
        if self.s.canary:
            last = self._latest("canary", self.store.last_ts("canary_runs"))
            if last is None or now - last >= self.s.canary_interval:
                out.append("canary")
        for kind, on in (("offline", self.s.nightly_offline), ("quick", self.s.nightly_quick)):
            if not on:
                continue
            utc = datetime.fromtimestamp(now, timezone.utc)
            last = self._latest(kind, self.store.last_ts("bench_runs", "kind=?", (kind,)))
            ran_today = last is not None and datetime.fromtimestamp(last, timezone.utc).date() == utc.date()
            if utc.hour >= self.s.nightly_hour and not ran_today:
                out.append(kind)
        return out

    def tick(self) -> list[str]:
        """Starts what is due; the canary and the nightly runs in threads (one of each at a time)."""
        started = []
        for what in self.due():
            if what == "check":
                self._guard("check", self.check)
            else:
                thread = self._busy.get(what)
                if thread and thread.is_alive():
                    continue
                self._started[what] = self.clock()
                target = self.canary if what == "canary" else (lambda w=what: self.nightly(w))
                thread = threading.Thread(target=self._guard, args=(what, target), daemon=True, name=what)
                self._busy[what] = thread
                thread.start()
            started.append(what)
        return started

    def _latest(self, what: str, stored: float | None) -> float | None:
        mem = self._started.get(what)
        return stored if mem is None else max(mem, stored or mem)

    def _guard(self, what: str, fn) -> None:
        try:
            fn()
        except Exception as exc:   # the monitor never dies of one bad round
            self.log(f"{what} failed: {type(exc).__name__}: {exc}")

    def run_forever(self, step: float = 5.0) -> None:
        self.log(f"watching nlp {self.s.nlp}, chat {self.s.chat}, tag search {self.s.tagsearch}, query API {self.s.query}"
                 + (f", frontend {self.s.frontend}" if self.s.frontend else "") + f"; results in {self.s.folder}")
        while True:
            self.tick()
            time.sleep(step)
