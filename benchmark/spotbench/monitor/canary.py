"""The canary: a few fixed, invented, non-personal sentences through both paths (one-shot: NLP, validate,
geocode, run; chat: chat, the frontend's own conversion, validate, geocode, run), each checked against the
OSM ids it must find. It runs the harness's own hops (`e2e.runner`), with three differences: every request
carries the read-only monitor token and `X-Spot-User: monitor` (the NLP records the call as `monitor`, which
the analytics leave out), requests to one service are paced, and the geocoding comes from a recorded cache
shipped with the monitor (no call to Nominatim).

A case file line: {"id", "sentence", "areas": [...], "expect": {"ids": [...]}} or
{"expect": {"min_count": n, "tags": [["amenity", "cinema"]]}} where the ids are not known. A case with
"known_weak": "<why>" is a weakness the pipeline is known to have (it stays in the canary so the page shows
whether it is still there): its result is shown and stored, but it does not count towards the run's verdict."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone

from e2e import net
from e2e.cases import load_cases
from e2e.config import Settings
from e2e.frontend import BridgeError, FrontendBridge
from e2e.geocode import GeocodeCache
from e2e.hops import LiveHops, HopResult, _error_text, features_summary
from e2e.runner import PATHS, run_case

from .checks import Pacer
from .config import CANARY_FILE, CANARY_GEOCODE, MonitorSettings


def harness_settings(s: MonitorSettings) -> Settings:
    out = Settings(nlp=s.nlp, chat=s.chat, tagsearch=s.tagsearch, query=s.query, hop_timeout=s.canary_hop_timeout,
                   node=s.node)
    if s.frontend_checkout:
        from pathlib import Path
        out.frontend = Path(s.frontend_checkout)
    return out


class MonitorHops(LiveHops):
    """The harness's hops with the monitor's identity and pacing."""

    def __init__(self, settings: Settings, bridge, geocoder, token: str, chat_key: str = "", pacer: Pacer | None = None):
        super().__init__(settings, bridge, geocoder)
        self.monitor_token, self.chat_key, self.pacer = token, chat_key, pacer or Pacer(1.0)

    def _auth(self, request_id: str) -> dict:
        # without a token no Authorization header at all (not "Bearer "): a service that needs one says 401
        # and the canary shows that, instead of an unlabelled call going through a service with auth off
        token = {"Authorization": f"Bearer {self.monitor_token}"} if self.monitor_token else {}
        return {"X-Request-ID": request_id, **token, "X-Spot-User": "monitor"}

    def _bridge(self, op: str, request_id: str, **payload) -> HopResult:
        # the frontend code's tag lookups come from the bridge process: the host is held for the op, so
        # the checks and this canary share the one request per second to the tag search
        with self.pacer.hold(self.settings.tagsearch):
            return super()._bridge(op, request_id, **payload)

    def _call(self, method: str, url: str, body, headers: dict) -> net.Response:
        self.pacer.wait(url)
        return net.call(method, url, body, headers, timeout=self.settings.hop_timeout, auth=False)

    def nlp_body(self, sentence: str, request_id: str) -> dict:
        return {"sentence": sentence, "model": self.settings.nlp_model, "environment": self.settings.nlp_environment,
                "username": "monitor"}

    def nlp(self, sentence: str, request_id: str) -> HopResult:
        response = self._call("POST", f"{self.settings.nlp}/transform-sentence-to-imr",
                              self.nlp_body(sentence, request_id), self._auth(request_id))
        imr = response.body.get("imr") if isinstance(response.body, dict) else None
        ok = response.ok and isinstance(imr, dict) and bool(imr)
        return HopResult(ok, response.status, response.body, response.seconds,
                         _error_text(response) or (None if ok else "no IMR in the answer"))

    def chat(self, message: str, query, history: list, request_id: str) -> HopResult:
        headers = {**self._auth(request_id), **({"X-API-Key": self.chat_key} if self.chat_key else {})}
        response = self._call("POST", f"{self.settings.chat}/chat",
                              {"message": message, "query": query, "history": history}, headers)
        ok = response.ok and isinstance(response.body, dict) and isinstance(response.body.get("query"), dict)
        return HopResult(ok, response.status, response.body, response.seconds,
                         _error_text(response) or (None if ok else "no query in the answer"))

    def validate(self, spot_query: dict, request_id: str) -> HopResult:
        response = self._call("POST", f"{self.settings.query}/validate-spot-query", spot_query, self._auth(request_id))
        return HopResult(response.ok, response.status, response.body, response.seconds, _error_text(response))

    def run(self, spot_query: dict, request_id: str) -> HopResult:
        response = self._call("POST", f"{self.settings.query}/run-spot-query", spot_query, self._auth(request_id))
        summary = features_summary(response.body) if response.ok else response.body
        return HopResult(response.ok, response.status, summary, response.seconds, _error_text(response))


def evaluate(case, row: dict, min_f1: float) -> dict:
    """One case run's verdict: ok, status, F1 / precision / recall against the expected ids."""
    expect = case.info.get("expect") or {}
    result = ((row.get("final") or {}).get("result")) or {}
    features = result.get("features") or []
    returned = {i for f in features for i in f.get("osm_ids") or []}
    out = {"case_id": case.id, "path": row["path"], "status": row["status"], "seconds": row["seconds"],
           "failed_hop": row.get("failed_hop"), "error": row.get("error"), "returned": len(returned),
           "f1": None, "precision": None, "recall": None, "ok": False, "weak": bool(case.info.get("known_weak"))}
    if row["status"] != "ok":
        return out
    ids = set(expect.get("ids") or [])
    if ids:
        hits = len(returned & ids)
        precision = hits / len(returned) if returned else 0.0
        recall = hits / len(ids)
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        out.update(f1=round(f1, 3), precision=round(precision, 3), recall=round(recall, 3), ok=f1 >= min_f1)
        if not out["ok"]:
            out["error"] = f"F1 {f1:.2f} against {len(ids)} expected ids ({len(returned)} returned)"
        return out
    count_ok = len(returned) >= int(expect.get("min_count", 1))
    query_text = json.dumps((row.get("final") or {}).get("query") or {}, ensure_ascii=False)
    tags_ok = all(k in query_text and v in query_text for k, v in expect.get("tags") or [])
    out["ok"] = count_ok and tags_ok
    if not out["ok"]:
        out["error"] = f"{len(returned)} features returned, at least {expect.get('min_count', 1)} expected" if not count_ok \
            else "the expected tags are not in the query"
    return out


def weak_cases(cases_file=CANARY_FILE) -> set[str]:
    """The ids of the cases marked "known_weak" (the dashboard marks their rows)."""
    try:
        return {c.id for c in load_cases(cases_file) if c.info.get("known_weak")}
    except (OSError, ValueError):
        return set()


def run_canary(s: MonitorSettings, paths=PATHS, cases_file=CANARY_FILE, hops=None, log=print,
               pacer: Pacer | None = None) -> tuple[dict, list[dict], list[dict]]:
    """(run summary, per case and path verdicts, harness rows). `hops` is given by tests; `pacer` is the
    monitor's one pace for everything it sends (the checks use the same), else a new one."""
    cases = load_cases(cases_file)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    started = time.monotonic()
    bridge = None
    if hops is None:
        settings = harness_settings(s)
        if "chat" in paths:
            # the bridge's environment only, never this process's: the nightly run is a child of it
            extra = {"BRIDGE_AUTHORIZATION": f"Bearer {s.token}", "BRIDGE_MIN_GAP_MS": str(int(s.min_gap * 1000)),
                     "SERVICE_TOKEN_SECRET": "monitor-placeholder-secret"} if s.token else {}
            if not s.token:
                log("canary: no monitor token (MONITOR_TOKEN): its calls are not labelled as the monitor's")
            bridge = FrontendBridge(settings, extra_env=extra)
            try:
                bridge.start()
            except BridgeError as error:
                log(f"canary: the frontend code could not start: {error}")
                bridge = None
        hops = MonitorHops(settings, bridge, GeocodeCache(CANARY_GEOCODE), s.token, s.chat_key, pacer or Pacer(s.min_gap))
    verdicts, rows = [], []
    try:
        for path in paths:
            for case in cases:
                if path == "chat" and hops.bridge is None:
                    verdicts.append({"case_id": case.id, "path": path, "status": "failed", "ok": False, "seconds": 0,
                                     "failed_hop": "convert", "error": "the frontend code did not start", "f1": None,
                                     "precision": None, "recall": None, "returned": 0,
                                     "weak": bool(case.info.get("known_weak"))})
                    continue
                row = run_case(case, path, hops)
                rows.append(row)
                verdict = evaluate(case, row, s.canary_min_f1)
                verdicts.append(verdict)
                log(f"canary {path} {case.id}: {'pass' if verdict['ok'] else ('weak' if verdict['weak'] else 'FAIL')} f1={verdict['f1']} {verdict['seconds']:.1f}s"
                    + (f" ({verdict['error']})" if verdict["error"] else ""))
    finally:
        if bridge:
            bridge.close()
    counted = [v for v in verdicts if not v.get("weak")]     # a known weakness is shown, not counted
    passed = sum(v["ok"] for v in counted)
    f1s = [v["f1"] for v in counted if v["f1"] is not None]
    summary = {"run_id": run_id, "ts": time.time(), "passed": passed, "total": len(counted),
               "f1": round(sum(f1s) / len(f1s), 3) if f1s else None, "seconds": round(time.monotonic() - started, 1),
               "ok": bool(counted) and passed / len(counted) >= s.canary_min_pass,
               "detail": "; ".join(f"{v['path']}/{v['case_id']}: {v['error']}" for v in counted if not v["ok"])[:500]}
    return summary, verdicts, rows
