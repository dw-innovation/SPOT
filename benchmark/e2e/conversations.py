"""The conversation suite: scripted conversations played through the real chat API,
with the frontend's real state between turns, and searched on the query API.

    python -m e2e conversations --runs 3 [--group G] [--split dev|heldout|all] [--case ID] --name X [--workers 4]
    python -m e2e conversations --report X [--vs Y]       # per group: right in all runs, flaky, none
    python -m e2e conversations --check                   # parse every case, no hub, no stack
    python -m e2e conversations --list

What a turn does is what `ChatPanel.tsx` does (e2e/runner.py's `run_chat` is the model): `syncChatQuery` makes the
query that goes back, the chat answers (with what the last search found, `search_result`, as the frontend sends it),
`/api/transformSentence`'s conversion runs, then `mergeChatTurn`, the validation, the area lookup (recorded
Nominatim answers) and the search on the query API (osm_full: counts only). A turn the chat declined or did not change
leaves the search and the map as they are. After every turn the frontend's own `summaryOf` (the summary box) is read.

Cases live in e2e/cases/conversations/*.yaml (one file per group) and are read, not copied, from the chat's
`testsets/dialogues.yaml` and `testsets/replay.yaml` and from e2e/cases/dialogues.jsonl. A case:

    - id: ed-01
      group: edits
      turns:
        - user: cafes in Bonn
          expect: {query: {area: {type: area, value: Bonn}, entities: [{id: 0, name: cafe, type: nwr}]}}
        - user: only those within 100 m of a bus stop
          expect:
            query: {...}                  # the chat's layout (area, entities, relations)
            uses: [add_entity]            # tools called / avoided (new_query against an edit)
            summary: {pills: [cafe, bus stop], place: Bonn}   # words the summary box must show
            results: some                 # some | zero | none (no search ran this turn)
            focus: false                  # the map-focus place (true: any, a string: a pattern)
            language: de                  # the reply's language
            reply_matches / reply_lacks / refusal / limitations / may_ask ...   # as testsets/cases.py

The final query is always checked: a turn without a `query` in its expectation is checked as "unchanged" only when
it says so, but the last turn of a case must have one (`--check` says which do not). A harness problem (a hub error
that stays after a retry, a recorded area missing, the frontend code not answering) is a harness error, never a
fail; a case with one is played again (twice at most).
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

from .config import E2E_DIR, Settings
from .frontend import BridgeError
from .geocode import GeocodeCacheMiss
from .hops import HopResult, LiveHops
from .runner import Case as HopCase
from .runner import HarnessError, Trace, _geocode, new_request_id, now

CASES_DIR = E2E_DIR / "cases" / "conversations"
SPLIT_SEED = "20261201"             # one case in four is held-out, by a seeded hash of the id
ROW_SCHEMA = "e2e.conversation.v1"
DEFAULT_BBOX = [7.08, 50.72, 7.12, 50.745]    # the map view of a case (a part of Bonn), as the e2e cases use
EXTRA_KEYS = ("summary", "results", "focus", "language")
RESULTS = ("some", "zero", "none")
HOPS = ("chat", "frontend", "search", "harness")


class SuiteError(ValueError):
    """A case file is malformed."""


def split_of(case_id: str) -> str:
    digest = hashlib.sha256(f"{SPLIT_SEED}:{case_id}".encode()).digest()
    return "heldout" if digest[0] % 4 == 0 else "dev"


# --------------------------------------------------------------------------- #
# The chat's own test machinery (testsets/cases.py), imported from its checkout
# --------------------------------------------------------------------------- #

def chatbot_dir(settings: Settings) -> Path:
    return Path(os.getenv("SPOT_CHATBOT_DIR", settings.root / "api" / "tools" / "chat"))


_CHAT = None


def chat_modules(settings: Settings | None = None) -> SimpleNamespace:
    """`testsets.cases` (parse_expect, check, Observed) and `spot_api.chat.query`, from the chat's scripts (api/tools/chat)."""
    global _CHAT
    if _CHAT is None:
        folder = chatbot_dir(settings or SimpleNamespace(root=E2E_DIR.parent.parent))
        if str(folder) not in sys.path:
            sys.path.insert(0, str(folder))
        try:
            import _path  # noqa: F401  (the scripts' own: puts api/ on the import path, for spot_api)
            from spot_api.chat import descriptors, query  # noqa: F401
            from testsets import cases as chat_cases
        except ImportError as error:   # pragma: no cover - the environment lacks the chat's requirements
            raise SuiteError(f"the chat's scripts at {folder} cannot be imported ({error}); run through "
                             f"`uv run --with-requirements {folder}/requirements.txt python -m e2e conversations`")
        _CHAT = SimpleNamespace(cases=chat_cases, query=query, folder=folder, descriptors=descriptors)
    return _CHAT


# --------------------------------------------------------------------------- #
# Cases
# --------------------------------------------------------------------------- #

@dataclass
class Check:
    """What a turn's expectation holds beyond the chat's own `Expect`."""
    summary: dict | None = None
    results: str | None = None
    focus: object = None            # None: not checked; True / False; a pattern
    language: str | None = None


@dataclass
class ConvTurn:
    user: str
    expect: object                  # testsets.cases.Expect
    extra: Check = field(default_factory=Check)


@dataclass
class ConvCase:
    id: str
    group: str
    turns: list[ConvTurn]
    source: str = "suite"           # suite, dialogues, replay, e2e
    start: dict | None = None       # a query the chat starts from (a seed state, no search run)
    bbox: list = field(default_factory=lambda: list(DEFAULT_BBOX))

    @property
    def split(self) -> str:
        return split_of(self.id)


def _extra(raw: dict | None) -> tuple[dict, Check]:
    raw = dict(raw or {})
    extra = Check(summary=raw.pop("summary", None), results=raw.pop("results", None),
                  focus=raw.pop("focus", None), language=raw.pop("language", None))
    if extra.results is not None and extra.results not in RESULTS:
        raise SuiteError(f"results must be one of {', '.join(RESULTS)}")
    if extra.summary is not None:
        unknown = set(extra.summary) - {"pills", "place", "text_has", "empty"}
        if unknown:
            raise SuiteError(f"summary has unknown keys {', '.join(sorted(unknown))}")
    return raw, extra


def parse_case(raw: dict, source: str = "suite") -> ConvCase:
    chat = chat_modules()
    case_id = str(raw.get("id") or "")
    try:
        if not case_id or not raw.get("group"):
            raise SuiteError("a case needs an id and a group")
        turns = raw.get("turns") or []
        if not turns:
            raise SuiteError("a case needs turns")
        parsed = []
        for turn in turns:
            if not str(turn.get("user") or "").strip():
                raise SuiteError("a turn needs a user message")
            chat_expect, extra = _extra(turn.get("expect"))
            parsed.append(ConvTurn(str(turn["user"]), chat.cases.parse_expect(chat_expect), extra))
        start = chat.query.to_export(chat.cases._query(raw["start"])) if raw.get("start") else None
        return ConvCase(case_id, str(raw["group"]), parsed, source, start, raw.get("bbox") or list(DEFAULT_BBOX))
    except (SuiteError, chat.cases.CaseError) as error:
        raise SuiteError(f"case '{case_id}': {error}") from None


def load_suite_files(folder: Path = CASES_DIR) -> list[ConvCase]:
    import yaml
    cases = []
    for path in sorted(folder.glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for raw in data.get("cases") or []:
            cases.append(parse_case(raw))
    return cases


def load_reused(settings: Settings) -> tuple[list[ConvCase], list[str]]:
    """The chat's hand-written dialogues and replay cases and the e2e dialogues, read from their files. A case
    that starts from a hand-edited query or a planted tag search cannot be played with the frontend's state and is
    left out (its id is returned)."""
    import yaml
    chat = chat_modules(settings)
    cases, skipped = [], []
    for name in ("dialogues", "replay"):
        data = yaml.safe_load((chat.folder / "testsets" / f"{name}.yaml").read_text(encoding="utf-8"))
        for raw in data["cases"]:
            turns = raw.get("turns") or [{"user": raw.get("message"), "expect": raw.get("expect")}]
            if raw.get("history") or raw.get("tag_search") or any(t.get("set_query") for t in turns):
                skipped.append(f"{name}:{raw['id']}")
                continue
            copy = {"id": f"{name}:{raw['id']}", "group": f"reuse-{name}", "turns": turns}
            if raw.get("query"):
                copy["start"] = raw["query"]
            cases.append(parse_case(copy, name))
    for line in (E2E_DIR / "cases" / "dialogues.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        gold = row["gold"]["query"]
        turns = [{"user": text} for text in row["turns"]]
        turns[-1]["expect"] = {"query": gold} if row["gold"].get("expect") == "query" else {}
        cases.append(parse_case({"id": f"e2e:{row['id']}", "group": "reuse-e2e", "turns": turns}, "e2e"))
    return cases, skipped


def load_all(settings: Settings, reuse: bool = True) -> tuple[list[ConvCase], list[str]]:
    cases = load_suite_files()
    skipped: list[str] = []
    if reuse:
        reused, skipped = load_reused(settings)
        cases += reused
    seen = set()
    for case in cases:
        if case.id in seen:
            raise SuiteError(f"two cases share the id {case.id}")
        seen.add(case.id)
    return cases, skipped


def missing_final_checks(cases: list[ConvCase]) -> list[str]:
    """The suite's own cases whose last turn expects no query (the final query is always checked). A reused case
    is as its file wrote it."""
    return [c.id for c in cases if c.source == "suite" and c.turns[-1].expect.query is None]


# --------------------------------------------------------------------------- #
# Hops of the suite: the e2e hops plus the frontend's summary and search result
# --------------------------------------------------------------------------- #

class SuiteHops(LiveHops):
    def chat_turn(self, message: str, query: dict | None, history: list, search_result: dict | None,
                  request_id: str) -> HopResult:
        from . import net
        headers = self._headers(request_id, {"X-API-Key": self.settings.chat_key,
                                             "X-Spot-User": f"e2e-{request_id}"})
        body = {"message": message, "query": query, "history": history}
        if search_result:
            body["search_result"] = search_result
        response = net.call("POST", f"{self.settings.chat}/chat", body, headers, timeout=self.settings.hop_timeout)
        ok = response.ok and isinstance(response.body, dict) and isinstance(response.body.get("query"), dict)
        error = None if ok else (response.error or (f"{response.status}: {response.body}"[:300]))
        return HopResult(ok, response.status, response.body, response.seconds, error)

    def run_raw(self, spot_query: dict, request_id: str) -> HopResult:
        """The search with the whole answer (the chat's `search_result` is made from it)."""
        from . import net
        response = net.call("POST", f"{self.settings.query}/run-spot-query", spot_query, self._auth(request_id),
                            timeout=self.settings.hop_timeout)
        error = None if response.ok else f"{response.status}: {str(response.body)[:300]}"
        return HopResult(response.ok, response.status, response.body, response.seconds, error)

    def summary(self, spot_query: dict, chat_query: dict | None, request_id: str) -> HopResult:
        return self._bridge("summary", request_id, spotQuery=spot_query, chatQuery=chat_query)

    def search_result(self, body: dict, request_id: str) -> HopResult:
        return self._bridge("searchResult", request_id, data=body)

    def search_error(self, status: int, body, request_id: str) -> HopResult:
        return self._bridge("searchError", request_id, status=status, body=body)


# --------------------------------------------------------------------------- #
# Playing one case
# --------------------------------------------------------------------------- #

def _count(raw_body) -> int | None:
    results = (raw_body or {}).get("results") if isinstance(raw_body, dict) else None
    features = (results or {}).get("features") if isinstance(results, dict) else None
    return len(features) if isinstance(features, list) else None


def _hub_problem(result: HopResult) -> bool:
    """A chat answer that is the hub's or the service's trouble, not the chat's behaviour."""
    return result.status == 0 or result.status >= 500


@dataclass
class State:
    """What the frontend holds between two turns (`useChatStore`, `useSpotQueryStore`)."""
    chat_query: dict | None = None
    history: list = field(default_factory=list)
    spot_query: dict | None = None          # resolved: the area has its outline
    search_result: dict | None = None       # what the last search found, for this spot_query
    count: int | None = None                # the features of the last search


def _seed(trace: Trace, hops, case: ConvCase, state: State) -> None:
    """A case that starts from a query: the frontend has converted, validated and placed it, no search yet."""
    convert = trace.step("convert", -1, {"query": case.start}, lambda: hops.convert(case.start, trace.request_id))
    if not convert.ok:
        raise HarnessError(f"the starting query of {case.id} does not convert: {convert.error}")
    state.chat_query, state.history = case.start, []
    state.spot_query = _geocode(trace, hops, HopCase(case.id, [], bbox=case.bbox), convert.output, -1)
    if state.spot_query is None:
        raise HarnessError(f"the starting area of {case.id} has no recorded place")


def plain_name(name):
    """A name with its accents folded ("café" is "cafe"): the chat now and then keeps the user's spelling of an object."""
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", str(name)) if not unicodedata.combining(c))


def settle(query: dict | None) -> dict:
    """The chat's query as the suite compares it: a circle's coordinates written with ";" or extra spaces
    ("50.7351; 7.0913") are the same place as "50.7351, 7.0913", and an object's name is compared without accents. The
    search itself is not touched."""
    query = dict(query or {})
    area = dict(query.get("area") or {"type": "bbox"})
    if area.get("type") == "circle" and area.get("value"):
        area["value"] = ", ".join(part.strip() for part in re.split(r"[;,]", str(area["value"])) if part.strip())
    query["area"] = area
    query["entities"] = [{**e, "name": plain_name(e["name"])} if e.get("name") else e for e in query.get("entities") or []]
    query["relations"] = query.get("relations") or []
    return query


def _observed(chat, turn: ConvTurn, sent: dict | None, answer: dict) -> object:
    def internal(query):
        return settle({"area": (query or {}).get("area"), "entities": (query or {}).get("entities"),
                       "relations": (query or {}).get("relations")})
    refusal = answer.get("refusal")
    return chat.cases.Observed(
        reply=answer.get("reply") or "",
        before=internal(sent), after=internal(answer.get("query")),
        refusal=SimpleNamespace(category=refusal["category"], locked=bool(refusal.get("locked"))) if refusal else None,
        limitations=[item["category"] for item in answer.get("limitations") or []],
        tools=[call["name"] for call in answer.get("tool_calls") or []])


STOPWORDS = {
    "en": "the and you are with for that this what please can how is of to in it".split(),
    "de": "der die das und ich nicht ein eine mit für dass was bitte kann wie ist von zu in es sie".split(),
    "fr": "le la les et je pas un une avec pour que ce quoi sil peux comment est de du des en il vous".split(),
    "es": "el los las y yo no un una con para que esto qué por puedo cómo es de del en usted".split(),
    "it": "il lo gli e io non un una con per che questo cosa posso come è di del in lei".split(),
}


def _cyrillic(letters: list[str]) -> str:
    """Ukrainian has і, ї, є, ґ and never ы, э, ъ, ё (every Ukrainian reply was read as Russian, so a
    reply in Ukrainian to a Ukrainian message failed the language check). Without either, Russian, as before."""
    lower = [c.lower() for c in letters]
    uk = sum(c in "іїєґ" for c in lower)
    return "uk" if uk > sum(c in "ыэъё" for c in lower) else "ru"


def detect_language(text: str) -> str | None:
    """A rough language of a reply: the script, else the most stop words. None when it cannot tell."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return None
    for name, low, high in (("el", "Ͱ", "Ͽ"), ("ar", "؀", "ۿ"), ("ru", "Ѐ", "ӿ")):
        if sum(low <= c <= high for c in letters) > len(letters) / 3:
            return _cyrillic(letters) if name == "ru" else name
    words = re.findall(r"[^\W\d_]+", text.lower())
    scores = {lang: sum(w in set(vocab) for w in words) for lang, vocab in STOPWORDS.items()}
    best = max(scores, key=scores.get)
    if scores[best] < 2 or sorted(scores.values())[-2] == scores[best]:
        return None
    return best


def _fold(text) -> str:
    """Case and accents folded: the box shows Nominatim's names ("Cologne", "Duren")."""
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", str(text or "").casefold()) if not unicodedata.combining(c))


def _pill_matches(wanted: str, shown: str) -> bool:
    """A pill shows the plural display name ("pharmacies" for pharmacy): the wanted word is a prefix or a part."""
    wanted = _fold(wanted)
    return wanted in shown or (len(wanted) >= 5 and shown.startswith(wanted[:-1] if wanted.endswith("y") else wanted[:-2]))


def extra_checks(turn: ConvTurn, observed: dict) -> dict[str, tuple[str, str]]:
    """name -> (what went wrong or "", the hop it points to)."""
    wanted, out = turn.extra, {}
    if wanted.summary is not None:
        box = observed["summary"] or {}
        pills = [_fold(p) for p in box.get("pills") or []]
        problems = []
        if wanted.summary.get("empty") and box.get("text"):
            problems.append(f"the box shows \"{box.get('text')}\" but no search is expected")
        for pill in wanted.summary.get("pills") or []:
            if not any(_pill_matches(str(pill), shown) for shown in pills):
                problems.append(f"no pill \"{pill}\" (pills: {', '.join(box.get('pills') or []) or 'none'})")
        place = wanted.summary.get("place")
        if place and not any(_fold(alt) in _fold(box.get("place")) for alt in str(place).split("|")):
            problems.append(f"place \"{box.get('place')}\" lacks \"{place}\"")
        for text in wanted.summary.get("text_has") or []:
            if _fold(text) not in _fold(box.get("text")):
                problems.append(f"the box text lacks \"{text}\"")
        out["summary"] = ("; ".join(problems), "frontend")
    if wanted.results is not None:
        count = observed["count"]
        shown = "none" if count is None else "zero" if count == 0 else "some"
        out["results"] = ("" if shown == wanted.results else f"{shown} results (count {count}), expected {wanted.results}",
                          "search")
    if wanted.focus is not None:
        focus = observed["focus"]
        if wanted.focus is True:
            problem = "" if focus else "no map focus"
        elif wanted.focus is False:
            problem = f"map focus \"{focus}\" but none expected" if focus else ""
        else:
            problem = "" if focus and re.search(str(wanted.focus), focus, re.IGNORECASE) else \
                f"map focus \"{focus}\" does not match /{wanted.focus}/"
        out["focus"] = (problem, "chat")
    if wanted.language:
        got = detect_language(observed["reply"])
        out["language"] = ("" if got in (None, wanted.language) else f"the reply is in {got}, not {wanted.language}", "chat")
    return out


def play_case(case: ConvCase, hops, descriptors=None, model: str | None = None, retry_pause: float = 4.0) -> dict:
    """One run of one case: the row (status ok / failed / harness_error, one record per turn)."""
    chat = chat_modules()
    trace = Trace(new_request_id())
    hop_case = HopCase(case.id, [t.user for t in case.turns], ("chat",), case.bbox)
    state, turns, harness_error = State(), [], None
    started, clock = now(), time.monotonic()
    try:
        if case.start:
            _seed(trace, hops, case, state)
        for index, turn in enumerate(case.turns):
            turns.append(play_turn(case, turn, index, hops, trace, hop_case, state, chat, descriptors, model,
                                   retry_pause))
    except HarnessError as error:
        harness_error = str(error)
    except (GeocodeCacheMiss, BridgeError) as error:
        harness_error = f"{type(error).__name__}: {error}"
    failed = [t for t in turns if t["status"] == "failed"]
    status = "harness_error" if harness_error else "failed" if failed else "ok"
    return {"schema": ROW_SCHEMA, "case_id": case.id, "group": case.group, "split": case.split, "source": case.source,
            "request_id": trace.request_id, "status": status, "error": harness_error,
            "failed_turn": failed[0]["turn"] if failed else None,
            "failed_hop": failed[0]["hop"] if failed else None,
            "started_at": started, "seconds": round(time.monotonic() - clock, 3), "turns": turns,
            "hops": trace.hops}


def play_turn(case, turn, index, hops, trace, hop_case, state: State, chat, descriptors, model, retry_pause) -> dict:
    rid = trace.request_id
    record = {"turn": index, "user": turn.user, "status": "ok", "hop": None, "checks": {}}
    clock = time.monotonic()
    sent = None
    if state.chat_query is not None:
        sync = trace.step("sync", index, {"chatQuery": state.chat_query, "spotQuery": trace.redact(state.spot_query)},
                          lambda: hops.sync(state.chat_query, state.spot_query, rid))
        if not sync.ok:
            return _stopped(record, "frontend", f"sync: {sync.error}", clock)
        sent = sync.output
    history_sent = list(state.history)

    def ask() -> HopResult:
        return hops.chat_turn(turn.user, sent, history_sent, state.search_result, rid)

    answer = trace.step("chat", index, {"message": turn.user, "query": sent, "history_messages": len(history_sent),
                                        "search_result": (state.search_result or {}).get("status")}, ask)
    if _hub_problem(answer):               # one more try, then it is the harness's (the hub's) problem
        time.sleep(retry_pause)
        answer = trace.step("chat", index, {"message": turn.user, "retry": True}, ask)
        if _hub_problem(answer):
            raise HarnessError(f"chat turn {index}: {answer.error}")
    if not answer.ok:
        return _stopped(record, "chat", f"chat {answer.status}: {answer.error}", clock)
    body = answer.output
    received, changed = body["query"], bool(body.get("changed"))
    record.update({"reply": body.get("reply"), "query": received, "changed": changed,
                   "tools": [c["name"] for c in body.get("tool_calls") or []],
                   "tool_calls": body.get("tool_calls"), "refusal": body.get("refusal"),
                   "limitations": [item["category"] for item in body.get("limitations") or []],
                   "focus": body.get("focus"), "chat_seconds": round(answer.seconds, 2), "count": None})

    searched = False
    convert = trace.step("convert", index, {"query": received}, lambda: hops.convert(received, rid))
    if not convert.ok:
        record["status"], record["hop"], record["error"] = "failed", "frontend", f"convert: {convert.error}"
        _finish_checks(case, turn, record, sent, body, hops, state, chat, descriptors, model, trace)
        return _done(record, clock)
    imr = convert.output
    refused = bool(body.get("refusal"))
    if sent is None:                                   # the first message: the input stepper
        state.chat_query, state.history = received, body.get("history") or []
        if refused or (isinstance(imr.get("nodes"), list) and not imr["nodes"]):
            state.spot_query = imr
        else:
            state.spot_query, searched, error = _search(trace, hops, hop_case, imr, index, state, rid)
            if error:
                return _search_failed(record, error, clock)
    else:                                              # ChatPanel
        state.chat_query, state.history = received, body.get("history") or []
        if not (refused or not changed):
            current = state.spot_query
            merge = trace.step("merge", index, {"current": trace.redact(current), "sent": sent, "received": received,
                                                "imr": imr}, lambda: hops.merge(current, sent, received, imr, rid))
            if not merge.ok:
                return _stopped(record, "frontend", f"merge: {merge.error}", clock)
            merged, area_changed = merge.output["spotQuery"], merge.output["areaChanged"]
            if merged.get("area", {}).get("type") == "bbox" and area_changed:
                merged = {**merged, "area": {"type": "bbox", "bbox": case.bbox}}
            state.spot_query, searched, error = _search(trace, hops, hop_case, merged, index, state, rid,
                                                        geocode=area_changed and merged.get("area", {}).get("type") != "bbox")
            if error:
                return _search_failed(record, error, clock)
    record["count"] = state.count if searched else None
    _finish_checks(case, turn, record, sent, body, hops, state, chat, descriptors, model, trace)
    return _done(record, clock)


def _search(trace, hops, hop_case, spot_query: dict, index: int, state: State, rid: str, geocode: bool = True):
    """validate, area lookup, search; (the placed query, whether a search ran, an error (hop, text))."""
    validate = trace.step("validate", index, trace.redact(spot_query), lambda: hops.validate(spot_query, rid))
    if not validate.ok:
        return state.spot_query, False, ("search", f"validate: {validate.error}")
    placed = _geocode(trace, hops, hop_case, spot_query, index) if geocode else spot_query
    if placed is None:
        return state.spot_query, False, ("frontend", "the area has no search area (geocode)")
    run = trace.step("run", index, trace.redact(placed), lambda: hops.run_raw(placed, rid))
    state.count = None
    if run.ok:
        found = hops.search_result(run.output, rid)
        state.search_result = found.output if found.ok else None
        state.count = _count(run.output)
    else:
        if run.status == 0 or run.status >= 500:
            raise HarnessError(f"the query API: {run.error}")
        found = hops.search_error(run.status, run.output, rid)
        state.search_result = found.output if found.ok else None
    return placed, True, None


def _search_failed(record, error, clock):
    hop, text = error
    record["status"], record["hop"], record["error"] = "failed", hop, text
    return _done(record, clock)


def _stopped(record, hop, text, clock):
    record["status"], record["hop"], record["error"] = "failed", hop, text
    return _done(record, clock)


def _done(record, clock):
    record["seconds"] = round(time.monotonic() - clock, 2)
    return record


def _finish_checks(case, turn, record, sent, body, hops, state, chat, descriptors, model, trace) -> None:
    observed = _observed(chat, turn, sent, body)
    checks = chat.cases.check(turn.expect, observed, descriptors, model or body.get("model"))
    where = {name: "chat" for name in checks}
    summary = None
    if state.spot_query is not None:
        shown = hops.summary(state.spot_query, state.chat_query, trace.request_id)
        summary = shown.output if shown.ok else None
    record["summary"] = summary
    more = extra_checks(turn, {"summary": summary, "count": record.get("count"), "focus": record.get("focus"),
                               "reply": record.get("reply") or ""})
    for name, (problem, hop) in more.items():
        checks[name] = problem
        where[name] = hop
    record["checks"] = {name: note for name, note in checks.items()}
    failing = [name for name, note in checks.items() if note]
    if failing and record["status"] == "ok":
        record["status"] = "failed"
        # the first failing check names the hop; a query that differs after a turn that searched is the chat's
        record["hop"] = where[failing[0]]
        record["error"] = " | ".join(f"{name}: {checks[name]}" for name in failing)[:600]


# --------------------------------------------------------------------------- #
# Running the suite
# --------------------------------------------------------------------------- #

def select(cases: list[ConvCase], group: list[str] | None, split: str, only: list[str] | None) -> list[ConvCase]:
    chosen = [c for c in cases if (not group or c.group in group or c.source in group)
              and (split == "all" or c.split == split) and (not only or c.id in only)]
    return chosen


def run_suite(cases, runs, out: Path, make_hops, descriptors, workers: int = 4, log=print, max_replays: int = 2) -> dict:
    """Plays every case `runs` times, appending a row per case and run to `out`. A harness error is replayed."""
    done = set()
    if out.exists():
        for line in out.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row["status"] != "harness_error":
                done.add((row["case_id"], row["run_index"]))
    jobs = [(c, r) for r in range(runs) for c in cases if (c.id, r) not in done]
    lock = threading.Lock()
    local = threading.local()
    counts = {"ok": 0, "failed": 0, "harness_error": 0}
    out.parent.mkdir(parents=True, exist_ok=True)

    def hops_of_thread():
        if getattr(local, "hops", None) is None:
            local.hops, local.close = make_hops()
        return local.hops

    def work(job):
        case, run_index = job
        hops = hops_of_thread()
        row = None
        for attempt in range(max_replays + 1):
            row = play_case(case, hops, descriptors)
            row.update({"run_index": run_index, "attempt": attempt})
            if row["status"] != "harness_error":
                break
        with lock, out.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            counts[row["status"]] += 1
            log(f"[run {run_index + 1}/{runs}] {case.id}: {row['status']}"
                + (f" at {row['failed_hop']} (turn {row['failed_turn']})" if row["failed_hop"] else "")
                + (f" {row['error'][:100]}" if row["status"] == "harness_error" else "")
                + f" ({row['seconds']:.0f} s)")
        return row

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        list(pool.map(work, jobs))
    return {"jobs": len(jobs), **counts}


# --------------------------------------------------------------------------- #
# The report
# --------------------------------------------------------------------------- #

def load_rows(path: Path) -> list[dict]:
    path = path / "rows.jsonl" if path.is_dir() else path
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    last: dict = {}
    for row in rows:                       # a replayed case: the last row of the case and run counts
        last[(row["case_id"], row["run_index"])] = row
    return list(last.values())


def per_case(rows: list[dict], runs: int | None = None) -> dict:
    """case id -> {group, split, passes, valid, harness, hops of the fails}."""
    cases: dict = {}
    for row in rows:
        entry = cases.setdefault(row["case_id"], {"group": row["group"], "split": row["split"], "passes": 0,
                                                  "valid": 0, "harness": 0, "hops": [], "turns": []})
        if row["status"] == "harness_error":
            entry["harness"] += 1
            continue
        entry["valid"] += 1
        if row["status"] == "ok":
            entry["passes"] += 1
        else:
            entry["hops"].append(row["failed_hop"])
            entry["turns"].append((row["failed_turn"], row["turns"][row["failed_turn"]].get("error", "")
                                   if row.get("failed_turn") is not None and row["failed_turn"] < len(row["turns"]) else ""))
    return cases


def classify(entry: dict, runs: int) -> str:
    if entry["valid"] < runs:
        return "incomplete"
    if entry["passes"] == runs:
        return "right"
    return "none" if entry["passes"] == 0 else "flaky"


def summarize(rows: list[dict], runs: int, split: str = "all") -> dict:
    cases = per_case(rows)
    groups: dict = {}
    for case_id, entry in cases.items():
        if split != "all" and entry["split"] != split:
            continue
        group = groups.setdefault(entry["group"], {"cases": 0, "right": 0, "flaky": 0, "none": 0, "incomplete": 0,
                                                   "turn_passes": 0, "runs_ok": 0, "runs_valid": 0})
        group["cases"] += 1
        group[classify(entry, runs)] += 1
        group["runs_ok"] += entry["passes"]
        group["runs_valid"] += entry["valid"]
    return groups


def report_text(rows: list[dict], runs: int, other: list[dict] | None = None, name: str = "") -> str:
    out = [f"# Conversation suite {name}", ""]
    for split in ("dev", "heldout", "all"):
        groups = summarize(rows, runs, split)
        theirs = summarize(other, runs, split) if other else None
        out.append(f"## {split}")
        out.append("")
        out.append("group | cases | right in all runs | flaky | none | incomplete | runs ok" + (" | vs: right in all" if theirs else ""))
        out.append("---|---|---|---|---|---|---" + ("|---" if theirs else ""))
        total = {"cases": 0, "right": 0, "flaky": 0, "none": 0, "incomplete": 0, "runs_ok": 0, "runs_valid": 0}
        for group in sorted(groups):
            g = groups[group]
            for key in total:
                total[key] += g[key]
            line = (f"{group} | {g['cases']} | {g['right']} ({100 * g['right'] / g['cases']:.0f}%) | {g['flaky']} | "
                    f"{g['none']} | {g['incomplete']} | {g['runs_ok']}/{g['runs_valid']}")
            if theirs is not None:
                t = theirs.get(group)
                line += f" | {t['right']}/{t['cases']}" if t else " | -"
            out.append(line)
        if total["cases"]:
            out.append(f"**all** | {total['cases']} | {total['right']} ({100 * total['right'] / total['cases']:.0f}%) | "
                       f"{total['flaky']} | {total['none']} | {total['incomplete']} | {total['runs_ok']}/{total['runs_valid']}"
                       + (f" | {sum(g['right'] for g in theirs.values())}/{sum(g['cases'] for g in theirs.values())}"
                          if theirs else ""))
        out.append("")
    cases = per_case(rows)
    hop_count: dict = {}
    for entry in cases.values():
        for hop in entry["hops"]:
            hop_count[hop] = hop_count.get(hop, 0) + 1
    out.append("## Where the failing runs broke (counted per failing run)")
    out.append("")
    out.append(", ".join(f"{hop}: {n}" for hop, n in sorted(hop_count.items(), key=lambda kv: -kv[1])) or "none")
    harness = sum(e["harness"] for e in cases.values())
    out.append(f"\nharness errors (replayed or left): {harness}")
    return "\n".join(out) + "\n"


def failing_text(rows: list[dict], runs: int, split: str = "dev") -> str:
    """The failing turns of the dev cases that are not right in all runs: case, group, turn, hop, what failed."""
    out = []
    for row in sorted(rows, key=lambda r: (r["case_id"], r["run_index"])):
        if row["status"] != "failed" or (split != "all" and row["split"] != split):
            continue
        turn = row["turns"][row["failed_turn"]]
        out.append(f"{row['case_id']} [{row['group']}] run {row['run_index'] + 1} turn {row['failed_turn']} "
                   f"({row['failed_hop']}): {turn['user']!r}: {turn.get('error', '')}")
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# The command
# --------------------------------------------------------------------------- #

def add_arguments(sub) -> None:
    cmd = sub.add_parser("conversations", help="the conversation suite (scripted chats through the real chat API)")
    cmd.add_argument("--runs", type=int, default=3)
    cmd.add_argument("--group", action="append", help="only this group (repeatable); reuse-dialogues, reuse-replay, reuse-e2e")
    cmd.add_argument("--split", choices=["dev", "heldout", "all"], default="dev")
    cmd.add_argument("--case", action="append", help="only this case id (repeatable)")
    cmd.add_argument("--name", help="run name (rows under $LODESTAR_WORK/e2e/conversations/<name>/)")
    cmd.add_argument("--workers", type=int, default=4, help="chats played at the same time (each has its own frontend code process)")
    cmd.add_argument("--no-reuse", action="store_true", help="only the suite's own files")
    cmd.add_argument("--report", metavar="NAME", help="print the report of a run (with --vs NAME2 to compare)")
    cmd.add_argument("--vs")
    cmd.add_argument("--failing", action="store_true", help="with --report: list the failing dev turns")
    cmd.add_argument("--check", action="store_true", help="parse every case and list the counts; no stack, no hub")
    cmd.add_argument("--list", action="store_true", help="list the cases that would run")


def run_dir(settings: Settings, name: str) -> Path:
    return settings.work / "e2e" / "conversations" / name


def command(args, settings: Settings, stack_env, commits) -> int:
    if args.report:
        folder = run_dir(settings, args.report)
        meta = json.loads((folder / "meta.json").read_text()) if (folder / "meta.json").exists() else {}
        rows = load_rows(folder)
        other = load_rows(run_dir(settings, args.vs)) if args.vs else None
        runs = meta.get("runs") or max(r["run_index"] for r in rows) + 1
        print(report_text(rows, runs, other, args.report))
        if args.failing:
            print(failing_text(rows, runs, args.split))
        return 0
    cases, skipped = load_all(settings, reuse=not args.no_reuse)
    if args.check or args.list:
        by_group: dict = {}
        for case in cases:
            entry = by_group.setdefault(case.group, [0, 0, 0])
            entry[0] += 1
            entry[1] += case.split == "dev"
            entry[2] += len(case.turns)
        for group, (n, dev, turns) in sorted(by_group.items()):
            print(f"{group}: {n} cases ({dev} dev, {n - dev} held-out), {turns} turns")
        print(f"all: {len(cases)} cases, {sum(len(c.turns) for c in cases)} turns; left out of the reused sets "
              f"(a hand-edited query or planted tag search): {len(skipped)}")
        lacking = missing_final_checks(cases)
        if lacking:
            print(f"WITHOUT a final query check: {', '.join(lacking)}")
        if args.list:
            for case in select(cases, args.group, args.split, args.case):
                print(f"{case.id}\t{case.group}\t{case.split}\t{len(case.turns)} turns")
        return 1 if lacking else 0
    return run_command(args, settings, cases, stack_env, commits)


def run_command(args, settings, cases, stack_env, commits) -> int:
    from .frontend import FrontendBridge
    from .geocode import GeocodeCache
    chosen = select(cases, args.group, args.split, args.case)
    if not chosen:
        raise SystemExit("no case selected")
    env = stack_env()
    db = (env.get("osmquery") or {}).get("DATABASE_NAME")
    if db is None:
        raise SystemExit("the query API container is not running: start the stack with ./bench stack up")
    name = args.name or time.strftime("%Y%m%d-%H%M%S")
    folder = run_dir(settings, name)
    folder.mkdir(parents=True, exist_ok=True)
    meta_path = folder / "meta.json"
    meta = {"name": name, "runs": args.runs, "split": args.split, "groups": args.group, "db": db, "stack": env,
            "commits": commits(settings), "cases": [c.id for c in chosen],
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    meta_path.write_text(json.dumps(meta, indent=1, ensure_ascii=False))
    chat = chat_modules(settings)
    descriptors = chat.descriptors.get_descriptors()
    geocoder = GeocodeCache(settings.geocode_dir)
    bridges: list = []

    def make_hops():
        bridge = FrontendBridge(settings, log_file=folder / f"node-{len(bridges)}.log")
        bridge.start()
        bridges.append(bridge)
        return SuiteHops(settings, bridge, geocoder), bridge.close

    clock = time.monotonic()
    try:
        totals = run_suite(chosen, args.runs, folder / "rows.jsonl", make_hops, descriptors, workers=args.workers)
    finally:
        for bridge in bridges:
            bridge.close()
    meta["seconds"] = round(time.monotonic() - clock, 1)
    meta["totals"] = totals
    meta["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    meta_path.write_text(json.dumps(meta, indent=1, ensure_ascii=False))
    print(report_text(load_rows(folder), args.runs, None, name))
    print(f"written to {folder}")
    return 0
