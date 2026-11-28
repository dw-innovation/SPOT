"""One case through one path, hop by hop, in the order the frontend takes them.

One-shot path (NaturalLanguageTransformationStep, NamedArea, the map query):
    nlp -> validate -> geocode -> run
The NLP does the names-to-tags step itself (adopt_generation), so its answer holds both the
model's raw output (`rawOutput`) and the IMR with tag filters (`imr`).

Chat path, first message (the same steps, the chat route instead of the NLP):
    chat -> convert -> validate -> geocode -> run
`convert` is the frontend's chatQueryToSpotQuery (tag search calls listed under `fetches`).
A first answer without entities (a question back) starts the chat without a search.
Each later message (ChatPanel): sync (syncChatQuery) -> chat -> convert; then, only when the chat
says `changed`: merge (mergeChatTurn) -> validate -> geocode (only if the area changed, or none
was picked yet) -> run. A turn with `changed: false` keeps the search and the map as they are.

A case stops at the first hop that fails, as the user would be stuck there: the row's status is
"failed" with that hop. "harness_error" means the harness could not run the case (an area name
missing from the geocode cache, the Node process failed); it is not a pipeline failure.
"""

from __future__ import annotations

import copy
import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .frontend import BridgeError
from .geocode import GeocodeCacheMiss
from .hops import HopResult

ROW_SCHEMA = "e2e.row.v1"
LLM_HOPS = ("nlp", "chat")
PATHS = ("oneshot", "chat")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_request_id() -> str:
    return uuid.uuid4().hex[:16]


@dataclass
class Case:
    id: str
    turns: list[str]
    paths: tuple[str, ...] = PATHS
    bbox: list | None = None      # stands in for the map view when a query asks for "bbox"
    info: dict = field(default_factory=dict)   # everything else in the case line (gold, category, ...)

    @classmethod
    def from_dict(cls, data: dict) -> "Case":
        data = dict(data)
        case_id = str(data.pop("id"))
        if "sentence" in data:
            turns = [data.pop("sentence")]
        else:
            turns = list(data.pop("turns"))
        if not turns or not all(isinstance(t, str) and t.strip() for t in turns):
            raise ValueError(f"case {case_id}: needs a sentence or a list of turns")
        default = PATHS if len(turns) == 1 else ("chat",)   # the one-shot path has no follow-ups
        paths = tuple(data.pop("paths", default))
        if len(turns) > 1 and "oneshot" in paths:
            raise ValueError(f"case {case_id}: a dialogue cannot run on the one-shot path")
        return cls(case_id, turns, paths, data.pop("bbox", None), data)


class HarnessError(Exception):
    pass


class Trace:
    """The hops of one case: every input, output, status, error and time, with the request id."""

    def __init__(self, request_id: str):
        self.request_id = request_id
        self.hops: list[dict] = []
        self.area_key: str | None = None

    def redact(self, spot_query: dict | None) -> dict | None:
        """A copy without the area outline (it is in the geocode cache under its key)."""
        if not isinstance(spot_query, dict):
            return spot_query
        copied = copy.deepcopy(spot_query)
        area = copied.get("area")
        if isinstance(area, dict) and "geometry" in area:
            area["geometry"] = {"$geocode": self.area_key}
        for part in (area.get("areas") or []) if isinstance(area, dict) else []:
            if isinstance(part, dict) and "geometry" in part:
                part["geometry"] = {"$geocode": "part"}   # several areas: each outline is in the cache
        return copied

    def step(self, hop: str, turn: int, hop_input: Any, run: Callable[[], HopResult]) -> HopResult:
        started = now()
        clock = time.monotonic()
        try:
            result = run()
        except (GeocodeCacheMiss, BridgeError) as error:
            self.hops.append({"hop": hop, "turn": turn, "request_id": self.request_id,
                              "started_at": started, "seconds": round(time.monotonic() - clock, 3),
                              "status": 0, "ok": False, "harness_error": True,
                              "error": f"{type(error).__name__}: {error}", "input": hop_input, "output": None})
            raise HarnessError(str(error)) from error
        record = {"hop": hop, "turn": turn, "request_id": self.request_id, "started_at": started,
                  "seconds": round(result.seconds, 3), "status": result.status, "ok": result.ok,
                  "error": result.error, "input": hop_input, "output": result.output}
        if result.fetches:
            record["fetches"] = result.fetches
        self.hops.append(record)
        return result


def _geocode(trace: Trace, hops, case: Case, spot_query: dict, turn: int) -> dict | None:
    """The search area the frontend would set: the first Nominatim area, or the case's bbox for
    the map view. None when there is none (the hop is recorded as failed)."""
    area = spot_query.get("area") or {}

    def lookup() -> HopResult:
        start = time.monotonic()
        if area.get("type") == "bbox":
            if case.bbox:
                return HopResult(True, 200, {"type": "bbox", "bbox": case.bbox, "source": "case"},
                                 time.monotonic() - start)
            return HopResult(False, 0, {"type": "bbox"}, time.monotonic() - start,
                             "the query uses the map view (bbox) and the case gives no bbox")
        if area.get("type") in ("circle", "along", "areas"):
            # imr.v2 (CAP-c3): the frontend's resolveFlexibleArea, from the recorded answers
            flexible, info = hops.resolve_area(area)
            if flexible is None:
                return HopResult(False, 404, info, time.monotonic() - start,
                                 f"noLocations: no place for '{info.get('name')}'")
            trace.area_key = info.get("key")
            resolved["area"] = flexible
            return HopResult(True, 200, info, time.monotonic() - start)
        name = area.get("value") or ""
        found = hops.geocode(name)
        if found is None:
            return HopResult(False, 404, {"name": name, "areas": 0}, time.monotonic() - start,
                             f"noLocations: no area for '{name}'")
        trace.area_key = found.key
        resolved["area"] = {**area, "value": found.display_name, "geometry": found.geometry}
        return HopResult(True, 200, {"name": name, "display_name": found.display_name, "osm": found.osm,
                                     "candidates": found.candidates, "key": found.key},
                         time.monotonic() - start)

    resolved: dict = {}
    result = trace.step("geocode", turn, {"area": area}, lookup)
    if not result.ok:
        return None
    if area.get("type") == "bbox":
        return {**spot_query, "area": {"type": "bbox", "bbox": case.bbox}}
    return {**spot_query, "area": resolved["area"]}


def _run(trace: Trace, hops, spot_query: dict, turn: int) -> HopResult:
    return trace.step("run", turn, trace.redact(spot_query), lambda: hops.run(spot_query, trace.request_id))


def _validate(trace: Trace, hops, spot_query: dict, turn: int) -> HopResult:
    return trace.step("validate", turn, trace.redact(spot_query),
                      lambda: hops.validate(spot_query, trace.request_id))


def run_oneshot(case: Case, hops, trace: Trace) -> dict | None:
    """Returns {"query", "result"} of the last run, None if the case stopped before."""
    sentence = case.turns[0]
    nlp = trace.step("nlp", 0, {"sentence": sentence}, lambda: hops.nlp(sentence, trace.request_id))
    if not nlp.ok:
        return None
    imr = nlp.output["imr"]
    if isinstance(imr.get("nodes"), list) and not imr["nodes"]:
        # nothing to search (a refusal): the frontend shows the NLP's message and stops here
        return None
    if not _validate(trace, hops, imr, 0).ok:
        return None
    spot_query = _geocode(trace, hops, case, imr, 0)
    if spot_query is None:
        return None
    run = _run(trace, hops, spot_query, 0)
    return {"turn": 0, "query": trace.redact(spot_query), "result": run.output} if run.ok else None


def run_chat(case: Case, hops, trace: Trace) -> dict | None:
    rid = trace.request_id
    chat_query: dict | None = None
    history: list = []
    spot_query: dict | None = None
    final: dict | None = None
    for turn, message in enumerate(case.turns):
        sent = None
        if chat_query is not None:
            sync = trace.step("sync", turn, {"chatQuery": chat_query, "spotQuery": trace.redact(spot_query)},
                              lambda: hops.sync(chat_query, spot_query, rid))
            if not sync.ok:
                return None
            sent = sync.output
        chat = trace.step("chat", turn, {"message": message, "query": sent, "history_messages": len(history)},
                          lambda: hops.chat(message, sent, history, rid))
        if not chat.ok:
            return None
        received = chat.output["query"]
        # /api/transformSentence converts every answer, changed or not.
        convert = trace.step("convert", turn, {"query": received}, lambda: hops.convert(received, rid))
        if not convert.ok:
            return None
        imr = convert.output
        if sent is None:  # the first message: NaturalLanguageTransformationStep, then NamedArea
            if isinstance(imr.get("nodes"), list) and not imr["nodes"]:
                # an answer without a search (a question back): the frontend shows the reply and
                # waits; the next message searches, with the area picked then (firstAnswerStep)
                chat_query, history = received, chat.output.get("history") or []
                spot_query = imr
                continue
            if not _validate(trace, hops, imr, turn).ok:
                return None
            chat_query, history = received, chat.output.get("history") or []
            spot_query = _geocode(trace, hops, case, imr, turn)
        else:             # ChatPanel
            chat_query, history = received, chat.output.get("history") or []
            if not chat.output.get("changed"):
                continue
            current = spot_query
            merge = trace.step("merge", turn, {"current": trace.redact(current), "sent": sent,
                                               "received": received, "imr": imr},
                               lambda: hops.merge(current, sent, received, imr, rid))
            if not merge.ok:
                return None
            merged, area_changed = merge.output["spotQuery"], merge.output["areaChanged"]
            if merged.get("area", {}).get("type") == "bbox" and area_changed:
                merged = {**merged, "area": {"type": "bbox", "bbox": case.bbox or []}}
            if not _validate(trace, hops, merged, turn).ok:
                return None
            spot_query = _geocode(trace, hops, case, merged, turn) if (
                area_changed and merged.get("area", {}).get("type") != "bbox") else merged   # needsAreaLookup
        if spot_query is None:
            return None
        run = _run(trace, hops, spot_query, turn)
        if not run.ok:
            return None
        final = {"turn": turn, "query": trace.redact(spot_query), "result": run.output}
    return final


def run_case(case: Case, path: str, hops, request_id: str | None = None) -> dict:
    """The JSONL row of one case on one path."""
    trace = Trace(request_id or new_request_id())
    started, clock = now(), time.monotonic()
    harness_error = None
    final = None
    try:
        final = (run_oneshot if path == "oneshot" else run_chat)(case, hops, trace)
    except HarnessError as error:
        harness_error = str(error)
    failing = next((h for h in trace.hops if not h["ok"]), None)
    if harness_error:
        status = "harness_error"
    elif failing:
        status = "failed"
    else:
        status = "ok"
    return {
        "schema": ROW_SCHEMA, "case_id": case.id, "path": path, "request_id": trace.request_id,
        "input": {"turns": case.turns, **({"bbox": case.bbox} if case.bbox else {})},
        "status": status,
        "failed_hop": failing["hop"] if failing else None,
        "failed_turn": failing["turn"] if failing else None,
        "error": harness_error or (failing["error"] if failing else None),
        "started_at": started, "seconds": round(time.monotonic() - clock, 3),
        "hops": trace.hops, "final": final,
    }


def run_cases(cases: list[Case], path: str, hops, out: Path, runs: int = 1, extra: dict | None = None,
              log: Callable[[str], None] = print) -> dict:
    """Runs every case of the path `runs` times, appending one row per case and run to `out`."""
    counts = {"ok": 0, "failed": 0, "harness_error": 0}
    selected = [c for c in cases if path in c.paths]
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a", encoding="utf-8") as handle:
        for run_index in range(runs):
            for number, case in enumerate(selected, 1):
                row = run_case(case, path, hops)
                row = {**(extra or {}), "run_index": run_index, **row}
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                handle.flush()
                counts[row["status"]] += 1
                result = (row.get("final") or {}).get("result") or {}
                log(f"[{path} run {run_index + 1}/{runs} case {number}/{len(selected)}] {case.id}: "
                    f"{row['status']}" + (f" at {row['failed_hop']}" if row["failed_hop"] else "")
                    + (f", {result.get('count')} features" if row["status"] == "ok" else "")
                    + f" ({row['seconds']:.1f} s)" + (f" {row['error'][:120]}" if row["error"] else ""))
    return {"cases": len(selected), "rows": len(selected) * runs, **counts}
