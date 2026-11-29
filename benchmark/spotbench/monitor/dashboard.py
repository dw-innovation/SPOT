"""The dashboard: one static HTML file, regenerated after each check. Services (green or red, the last
response time, uptime over 24 h and 7 days), the stores' disk use (size, limit, share, the 7-day trend, the
days left), the canary (per case and path, with trends of success, F1 and latency), the latest benchmark
summary (embedded, with the detail tables) and the last alerts. No script; it refreshes itself every minute."""

from __future__ import annotations

import html
import statistics
import time
from datetime import datetime, timezone

from . import canary as canary_mod
from .config import MonitorSettings
from .store import Store

DAY = 86400.0

CSS = """
:root{--bg:#fafafa;--fg:#1a1a1a;--mut:#666;--card:#fff;--line:#ddd;--ok:#1a7f37;--bad:#c62828;--warn:#b26a00;--okbg:#e6f4ea;--badbg:#fdecea;--warnbg:#fff4e0;--line2:#2f6fbb}
@media (prefers-color-scheme:dark){:root{--bg:#121212;--fg:#e8e8e8;--mut:#9a9a9a;--card:#1c1c1c;--line:#333;--ok:#5ac17a;--bad:#ff7b72;--warn:#e3a008;--okbg:#12281a;--badbg:#341a1a;--warnbg:#33290f;--line2:#6aa6f0}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.45 system-ui,sans-serif}
main{max-width:1000px;margin:0 auto;padding:16px}h1{font-size:1.4rem;margin:.2rem 0}h2{font-size:1.1rem;margin:1.6rem 0 .4rem}
.banner{padding:.6rem .9rem;border-radius:8px;font-weight:600;margin:.6rem 0}.banner.ok{background:var(--okbg);color:var(--ok)}.banner.bad{background:var(--badbg);color:var(--bad)}.banner.warn{background:var(--warnbg);color:var(--warn)}
table{border-collapse:collapse;width:100%;background:var(--card);border:1px solid var(--line);border-radius:8px;display:block;overflow-x:auto}
th,td{padding:.35rem .6rem;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap}th{color:var(--mut);font-weight:600;font-size:.85rem}
.ok{color:var(--ok);font-weight:600}.bad{color:var(--bad);font-weight:600}.warn{color:var(--warn);font-weight:600}.mut{color:var(--mut)}
svg{vertical-align:middle}.bar{display:inline-block;width:90px;height:8px;background:var(--line);border-radius:4px;overflow:hidden}.bar i{display:block;height:100%}
nav{display:flex;gap:.3rem;margin:.2rem 0 .8rem;border-bottom:1px solid var(--line)}nav a,nav span{padding:.35rem .9rem;border:1px solid var(--line);border-bottom:none;border-radius:8px 8px 0 0;text-decoration:none;color:var(--fg)}nav span{background:var(--card);font-weight:600}nav a{color:var(--line2)}a{color:var(--line2)}
pre{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:.7rem;overflow-x:auto;font-size:.82rem}small{color:var(--mut)}
"""


def esc(x) -> str:
    return html.escape(str(x if x is not None else ""))


def spark(values: list[float | None], width: int = 120, height: int = 26, lo: float | None = None, hi: float | None = None) -> str:
    pts = [v for v in values if v is not None]
    if len(pts) < 2:
        return '<span class="mut">no trend yet</span>'
    lo = min(pts) if lo is None else lo
    hi = max(pts) if hi is None else hi
    span = (hi - lo) or 1.0
    step = width / (len(values) - 1)
    coords = " ".join(f"{i * step:.1f},{height - 2 - (v - lo) / span * (height - 4):.1f}" for i, v in enumerate(values) if v is not None)
    return (f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="trend">'
            f'<polyline points="{coords}" fill="none" stroke="var(--line2)" stroke-width="1.5"/></svg>')


def human(n: float | None) -> str:
    if n is None:
        return "-"
    for unit in ("B", "kB", "MB", "GB", "TB"):
        if abs(n) < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return "-"


def pct(x: float | None, digits: int = 1) -> str:
    return "-" if x is None else f"{100 * x:.{digits}f}%"


def bucket(series: list[dict], now: float, hours: int, buckets: int, key) -> list[float | None]:
    """Averages `key(row)` over equal time buckets of the last `hours`."""
    span = hours * 3600 / buckets
    sums = [[] for _ in range(buckets)]
    for row in series:
        i = int((row["ts"] - (now - hours * 3600)) / span)
        if 0 <= i < buckets and key(row) is not None:
            sums[i].append(key(row))
    return [sum(v) / len(v) if v else None for v in sums]


def days_left(series: list[dict], limit: int | None, now: float) -> float | None:
    """At the rate of the last 7 days (a straight line through the first and last point's trend by least
    squares); None when the store is not growing or has no limit."""
    pts = [(r["ts"], r["size"]) for r in series if r["size"] is not None]
    if not limit or len(pts) < 3 or pts[-1][0] - pts[0][0] < 3600:
        return None
    n = len(pts)
    mx, my = sum(t for t, _ in pts) / n, sum(s for _, s in pts) / n
    denom = sum((t - mx) ** 2 for t, _ in pts)
    slope = sum((t - mx) * (s - my) for t, s in pts) / denom if denom else 0.0   # bytes per second
    if slope <= 0:
        return None
    return max(0.0, (limit - pts[-1][1]) / slope / DAY)


def nav(s: MonitorSettings) -> str:
    """The two tabs: this page is Status; Analytics is another process (the link is MONITOR_ANALYTICS_URL)."""
    if not s.analytics_url:
        return ""
    return f'<nav aria-label="SPOT status and analytics"><span aria-current="page">Status</span><a href="{esc(s.analytics_url)}">Analytics</a></nav>'


def errors_link(s: MonitorSettings, ts: float) -> str:
    """From a moment to the Analytics tab's errors of that day (its date range is in the address)."""
    if not s.analytics_url:
        return ""
    day = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")
    sep = "&" if "?" in s.analytics_url else "?"
    return f' <a href="{esc(f"{s.analytics_url}{sep}startDate={day}&endDate={day}#errors")}">errors of that day</a>'


def usage_section(usage: dict | None) -> str:
    """Refusal categories per week, and the self-harm flags per week and rule (decisions P4 and Q3; counts only)."""
    out = ["<h2>Refused messages per week</h2>"]
    if usage is None:
        return "".join(out) + "<p class=mut>Off (no database is set for the weekly counts).</p>"
    if "error" in usage:
        return "".join(out) + f'<p class="warn">The counts could not be read: {esc(usage["error"])}</p>'
    weeks = usage["weeks"]
    head = "".join(f"<th>{esc(w)}</th>" for w in weeks)
    for title, rows, note in (
        ("By category", usage["refusals"], "A refusal is a message the chat declined, by its category."),
        ("Flagged as self-harm, by rule", usage["rules"], "A spike in one rule means over-flagging: look at its trigger words in the Analytics tab's records."),
    ):
        out.append(f"<h3>{title}</h3><small>{note} Counts only, no text. Alerts are off.</small>")
        if not rows:
            out.append("<p class=mut>None in these weeks.</p>")
            continue
        out.append(f"<table><tr><th>{'Category' if title == 'By category' else 'Rule'}</th>{head}</tr>")
        for name, counts in rows.items():
            out.append(f"<tr><td>{esc(name)}</td>" + "".join(f"<td>{c}</td>" for c in counts) + "</tr>")
        out.append("</table>")
    return "".join(out)


def render(s: MonitorSettings, store: Store, now: float | None = None, usage: dict | None = None) -> str:
    now = now or time.time()
    services = store.services()
    states = {r["key"]: r for r in store.rows("select * from state")}
    red = [k for k, v in states.items() if v["state"] == "red" and k.startswith(("service:", "canary"))]
    stores = store.latest_stores() + [dict(store.status(), source="monitor", store="results", size=store.used_bytes(),
                                         lim=store.limit_bytes, share=store.status()["shareUsed"], records=store.record_count(), ts=now)]
    warned = [r for r in stores if r.get("share") is not None and r["share"] >= s.warn_at]
    banner = ("bad", f"Red: {', '.join(k.split(':', 1)[1] for k in red)}") if red else (
        ("warn", f"Warning: {', '.join(r['source'] + '/' + r['store'] for r in warned)} near the disk limit") if warned
        else ("ok", "All services and the canary are green" if services else "No check has run yet"))
    out = [f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
           f'<meta http-equiv="refresh" content="60"><title>SPOT status</title><style>{CSS}</style></head><body><main>',
           f'<h1>SPOT status</h1>{nav(s)}<small>Updated {datetime.fromtimestamp(now, timezone.utc):%Y-%m-%d %H:%M:%S} UTC; '
           f'alerts {"on" if s.alerts_on else "off"}; checks every {s.check_interval // 60} min, canary every {s.canary_interval // 60} min</small>',
           f'<div class="banner {banner[0]}">{esc(banner[1])}</div>']
    # services
    out.append("<h2>Services</h2><table><tr><th>Service</th><th>Now</th><th>HTTP</th><th>Response</th><th>Uptime 24 h</th><th>Uptime 7 days</th><th>Last 24 h</th><th>Note</th></tr>")
    for name in services:
        last = store.latest_check(name)
        day = store.series(name, now - DAY)
        up = last["ok"]
        out.append(f'<tr><td>{esc(name)}</td><td class="{"ok" if up else "bad"}">{"up" if up else "DOWN"}</td><td>{last["status"] or "-"}</td>'
                   f'<td>{last["ms"]:.0f} ms</td><td>{pct(store.uptime(name, now - DAY))}</td><td>{pct(store.uptime(name, now - 7 * DAY))}</td>'
                   f'<td>{spark(bucket(day, now, 24, 24, lambda r: r["ms"] if r["ok"] else None))}</td><td class="mut">{esc(last["detail"])}</td></tr>')
    out.append("</table>")
    # stores
    out.append("<h2>Disk use of the stores</h2><small>Warning at "
               f"{100 * s.warn_at:.0f}% of a store's limit. Read from the services' health endpoints.</small>"
               "<table><tr><th>Store</th><th>Size</th><th>Limit</th><th>Used</th><th>Records</th><th>7 days</th><th>Days left</th></tr>")
    for r in stores:
        share = r.get("share")
        series = store.store_series(r["source"], r["store"], now - 7 * DAY) if r["source"] != "monitor" else []
        left = days_left(series, r.get("lim"), now)
        cls = "mut" if share is None else "bad" if share >= 1 else "warn" if share >= s.warn_at else "ok"
        used = "no limit" if share is None else f'{pct(share)}{" (warning)" if share >= s.warn_at else ""}'
        bar = "" if share is None else f'<span class="bar"><i style="width:{min(100, 100 * share):.0f}%;background:var(--{"bad" if cls == "bad" else "warn" if cls == "warn" else "ok"})"></i></span> '
        out.append(f'<tr><td>{esc(r["source"])}/{esc(r["store"])}</td><td>{human(r.get("size"))}</td><td>{human(r.get("lim"))}</td>'
                   f'<td class="{cls}">{bar}{used}</td><td>{r.get("records") if r.get("records") is not None else "-"}</td>'
                   f'<td>{spark([x["size"] for x in series][-60:])}</td><td>{"-" if left is None else f"{left:.0f}"}</td></tr>')
    out.append("</table>")
    # canary
    run, cases = store.latest_canary()
    out.append("<h2>Canary</h2>")
    if not run:
        out.append("<p class=mut>No canary run yet.</p>")
    else:
        when = datetime.fromtimestamp(run["ts"], timezone.utc)
        out.append(f'<p>Last run {when:%Y-%m-%d %H:%M} UTC: <span class="{"ok" if run["ok"] else "bad"}">{run["passed"]} of {run["total"]} passed</span>, '
                   f'mean F1 {run["f1"] if run["f1"] is not None else "-"}, {run["seconds"]:.0f} s.</p>')
        cost = s.canary_cost(len({c["case_id"] for c in cases}) or 1)
        out.append(f'<p class=mut>Hub cost as configured (list prices): about ${cost["run"]:.3f} per run, ${cost["day"]:.2f} per day, ${cost["month"]:.2f} per month.</p>')
        out.append("<table><tr><th>Case</th><th>Path</th><th>Result</th><th>F1</th><th>Features</th><th>Time</th><th>Failed at</th><th>Note</th></tr>")
        weak = canary_mod.weak_cases()
        for c in cases:
            w = c["case_id"] in weak and not c["ok"]
            out.append(f'<tr><td>{esc(c["case_id"])}{" <small class=mut>(known weak, not counted)</small>" if c["case_id"] in weak else ""}</td><td>{esc(c["path"])}</td>'
                       f'<td class="{"ok" if c["ok"] else ("mut" if w else "bad")}">{"pass" if c["ok"] else ("weak" if w else "FAIL")}</td>'
                       f'<td>{"-" if c["f1"] is None else c["f1"]}</td><td>{c["returned"] if c["returned"] is not None else "-"}</td><td>{(c["seconds"] or 0):.1f} s</td>'
                       f'<td>{esc(c["failed_hop"] or "")}</td><td class="mut">{esc(c["error"])}</td></tr>')
        out.append("</table>")
        runs = store.canary_runs(now - 7 * DAY)[-60:]
        hist = store.case_history(now - 7 * DAY)
        by_run: dict[float, list[float]] = {}
        for h in hist:
            by_run.setdefault(h["ts"], []).append(h["seconds"] or 0)
        out.append("<table><tr><th>Trend, last 7 days</th><th>Success</th><th>Mean F1</th><th>Median time</th></tr><tr><td class=mut>one point per run</td>"
                   f'<td>{spark([r["passed"] / r["total"] if r["total"] else None for r in runs], lo=0, hi=1)}</td>'
                   f'<td>{spark([r["f1"] for r in runs], lo=0, hi=1)}</td>'
                   f'<td>{spark([statistics.median(by_run[r["ts"]]) if r["ts"] in by_run else None for r in runs])}</td></tr></table>')
    out.append(usage_section(usage))
    # benchmark
    out.append("<h2>Benchmark</h2>")
    for kind, title in (("offline", "Nightly offline"), ("quick", "Quick")):
        b = store.latest_bench(kind)
        if not b:
            out.append(f"<p class=mut>{title}: not run yet{' (off)' if kind == 'quick' and not s.nightly_quick else ''}.</p>")
            continue
        when = datetime.fromtimestamp(b["ts"], timezone.utc)
        out.append(f'<p>{title}: <span class="{"ok" if b["ok"] else "bad"}">{"ok" if b["ok"] else "failed"}</span> {when:%Y-%m-%d %H:%M} UTC, {esc(b["name"])}. '
                   f'<span class=mut>{esc(b["detail"])}</span></p>')
        if b["summary"]:
            out.append(f"<details><summary>Summary and detail tables</summary><pre>{esc(b['summary'])}</pre></details>")
    # alerts
    out.append("<h2>Latest alerts</h2>")
    events = store.recent_events(15)
    if not events:
        out.append("<p class=mut>None yet.</p>")
    else:
        out.append("<table><tr><th>When (UTC)</th><th>State</th><th>Message</th><th>Sent</th></tr>")
        for e in events:
            out.append(f'<tr><td>{datetime.fromtimestamp(e["ts"], timezone.utc):%Y-%m-%d %H:%M}</td><td class="{"bad" if e["state"] == "red" else "ok"}">{esc(e["state"])}</td>'
                       f'<td>{esc(e["text"])}{errors_link(s, e["ts"]) if e["state"] == "red" else ""}</td><td class=mut>{esc(e["delivered"])}</td></tr>')
        out.append("</table>")
    out.append("</main></body></html>")
    return "".join(out)


def write(s: MonitorSettings, store: Store, now: float | None = None, usage: dict | None = None) -> str:
    s.dashboard_dir.mkdir(parents=True, exist_ok=True)
    path = s.dashboard_dir / "index.html"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(render(s, store, now, usage), encoding="utf-8")
    tmp.replace(path)
    return str(path)
