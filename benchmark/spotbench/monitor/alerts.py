"""Alerts: a message when something turns red and when it turns green again. Off until a target is set
(`MONITOR_ALERT_WEBHOOK`, or the SMTP settings). A thing turns red after `alert_after` bad observations in
a row (so one dropped request is no alert) and green after one good one. The message names the thing and
the reason; it never holds a user's text (the monitor sees none)."""

from __future__ import annotations

import json
import smtplib
import time
import urllib.request
from email.message import EmailMessage

from .config import MonitorSettings
from .store import Store

DERIVED = "did not answer, so"


class Alerter:
    def __init__(self, settings: MonitorSettings, store: Store, clock=time.time):
        self.s, self.store, self.clock = settings, store, clock

    def observe(self, key: str, label: str, bad: bool, detail: str = "", after: int | None = None) -> str | None:
        """Updates the colour of `key`; returns "red" or "green" on a change, else None."""
        after = after or self.s.alert_after
        now = self.clock()
        row = self.store.get_state(key)
        state, since, fails = (row["state"], row["since"], row["fails"]) if row else ("green", now, 0)
        change = None
        if bad:
            fails += 1
            if state == "green" and fails >= after:
                state, since, change = "red", now, "red"
        else:
            fails = 0
            if state == "red":
                state, since, change = "green", now, "green"
        self.store.set_state(key, state, since, fails, detail if bad else "")
        if change:
            self.notify(key, label, change, detail, since)
        return change

    def notify(self, key: str, label: str, state: str, detail: str, since: float) -> None:
        text = f"SPOT monitor: {label} is {'RED' if state == 'red' else 'green again'}" + (f" ({detail})" if detail and state == "red" else "")
        delivered = "off"
        if self.s.alerts_on:
            delivered = ", ".join(filter(None, [self._webhook(key, state, text), self._email(text)])) or "off"
        self.store.add_event(self.clock(), key, state, text, delivered)

    def _webhook(self, key: str, state: str, text: str) -> str:
        if not self.s.alert_webhook:
            return ""
        body = json.dumps({"text": text, "key": key, "state": state}).encode()
        request = urllib.request.Request(self.s.alert_webhook, data=body, method="POST",
                                         headers={"Content-Type": "application/json", "User-Agent": "spot-monitor/0.1"})
        try:
            with urllib.request.urlopen(request, timeout=self.s.timeout) as response:
                return f"webhook {response.status}"
        except Exception as exc:   # an alert that cannot be sent is logged in the events, never raised
            return f"webhook failed: {type(exc).__name__}"

    def _email(self, text: str) -> str:
        if not (self.s.smtp_host and self.s.smtp_to):
            return ""
        message = EmailMessage()
        message["Subject"], message["From"], message["To"] = text[:120], self.s.smtp_from or self.s.smtp_user, self.s.smtp_to
        message.set_content(text)
        try:
            with smtplib.SMTP(self.s.smtp_host, self.s.smtp_port, timeout=self.s.timeout) as smtp:
                if self.s.smtp_user:
                    smtp.starttls()
                    smtp.login(self.s.smtp_user, self.s.smtp_password)
                smtp.send_message(message)
            return "email sent"
        except Exception as exc:
            return f"email failed: {type(exc).__name__}"


def store_findings(stores: list[dict], warn_at: float) -> list[tuple[str, str, bool, str]]:
    """(key, label, bad, detail) per store: bad at or over `warn_at` of its limit; a store without a limit is
    never bad (and says so in the dashboard)."""
    out = []
    for s in stores:
        share = s.get("shareUsed")
        name = f"{s['source']}/{s['store']}"
        bad = share is not None and share >= warn_at
        out.append((f"store:{name}", f"the store {name}", bad,
                    f"{100 * (share or 0):.0f}% of its limit used, the warning is at {100 * warn_at:.0f}%"))
    return out


def observe_probes(alerter: Alerter, probes) -> None:
    for p in probes:
        if DERIVED in p.detail:
            continue
        alerter.observe(f"service:{p.service}", f"the service {p.service}", not p.ok, p.detail)
