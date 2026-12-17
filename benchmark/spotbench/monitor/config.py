"""The monitor's settings: defaults, then `monitor.env` (KEY=value lines; `--env FILE`), then the
environment. Every value has a default except the addresses of the services and the token."""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from ..config import REPO, BenchSettings

DEFAULT_ENV_FILE = REPO / "monitor.env"
DIR = Path(__file__).resolve().parent
CANARY_FILE = DIR / "canary.jsonl"
CANARY_GEOCODE = DIR / "geocode"


def read_env_file(path: Path | None) -> dict[str, str]:
    values: dict[str, str] = {}
    if path is None or not Path(path).exists():
        return values
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def parse_limit(text: str, total: int) -> int:
    """`5%` of the disk, or `500MB` / `2GB` / a number of bytes. Raises ValueError for anything else."""
    text = text.strip()
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(%|b|kb|mb|gb|tb)?", text, re.I)
    if not match or float(match.group(1)) <= 0:
        raise ValueError(f"not a limit: {text!r} (a share like 5%, or a size like 500MB)")
    number, unit = float(match.group(1)), (match.group(2) or "b").lower()
    if unit == "%":
        return int(total * number / 100)
    return int(number * {"b": 1, "kb": 1e3, "mb": 1e6, "gb": 1e9, "tb": 1e12}[unit])


def truthy(text: str | None, default: bool) -> bool:
    if text is None or text == "":
        return default
    return text.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class MonitorSettings:
    # what is watched (the local stack's ports by default; the demo or production in another file)
    nlp: str = "http://127.0.0.1:5812"
    chat: str = "http://127.0.0.1:5813"
    tagsearch: str = "http://127.0.0.1:5810"
    query: str = "http://127.0.0.1:5811"
    frontend: str = ""                      # the frontend's base URL (its /api/health); empty: not watched
    frontend_health_token: str = ""         # the frontend's optional HEALTH_TOKEN
    token: str = ""                         # the read-only token (scope monitor), minted with service_auth.py
    chat_key: str = ""                      # only when the watched chat API still asks for its X-API-Key
    # when
    check_interval: int = 300
    canary_interval: int = 3600
    canary: bool = True
    canary_min_f1: float = 0.8              # a case passes with this F1 against its expected ids
    canary_min_pass: float = 0.6            # the canary is green with at least this share of its case runs passing
    canary_hop_timeout: float = 60.0
    nightly_hour: int = 3                   # UTC
    nightly_offline: bool = True
    nightly_quick: bool = False             # off: it costs hub calls
    nightly_timeout: int = 7200
    # what one canary case costs at the hub's list prices (measured in session 23b: GPT-oss-120b at 0.15 / 0.60 USD
    # per million tokens; the one-shot path makes 1 call of 5.4k tokens in, the chat path 2 calls of 10k in)
    cost_oneshot_usd: float = 0.00097
    cost_chat_usd: float = 0.00313
    # limits
    timeout: float = 10.0                   # per request
    min_gap: float = 1.0                    # seconds between two requests to one service
    warn_at: float = 0.7                    # a store's share of its limit that raises a warning
    disk_limit: str = "5%"                  # of this monitor's own store
    # alerts: off until a target is set
    alert_webhook: str = ""
    alert_after: int = 2                    # consecutive bad observations before a service turns red
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_to: str = ""
    # dashboard
    dashboard_user: str = "spot"
    dashboard_password: str = ""            # unset: the dashboard stays closed
    dashboard_bind: str = "127.0.0.1"
    dashboard_port: int = 8088
    analytics_url: str = ""                 # where the Analytics tab is (a path such as /analytics/ or a URL); empty: no tab
    mongo_uri: str = ""                     # the frontend's database, read for weekly counts only (usage.py); empty: off
    mongo_db: str = ""
    node: str = "docker"                    # "docker" or a node binary (22+), for the canary's chat path
    frontend_checkout: str = ""             # the frontend's source, for the canary's chat path (its own conversion code)
    folder: Path = None
    env: dict = field(default_factory=dict, repr=False)

    @property
    def db_path(self) -> Path:
        return self.folder / "monitor.sqlite"

    @property
    def dashboard_dir(self) -> Path:
        return self.folder / "dashboard"

    def disk_limit_bytes(self) -> int:
        self.folder.mkdir(parents=True, exist_ok=True)
        return parse_limit(self.disk_limit, shutil.disk_usage(self.folder).total)

    def canary_cost(self, cases: int = 5) -> dict:
        """The hub cost of the canary as configured: per run, per day and per month (30 days), in USD."""
        per_run = cases * (self.cost_oneshot_usd + self.cost_chat_usd)
        runs_per_day = 86400 / self.canary_interval if self.canary else 0
        return {"run": per_run, "day": per_run * runs_per_day, "month": per_run * runs_per_day * 30}

    @property
    def alerts_on(self) -> bool:
        return bool(self.alert_webhook or (self.smtp_host and self.smtp_to))


def load(env_file: Path | None = None, environ: dict | None = None, bench: BenchSettings | None = None) -> MonitorSettings:
    bench = bench or BenchSettings()
    env = {**read_env_file(env_file if env_file is not None else DEFAULT_ENV_FILE), **(os.environ if environ is None else environ)}
    g = lambda key, default="": env.get(f"MONITOR_{key}", default)  # noqa: E731
    s = MonitorSettings()
    s.nlp = g("NLP_URL", s.nlp).rstrip("/")
    s.chat = g("CHAT_URL", s.chat).rstrip("/")
    s.tagsearch = g("TAGSEARCH_URL", s.tagsearch).rstrip("/")
    s.query = g("QUERY_URL", s.query).rstrip("/")
    s.frontend = g("FRONTEND_URL", s.frontend).rstrip("/")
    s.frontend_health_token = g("FRONTEND_HEALTH_TOKEN")
    s.token = g("TOKEN")
    s.chat_key = g("CHAT_KEY")
    s.check_interval = int(g("CHECK_INTERVAL", s.check_interval))
    s.canary_interval = int(g("CANARY_INTERVAL", s.canary_interval))
    s.canary = truthy(g("CANARY"), s.canary)
    s.canary_min_f1 = float(g("CANARY_MIN_F1", s.canary_min_f1))
    s.canary_min_pass = float(g("CANARY_MIN_PASS", s.canary_min_pass))
    s.canary_hop_timeout = float(g("CANARY_HOP_TIMEOUT", s.canary_hop_timeout))
    s.nightly_hour = int(g("NIGHTLY_HOUR", s.nightly_hour))
    s.nightly_offline = truthy(g("NIGHTLY_OFFLINE"), s.nightly_offline)
    s.nightly_quick = truthy(g("NIGHTLY_QUICK"), s.nightly_quick)
    s.nightly_timeout = int(g("NIGHTLY_TIMEOUT", s.nightly_timeout))
    s.cost_oneshot_usd = float(g("COST_ONESHOT_USD", s.cost_oneshot_usd))
    s.cost_chat_usd = float(g("COST_CHAT_USD", s.cost_chat_usd))
    s.timeout = float(g("TIMEOUT", s.timeout))
    s.min_gap = float(g("MIN_GAP", s.min_gap))
    s.warn_at = float(g("WARN_AT", s.warn_at))
    s.disk_limit = g("DISK_LIMIT", s.disk_limit)
    s.alert_webhook = g("ALERT_WEBHOOK")
    s.alert_after = max(1, int(g("ALERT_AFTER", s.alert_after)))
    s.smtp_host, s.smtp_user, s.smtp_password = g("SMTP_HOST"), g("SMTP_USER"), g("SMTP_PASSWORD")
    s.smtp_port = int(g("SMTP_PORT", s.smtp_port))
    s.smtp_from, s.smtp_to = g("SMTP_FROM"), g("SMTP_TO")
    s.dashboard_user = g("DASHBOARD_USER", s.dashboard_user)
    s.dashboard_password = g("DASHBOARD_PASSWORD")
    s.dashboard_bind = g("DASHBOARD_BIND", s.dashboard_bind)
    s.dashboard_port = int(g("DASHBOARD_PORT", s.dashboard_port))
    s.analytics_url = g("ANALYTICS_URL", s.analytics_url)
    s.mongo_uri, s.mongo_db = g("MONGO_URI"), g("MONGO_DB")
    s.node = g("NODE", s.node)
    s.frontend_checkout = g("FRONTEND_CHECKOUT")
    s.folder = Path(g("FOLDER") or bench.work / "monitor")
    s.env = {k: v for k, v in env.items() if k.startswith("MONITOR_")}
    return s
