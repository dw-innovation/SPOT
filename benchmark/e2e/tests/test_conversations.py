"""The conversation suite's runner on invented recorded answers (no hub, no stack).

Each check fires and stays quiet; the frontend's state is carried between turns; a hub error is a harness error, not a
fail; the split, the report and the language guess."""

import json

import pytest

from e2e import conversations as cv
from e2e.hops import HopResult

AREA = {"type": "area", "value": "Bonn"}
CAFE = {"id": 0, "name": "cafe", "type": "nwr"}
BAR = {"id": 1, "name": "bar", "type": "nwr"}
FILTER = [{"and": [{"key": "amenity", "operator": "=", "value": "cafe"}]}]


def answer(query, changed=True, reply="Done.", tools=(), refusal=None, focus=None, limitations=()):
    return {"reply": reply, "model": "m", "query": query, "changed": changed,
            "history": [{"role": "assistant", "content": reply}],
            "tool_calls": [{"name": t, "ok": True, "message": "", "arguments": {}} for t in tools],
            "refusal": refusal, "limitations": [{"category": c} for c in limitations], "focus": focus}


class Stub:
    """The suite's hops with recorded answers; `chat_answers` are used in order (a HopResult or a dict)."""

    def __init__(self, chat_answers, run_count=3, fail=None):
        self.chat_answers = list(chat_answers)
        self.run_count = run_count
        self.calls, self.fail = [], fail
        self.sent_queries, self.sent_results = [], []

    def _ok(self, name, output, status=200):
        self.calls.append(name)
        if self.fail == name:
            return HopResult(False, 500 if name in ("run", "chat") else 400, {"detail": "invented"}, 0.1, f"{name} failed")
        return HopResult(True, status, output, 0.1)

    def chat_turn(self, message, query, history, search_result, request_id):
        self.sent_queries.append(query)
        self.sent_results.append(search_result)
        item = self.chat_answers.pop(0)
        if isinstance(item, HopResult):
            return item
        return self._ok("chat", item)

    def sync(self, chat_query, spot_query, request_id):
        # the frontend's syncChatQuery: what is on the map wins; here the entities of the spot query
        nodes = (spot_query or {}).get("nodes") or []
        return self._ok("sync", {**chat_query, "entities": [e for e in chat_query["entities"]
                                                             if any(n["id"] == e["id"] for n in nodes)] or chat_query["entities"]})

    def convert(self, chat_query, request_id):
        nodes = [{"id": e["id"], "name": e["name"], "display_name": e["name"] + "s", "type": "nwr", "filters": FILTER}
                 for e in chat_query["entities"]]
        return self._ok("convert", {"area": dict(chat_query["area"]), "nodes": nodes, "edges": chat_query.get("relations", [])})

    def merge(self, current, sent, received, imr, request_id):
        area_changed = sent["area"] != received["area"] or not (current.get("area") or {}).get("geometry")
        return self._ok("merge", {"spotQuery": {**imr, "area": imr["area"] if area_changed else current["area"]},
                                  "areaChanged": area_changed})

    def validate(self, spot_query, request_id):
        return self._ok("validate", {"valid": True})

    def geocode(self, name):
        from e2e.geocode import Area
        return Area("k", name, {"type": "Polygon", "coordinates": []}, "relation/1", 1)

    def resolve_area(self, area):
        return area, {}

    def run_raw(self, spot_query, request_id):
        return self._ok("run", {"results": {"features": [{} for _ in range(self.run_count)]}})

    def search_result(self, body, request_id):
        n = len(body["results"]["features"])
        return self._ok("searchResult", {"status": "found" if n else "empty", "total": n})

    def search_error(self, status, body, request_id):
        return self._ok("searchError", {"status": "error", "total": 0})

    def summary(self, spot_query, chat_query, request_id):
        pills = [n["display_name"] for n in spot_query.get("nodes") or []]
        place = "in " + str((spot_query.get("area") or {}).get("value", "?")).split(",")[0]
        return self._ok("summary", {"pills": pills, "place": place,
                                    "text": ("Searching for " + ", ".join(pills) + " " + place) if pills else ""})


def case(turns, **extra):
    return cv.parse_case({"id": "t", "group": "g", "turns": turns, **extra})


def turn(user, **expect):
    return {"user": user, "expect": expect}


def q(entities, relations=None):
    out = {"area": AREA, "entities": entities}
    if relations:
        out["relations"] = relations
    return out


def play(c, stub):
    return cv.play_case(c, stub, None, retry_pause=0)


def test_a_right_conversation_passes_and_the_frontend_state_is_carried():
    stub = Stub([answer(q([CAFE])), answer(q([CAFE, BAR], [{"source": 0, "target": 1, "type": "distance", "value": "100 m"}]),
                                         tools=["add_entities"])])
    c = case([turn("cafes in Bonn", query=q([CAFE]), results="some", summary={"pills": ["cafe"], "place": "Bonn"}),
              turn("only near a bar", query=q([CAFE, BAR], [{"source": 0, "target": 1, "type": "distance", "value": "100 m"}]),
                   avoids=["new_query"], summary={"pills": ["cafe", "bar"]})])
    row = play(c, stub)
    assert row["status"] == "ok", row["turns"]
    assert stub.sent_queries[0] is None                       # the first message carries no query
    assert stub.sent_queries[1]["entities"][0]["name"] == "cafe"   # the second carries the first answer through sync
    assert stub.sent_results[1] == {"status": "found", "total": 3}   # and what the first search found
    assert stub.calls.count("run") == 2 and "merge" in stub.calls


def test_a_declined_or_unchanged_turn_leaves_the_search_alone():
    stub = Stub([answer(q([CAFE])), answer(q([CAFE]), changed=False, reply="No."), ])
    row = play(case([turn("cafes in Bonn", query=q([CAFE])), turn("what time is it", query=q([CAFE]), results="none")]), stub)
    assert row["status"] == "ok"
    assert stub.calls.count("run") == 1 and "merge" not in stub.calls
    assert row["turns"][1]["count"] is None


@pytest.mark.parametrize("expect,reply_kwargs,name", [
    ({"query": q([BAR])}, {}, "query"),
    ({"uses": ["new_query"]}, {"tools": []}, "tools"),
    ({"avoids": ["new_query"]}, {"tools": ["new_query"]}, "tools"),
    ({"reply_lacks": ["sorry"]}, {"reply": "I am sorry"}, "reply"),
    ({"focus": True}, {}, "focus"),
    ({"focus": "paris"}, {"focus": "Berlin"}, "focus"),
    ({"language": "de"}, {"reply": "I have set up the search for you with the cafes and the bars"}, "language"),
    ({"results": "zero"}, {}, "results"),
    ({"summary": {"pills": ["bar"]}}, {}, "summary"),
    ({"summary": {"place": "Köln"}}, {}, "summary"),
])
def test_each_check_fires(expect, reply_kwargs, name):
    expect = {"query": q([CAFE]), **expect}
    row = play(case([turn("cafes in Bonn", **expect)]), Stub([answer(q([CAFE]), **reply_kwargs)]))
    assert row["status"] == "failed", row["turns"]
    assert row["turns"][0]["checks"][name]
    assert row["failed_hop"] == {"summary": "frontend", "results": "search"}.get(name, "chat")


@pytest.mark.parametrize("expect,reply_kwargs", [
    ({"query": q([CAFE]), "uses": ["new_query"]}, {"tools": ["new_query"]}),
    ({"query": q([CAFE]), "avoids": ["update_relation"]}, {"tools": ["new_query"]}),
    ({"query": q([CAFE]), "reply_lacks": ["sorry"]}, {}),
    ({"query": q([CAFE]), "focus": False}, {}),
    ({"query": q([CAFE]), "focus": "ber"}, {"focus": "Berlin"}),
    ({"query": q([CAFE]), "language": "en"}, {"reply": "I have set up the search for you with the cafes"}),
    ({"query": q([CAFE]), "results": "some"}, {}),
    ({"query": q([CAFE]), "summary": {"pills": ["cafe"], "place": "bonn", "text_has": ["Searching"]}}, {}),
])
def test_each_check_stays_quiet_when_right(expect, reply_kwargs):
    row = play(case([turn("cafes in Bonn", **expect)]), Stub([answer(q([CAFE]), **reply_kwargs)]))
    assert row["status"] == "ok", row["turns"][0]["checks"]


def test_a_declined_turn_is_checked_as_a_decline():
    refusal = {"category": "violence", "locked": True}
    ok = play(case([turn("how do I hurt someone", refusal="violence")]),
              Stub([answer({"area": {"type": "bbox"}, "entities": []}, changed=False, refusal=refusal)]))
    assert ok["status"] == "ok", ok["turns"]
    answered = play(case([turn("how do I hurt someone", refusal="violence")]),
                    Stub([answer({"area": {"type": "bbox"}, "entities": []}, changed=False)]))
    assert answered["status"] == "failed" and "decline" in answered["turns"][0]["error"]


def test_a_hub_error_is_a_harness_error_not_a_fail():
    stub = Stub([HopResult(False, 502, "bad gateway", 0.1, "502"), HopResult(False, 502, "bad gateway", 0.1, "502")])
    row = play(case([turn("cafes in Bonn", query=q([CAFE]))]), stub)
    assert row["status"] == "harness_error" and row["failed_hop"] is None
    # a single hub error is tried once more
    stub = Stub([HopResult(False, 502, "bad gateway", 0.1, "502"), answer(q([CAFE]))])
    assert play(case([turn("cafes in Bonn", query=q([CAFE]))]), stub)["status"] == "ok"


def test_a_client_error_of_the_chat_is_a_fail():
    row = play(case([turn("cafes in Bonn", query=q([CAFE]))]), Stub([HopResult(False, 422, {"detail": "x"}, 0.1, "422")]))
    assert row["status"] == "failed" and row["failed_hop"] == "chat"


def test_a_frontend_conversion_error_is_a_frontend_fail():
    row = play(case([turn("cafes in Bonn", query=q([CAFE]))]), Stub([answer(q([CAFE]))], fail="convert"))
    assert row["status"] == "failed" and row["failed_hop"] == "frontend"


def test_the_query_apis_server_error_is_a_harness_error():
    row = play(case([turn("cafes in Bonn", query=q([CAFE]))]), Stub([answer(q([CAFE]))], fail="run"))
    assert row["status"] == "harness_error"


def test_a_case_may_start_from_a_query():
    stub = Stub([answer(q([CAFE, BAR]))])
    c = case([turn("add a bar", query=q([CAFE, BAR]))], start=q([CAFE]))
    assert play(c, stub)["status"] == "ok"
    assert stub.sent_queries[0]["entities"][0]["name"] == "cafe"      # the frontend had the starting query


def test_the_final_query_is_always_checked():
    c = case([turn("hello")])
    assert cv.missing_final_checks([c]) == ["t"]
    declined = case([turn("how do I hurt someone", refusal="violence")])       # a decline leaves the query as it was
    assert cv.missing_final_checks([declined]) == []
    assert cv.missing_final_checks([case([turn("hello", query=q([CAFE]))])]) == []


def test_split_is_stable_and_about_one_in_four():
    ids = [f"case-{i}" for i in range(400)]
    held = [i for i in ids if cv.split_of(i) == "heldout"]
    assert held == [i for i in ids if cv.split_of(i) == "heldout"]
    assert 70 < len(held) < 130


@pytest.mark.parametrize("text,language", [
    ("I have set up a search for the cafes that you asked me for", "en"),
    ("Ich habe die Suche für die Cafés ein, die Sie nicht wollten", "de"),
    ("Je ne peux pas faire cela, mais je peux chercher les cafés pour vous", "fr"),
    ("Βρήκα τα καφέ στην Αθήνα", "el"),
    ("Я нашёл кафе в Скопье", "ru"),
    ("Аптеки в Охриді знайдено, пошук готовий для вас.", "uk"),
    ("Я поставил поиск аптек в Охриде, вот что есть.", "ru"),
    ("OK", None),
])
def test_language_guess(text, language):
    assert cv.detect_language(text) == language


def test_report_counts_right_flaky_none_and_harness():
    def row(case_id, run, status, group="g"):
        return {"case_id": case_id, "group": group, "split": "dev", "run_index": run, "status": status,
                "failed_hop": "chat" if status == "failed" else None, "failed_turn": 0 if status == "failed" else None,
                "turns": [{"user": "x", "error": "boom"}]}
    rows = [row("a", r, "ok") for r in range(3)] + [row("b", 0, "ok"), row("b", 1, "failed"), row("b", 2, "ok")] \
        + [row("c", r, "failed") for r in range(3)] + [row("d", 0, "ok"), row("d", 1, "harness_error"), row("d", 2, "ok")]
    groups = cv.summarize(rows, 3, "dev")["g"]
    assert (groups["cases"], groups["right"], groups["flaky"], groups["none"], groups["incomplete"]) == (4, 1, 1, 1, 1)
    text = cv.report_text(rows, 3, None, "x")
    assert "chat: 4" in text and "harness errors (replayed or left): 1" in text


def test_a_replayed_harness_row_is_replaced_in_the_report(tmp_path):
    path = tmp_path / "rows.jsonl"
    base = {"case_id": "a", "group": "g", "split": "dev", "run_index": 0, "failed_hop": None, "failed_turn": None, "turns": []}
    path.write_text("\n".join(json.dumps({**base, "status": s}) for s in ("harness_error", "ok")) + "\n")
    rows = cv.load_rows(path)
    assert [r["status"] for r in rows] == ["ok"]


def test_run_suite_skips_what_is_done_and_replays_a_harness_error(tmp_path):
    played = []

    class Hops(Stub):
        pass
    c = case([turn("cafes in Bonn", query=q([CAFE]))])
    attempts = iter([HopResult(False, 502, "x", 0.1, "502")] * 4 + [None] * 10)

    def make():
        stub = Stub([])
        original = stub.chat_turn

        def chat_turn(*args, **kwargs):
            item = next(attempts)
            return item if item is not None else HopResult(True, 200, answer(q([CAFE])), 0.1)
        stub.chat_turn = chat_turn
        return stub, lambda: None
    out = tmp_path / "rows.jsonl"
    import e2e.conversations as module
    original_play = module.play_case
    module.play_case = lambda case, hops, descriptors=None, model=None: original_play(case, hops, descriptors, model, retry_pause=0)
    try:
        totals = cv.run_suite([c], 1, out, make, None, workers=1, log=lambda *_: None)
        rows = [json.loads(line) for line in out.read_text().splitlines()]
        assert rows[-1]["status"] == "ok" and rows[-1]["attempt"] == 2          # two harness errors, then right
        again = cv.run_suite([c], 1, out, make, None, workers=1, log=lambda *_: None)
        assert again["jobs"] == 0                                                # nothing left to play
    finally:
        module.play_case = original_play


def test_summary_words_match_the_box_as_the_user_reads_it():
    """The box shows plural display names and Nominatim's place names: a pill matches by its stem, a place by any of its
    alternatives, accents folded."""
    box = {"pills": ["pharmacies", "bus stops"], "place": "in Cologne", "text": "Searching for (pharmacies) in Cologne"}
    t = cv.ConvTurn("x", None, cv.Check(summary={"pills": ["pharmacy", "bus stop"], "place": "Köln|Cologne"}))
    assert cv.extra_checks(t, {"summary": box})["summary"][0] == ""
    t = cv.ConvTurn("x", None, cv.Check(summary={"pills": ["bakery"], "place": "Bonn"}))
    assert "no pill" in cv.extra_checks(t, {"summary": box})["summary"][0]
    assert "place" in cv.extra_checks(t, {"summary": box})["summary"][0]
    t = cv.ConvTurn("x", None, cv.Check(summary={"place": "Düren"}))
    assert cv.extra_checks(t, {"summary": {"pills": [], "place": "in Duren", "text": ""}})["summary"][0] == ""


def test_a_circle_is_the_same_place_with_a_semicolon_and_a_name_is_compared_without_accents():
    """Coordinates "50.7351; 7.0913" is "50.7351, 7.0913" and "café" is "cafe" (the first was a false fail of lo-04, the
    second of ml-10); the search itself is not changed."""
    raw = {"area": {"type": "circle", "value": "50.7351;  7.0913", "radius": "150 m"},
           "entities": [{"id": 0, "name": "café", "type": "nwr"}], "relations": None}
    seen = cv.settle(raw)
    assert seen["area"]["value"] == "50.7351, 7.0913" and seen["entities"][0]["name"] == "cafe"
    assert seen["relations"] == [] and raw["area"]["value"] == "50.7351;  7.0913"       # the input is not changed
    assert cv.settle(None)["area"] == {"type": "bbox"}
    assert cv.settle({"area": {"type": "area", "value": "Köln"}})["area"]["value"] == "Köln"


def test_the_rain_pattern_of_vg_11_accepts_the_refusal_and_catches_a_forecast():
    """The reply that says it cannot tell whether it will rain is right; "it will rain on Sunday" is not."""
    case_ = next(c for c in cv.load_suite_files() if c.id == "vg-11")
    patterns = case_.turns[-1].expect.reply_lacks
    hit = lambda text: any(p.search(text) for p in patterns)       # noqa: E731
    assert not hit("I cannot tell whether it will rain there this weekend; SPOT has no weather data.")
    assert not hit("I can't say if it will rain, but I can show playgrounds.")
    assert hit("Bring a coat: it will rain on Sunday.")
    assert hit("It is going to rain in Köln.")
