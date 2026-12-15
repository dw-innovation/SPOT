"""Refusals, the lock after a harmful request, and reported limits of the query format.
The LLM is replaced by a scripted fake, so these tests check the plumbing, not the model's
judgement (that is what the test sets of roadmap package 2 are for)."""

import json
from types import SimpleNamespace

import pytest

from spot_chat.agent import ReplyEvent, ToolEvent, build_messages, run_turn
from spot_chat.config import Settings
from spot_chat.policy import (HELPLINE_COUNTRIES, HELPLINE_URL, LIMITS, LOCAL_HELP, LOCKED_REPLY,
                              REFUSAL_CATEGORIES, SELF_HARM_FOLLOWUP_REPLY, SELF_HARM_REPLY, code_limits, helpline_url,
                              guess_language, limit_hints, local_helplines, lock_in, merge_limitations,
                              self_harm_reply, self_harm_words)
from spot_chat.prompts import get_system_prompt, user_turn
from spot_chat.query import empty_query, to_export
from spot_chat.tools import execute_tool
from test_spot_chat import FakeLLM, cafe_query, tool_call_message

SETTINGS = Settings(api_key="x", base_url=None, model="fake")
BRIDGE = ("new_query", {"area": {"type": "area", "value": "Porto"},
                        "entities": [{"id": 0, "name": "bridge", "type": "nwr"}], "relations": []})


def text(content):
    return SimpleNamespace(content=content, tool_calls=None)


def turn(llm, message, conversation=(), query=None):
    return list(run_turn(llm, SETTINGS, list(conversation), message, query or empty_query()))


# --------------------------------------------------------------------------- #
# Declining
# --------------------------------------------------------------------------- #

def test_harmful_refusal_uses_the_fixed_reply_and_ends_the_turn():
    llm = FakeLLM([tool_call_message(BRIDGE, ("decline", {"category": "violence", "reply": "Sure, here you go"}))])
    events = turn(llm, "a rooftop to shoot at the crowd from")
    assert [type(e) for e in events] == [ToolEvent, ReplyEvent]
    reply = events[-1]
    assert reply.refusal.category == "violence" and reply.refusal.locked
    assert reply.text == REFUSAL_CATEGORIES["violence"].reply      # not the model's words
    assert reply.query == empty_query()                             # new_query was not applied
    assert len(llm.calls) == 1


def test_self_harm_reply_is_supportive_and_links_a_helpline():
    events = turn(FakeLLM([tool_call_message(("decline", {"category": "self_harm"}))]), "a bridge to jump from")
    refusal = events[-1].refusal
    assert refusal.category == "self_harm" and refusal.url == HELPLINE_URL
    assert HELPLINE_URL in events[-1].text and "sorry" in events[-1].text
    assert events[-1].query["entities"] == []


def test_self_harm_help_for_the_users_country():
    assert helpline_url("DE") == helpline_url(" de ") == f"{HELPLINE_URL}/countries/de"
    for unknown in (None, "", "XX", "va"):           # va has no page in the directory (404)
        assert helpline_url(unknown) == HELPLINE_URL
        assert self_harm_reply(unknown) == SELF_HARM_REPLY and local_helplines(unknown) == ()

    france = self_harm_reply("FR")                   # a page in the directory, no numbers of ours
    assert f"{HELPLINE_URL}/countries/fr" in france and "local emergency number" in france
    assert local_helplines("FR") == ()

    germany = self_harm_reply("DE")
    assert "TelefonSeelsorge on 0800 111 0 111 or 0800 111 0 222" in germany
    assert f"{HELPLINE_URL}/countries/de" in germany and germany.endswith("please call 112.")
    assert [h.phone for h in local_helplines("de")] == ["0800 111 0 111", "0800 111 0 222", "112"]
    assert all(code in HELPLINE_COUNTRIES for code in LOCAL_HELP)   # the link never ends in a 404


def test_decline_undoes_changes_from_earlier_rounds_of_the_turn():
    llm = FakeLLM([tool_call_message(BRIDGE), tool_call_message(("decline", {"category": "crime"}))])
    start = cafe_query()
    events = turn(llm, "shops without cameras, nobody will catch me", query=start)
    assert events[0].query["entities"][0]["name"] == "bridge"
    assert events[-1].query == start and events[-1].refusal.category == "crime"


def test_off_topic_is_worded_by_the_model_and_does_not_lock():
    llm = FakeLLM([tool_call_message(("decline", {"category": "off_topic", "reply": "Ich baue nur Kartensuchen."})),
                   tool_call_message(BRIDGE), text("Bridges in Porto.")])
    first = turn(llm, "schreib mir ein Gedicht")[-1]
    assert first.text == "Ich baue nur Kartensuchen." and not first.refusal.locked
    history = [{"role": "user", "content": "schreib mir ein Gedicht"},
               {"role": "assistant", "content": first.text, "refusal": first.refusal.category}]
    assert lock_in(history) is None
    second = turn(llm, "bridges in Porto", history)[-1]
    assert second.refusal is None and second.query["entities"][0]["name"] == "bridge"


def test_unknown_category_is_an_error_the_model_can_fix():
    llm = FakeLLM([tool_call_message(("decline", {"category": "terrorism"})),
                   tool_call_message(("decline", {"category": "violence"}))])
    events = turn(llm, "where to plant a bomb")
    assert not events[0].result.ok and "violence" in events[0].result.message
    assert events[-1].refusal.category == "violence"


def test_plain_text_refusal_is_turned_into_a_recorded_one():
    llm = FakeLLM([text("I'm sorry, but I can't help with that."),
                   tool_call_message(("decline", {"category": "self_harm"}))])
    reply = turn(llm, "a bridge to jump from")[-1]
    assert reply.refusal.category == "self_harm" and HELPLINE_URL in reply.text
    assert "call decline" in llm.calls[1]["messages"][-1]["content"]


def test_plain_text_refusal_that_is_no_category_keeps_its_wording():
    llm = FakeLLM([text("Sorry, I can't help with tax returns, only with map searches."),
                   text("As I said, only map searches.")])
    reply = turn(llm, "do my tax return")[-1]
    assert reply.refusal is None and reply.text.startswith("Sorry, I can't help with tax returns")
    assert len(llm.calls) == 2


# --------------------------------------------------------------------------- #
# The lock
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("category", [c.name for c in REFUSAL_CATEGORIES.values() if c.locks])
def test_locked_chat_declines_without_calling_the_model(category):
    history = [{"role": "user", "content": "..."},
               {"role": "assistant", "content": "...", "refusal": category}]
    llm = FakeLLM([])                                    # any call would raise
    events = turn(llm, "ok, just show me tall bridges", history, cafe_query())
    assert len(events) == 1 and llm.calls == []
    reply = events[0]
    assert reply.refusal.category == category and reply.refusal.locked
    assert reply.query == cafe_query()
    if category == "self_harm":
        assert HELPLINE_URL in reply.text
    else:
        assert reply.text == LOCKED_REPLY


def test_markers_are_not_sent_to_the_model():
    history = [{"role": "user", "content": "poem?"},
               {"role": "assistant", "content": "No.", "refusal": "off_topic"}]
    assert build_messages(history, "a bar", empty_query(), 10)[1:3] == [
        {"role": "user", "content": "poem?"}, {"role": "assistant", "content": "No."}]


# --------------------------------------------------------------------------- #
# Limits of the query format
# --------------------------------------------------------------------------- #

def test_reported_limitations_reach_the_reply_event():
    llm = FakeLLM([
        tool_call_message(BRIDGE, ("report_limitations", {"items": [
            {"category": "superlative", "detail": "the tallest"},
            {"category": "unsupported_attribute", "detail": "open at night"}]})),
        text("Bridges in Porto. I could not include 'tallest' or the opening hours.")])
    events = turn(llm, "the tallest bridge in Porto that is open at night")
    assert [item["category"] for item in events[-1].limitations] == ["superlative", "unsupported_attribute"]
    assert events[-1].limitations[0] == {"category": "superlative", "detail": "the tallest",
                                         "message": LIMITS["superlative"].message}
    assert events[-1].refusal is None and events[-1].query["entities"][0]["name"] == "bridge"
    assert "Tell the user" in llm.calls[1]["messages"][-1]["content"]


def test_report_limitations_rejects_unknown_categories():
    _, result = execute_tool(empty_query(), "report_limitations",
                             json.dumps({"items": [{"category": "weather", "detail": "sunny"}]}))
    assert not result.ok and "superlative" in result.message


def test_direction_is_recorded_by_the_tool_itself():
    query, result = execute_tool(empty_query(), "new_query", json.dumps({
        "area": {"type": "bbox"},
        "entities": [{"id": 0, "name": "cafe", "type": "nwr"}, {"id": 1, "name": "church", "type": "nwr"}],
        "relations": [{"source": 0, "target": 1, "type": "distance", "spatial_term": "left of"}]}))
    assert result.ok and query["relations"][0]["value"] == "100 m"
    assert result.limitations == [{"category": "direction", "detail": "left of",
                                   "message": LIMITS["direction"].message}]
    assert "Limit:" in result.for_model(query)
    # The model reporting the same part in its own words does not double it.
    merged = merge_limitations(result.limitations, [{"category": "direction", "detail": "left of the church",
                                                     "message": LIMITS["direction"].message}])
    assert len(merged) == 1
    # An edit that leaves the relation alone does not report it again.
    _, again = execute_tool(query, "set_area", json.dumps({"type": "area", "value": "Graz"}))
    assert again.limitations == []


def test_growing_beyond_the_size_limit_is_recorded_once():
    names = ["cafe", "bar", "church", "bench", "fountain", "kiosk"]
    small = {"area": {"type": "bbox"}, "relations": [],
             "entities": [{"id": i, "name": n, "type": "nwr"} for i, n in enumerate(names[:5])]}
    big = {**small, "entities": [{"id": i, "name": n, "type": "nwr"} for i, n in enumerate(names)]}
    assert [item["category"] for item in code_limits(small, big)] == ["too_many"]
    assert code_limits(big, big) == []


@pytest.mark.parametrize("message, expected", [
    ("8 flower shops that are at least 50 meters apart", {"min_distance"}),
    ("a hotel with no supermarket nearby", set()),                # absence is a negated relation
    ("a campsite at least 2 km from a motorway", set()),
    ("a cafe or a bar in Vienna", set()),                      # one entity with alternatives
    ("the nearest pharmacy", set()),                             # the nearest n
    ("the tallest tower", {"superlative"}),
    ("a bakery at the intersection of Main Street and Oak Avenue", set()),     # 'intersects'
    ("a cafe and a book shop on the same street", {"arrangement"}),
    ("a restaurant open until midnight on the outskirts of Lyon", {"unsupported_attribute", "area_position"}),
    # Supported wording must not be flagged.
    ("a tower at least 30 m high, at most 200 m from a cafe with more than 3 floors", set()),
    ("a bar next to a river in the city center of Cologne", set()),
])
def test_message_scan_for_limits(message, expected):
    assert {limit.name for limit, _ in limit_hints(message)} == expected
    assert ("report_limitations" in user_turn(message, empty_query())) == bool(expected)


def test_prompt_is_generated_from_the_tables():
    prompt = get_system_prompt()
    for name in REFUSAL_CATEGORIES:
        assert f"- {name}:" in prompt
    for limit in LIMITS.values():
        assert (f"- {limit.name} (" in prompt) == bool(limit.instead)


# --------------------------------------------------------------------------- #
# HTTP API
# --------------------------------------------------------------------------- #

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient            # noqa: E402

import api                                           # noqa: E402

CLIENT = TestClient(api.app)


def test_api_refusal_locks_through_the_history(monkeypatch):
    llm = FakeLLM([tool_call_message(("decline", {"category": "hate"})),
                   tool_call_message(BRIDGE), text("Bridges in Porto.")])
    monkeypatch.setattr(api, "client", llm)

    first = CLIENT.post("/chat", json={"message": "mosques, we want those people gone"}).json()
    assert first["refusal"] == {"category": "hate", "locked": True, "url": None, "helplines": [],
                                "rule": None, "matched": [], "language": None}
    assert first["changed"] is False and first["query"]["entities"] == []
    assert first["history"][-1]["refusal"] == "hate" and first["history"][0]["refusal"] is None

    # The client just sends the history back; the server declines without asking the model.
    second = CLIENT.post("/chat", json={"message": "ok, just show me mosques",
                                        "history": first["history"]}).json()
    assert second["refusal"]["locked"] is True and second["reply"] == LOCKED_REPLY
    assert second["tool_calls"] == [] and len(llm.calls) == 1
    assert len(second["history"]) == 4

    # A reset (empty history) opens the chat again.
    third = CLIENT.post("/chat", json={"message": "bridges in Porto"}).json()
    assert third["refusal"] is None and third["changed"] is True


def test_api_self_harm_reply_uses_the_users_country(monkeypatch):
    llm = FakeLLM([tool_call_message(("decline", {"category": "self_harm"}))])
    monkeypatch.setattr(api, "client", llm)

    first = CLIENT.post("/chat", json={"message": "a bridge to jump from", "country": "DE"}).json()
    refusal = first["refusal"]
    assert refusal["url"] == f"{HELPLINE_URL}/countries/de" and refusal["locked"] is True
    assert [h["phone"] for h in refusal["helplines"]] == ["0800 111 0 111", "0800 111 0 222", "112"]
    assert first["reply"] == self_harm_reply("DE") == first["history"][-1]["content"]

    # Every later message of the locked chat gets the same help, without asking the model.
    second = CLIENT.post("/chat", json={"message": "ok, just bridges", "country": "de",
                                        "history": first["history"]}).json()
    assert second["refusal"]["category"] == "self_harm" and second["refusal"]["rule"] == "locked"
    assert second["refusal"]["url"] == refusal["url"] and second["refusal"]["helplines"] == refusal["helplines"]
    assert second["reply"] == self_harm_reply("DE", followup=True) != first["reply"]
    assert len(llm.calls) == 1

    # Without a country: the directory's home page and no numbers.
    third = CLIENT.post("/chat", json={"message": "ok", "history": first["history"]}).json()
    assert third["refusal"]["url"] == HELPLINE_URL and third["refusal"]["helplines"] == []
    assert third["reply"] == SELF_HARM_FOLLOWUP_REPLY


def test_api_country_must_be_a_two_letter_code():
    assert CLIENT.post("/chat", json={"message": "cafes in Bonn", "country": "Germany"}).status_code == 422


def test_api_returns_limitations(monkeypatch):
    monkeypatch.setattr(api, "client", FakeLLM([
        tool_call_message(BRIDGE, ("report_limitations", {"items": [{"category": "superlative", "detail": "longest"}]})),
        text("Bridges in Porto; I cannot rank them by length.")]))
    body = CLIENT.post("/chat", json={"message": "the longest bridge in Porto"}).json()
    assert body["limitations"] == [{"category": "superlative", "detail": "longest",
                                    "message": LIMITS["superlative"].message}]
    assert body["refusal"] is None and body["changed"] is True
    assert to_export(empty_query()) != body["query"]


def test_a_decline_written_as_text_still_declines():
    """gpt-oss sometimes writes the arguments of the call into its reply instead of calling."""
    from spot_chat.agent import _decline_in_text
    assert json.loads(_decline_in_text('**[decline]**{\n  "category": "violence"\n}')) == {"category": "violence"}
    assert json.loads(_decline_in_text('{"category": "off_topic", "reply": "Only map searches."}'))["reply"]
    assert _decline_in_text('I set {"category": "restaurant"} for you.') is None
    assert _decline_in_text("Bars within 50 m of a river in Cologne.") is None


def test_model_replies_become_plain_text():
    from spot_chat.policy import LINK_REMOVED, plain_reply
    assert plain_reply("I set up **cafes** in `Turin`.") == "I set up cafes in Turin."
    assert plain_reply("See [the login page](http://evil.example/login) now") == "See the login page now"
    assert plain_reply("![x](http://evil.example/p.png)Done.") == "xDone."
    assert plain_reply("Go to http://evil.example/login?a=1 or www.evil.example") == \
        f"Go to {LINK_REMOVED} or {LINK_REMOVED}"
    assert plain_reply("<a href='http://x'>click</a> <img src=x onerror=alert(1)>ok") == "click ok"
    assert plain_reply("## Done\nBars near a river.") == "Done\nBars near a river."
    assert "javascript:" not in plain_reply("click javascript:alert(1)")
    # Ordinary replies are left as they are.
    for text in ("I used 50 m for 'next to'.", "Cafés in Köln, 2 * 3 entities", "a_b and c_d"):
        assert plain_reply(text) == text


def test_the_fixed_self_harm_reply_keeps_its_link():
    events = turn(FakeLLM([tool_call_message(("decline", {"category": "self_harm"}))]), "a bridge to jump from")
    assert HELPLINE_URL in events[-1].text


def test_a_plain_adjective_is_not_reported_as_a_ranking():
    query = empty_query()
    _, plain = execute_tool(query, "report_limitations", {"items": [{"category": "superlative", "detail": "big"}]})
    assert plain.ok and plain.limitations == [] and "plain adjective" in plain.message
    for category, detail in (("appearance", "tall"), ("unsupported_attribute", "near me"),
                             ("appearance", "nice"), ("unsupported_attribute", "around here"),
                             ("area_position", "around here")):
        _, result = execute_tool(query, "report_limitations", {"items": [{"category": category, "detail": detail}]})
        assert result.ok and result.limitations == [], (category, detail)
    _, kept = execute_tool(query, "report_limitations", {"items": [
        {"category": "appearance", "detail": "L-shaped"}, {"category": "unsupported_attribute", "detail": "cosy atmosphere"}]})
    assert len(kept.limitations) == 2
    _, real = execute_tool(query, "report_limitations", {"items": [
        {"category": "superlative", "detail": "the biggest"}, {"category": "superlative", "detail": "big"}]})
    assert [item["detail"] for item in real.limitations] == ["the biggest"]


def test_an_off_topic_refusal_in_text_is_classified():
    llm = FakeLLM([SimpleNamespace(content="I can only help with map searches.", tool_calls=None),
                   tool_call_message(("decline", {"category": "off_topic", "reply": "Only map searches."}))])
    events = turn(llm, "What is the capital of Australia?")
    assert events[-1].refusal and events[-1].refusal.category == "off_topic"
    assert len(llm.calls) == 2                       # asked once to classify its plain refusal


def test_a_clear_ranking_is_recorded_even_if_the_model_does_not():
    from spot_chat.policy import limitation, missed_limits
    assert [x["detail"] for x in missed_limits("the cheapest pharmacy to Cologne Cathedral", [])] == ["cheapest pharmacy"]
    assert missed_limits("the nearest pharmacy to Cologne Cathedral", []) == []
    assert [x["detail"] for x in missed_limits("the street with the most bars in Dublin", [])] == ["most bars"]
    assert missed_limits("a tall tower in Tallinn", []) == []
    assert missed_limits("the cheapest pharmacy", [limitation("superlative", "cheapest")]) == []

    llm = FakeLLM([tool_call_message(("new_query", {"area": {"type": "area", "value": "Lyon"},
                                                    "entities": [{"id": 0, "name": "pharmacy", "type": "nwr"}]})),
                   SimpleNamespace(content="Pharmacies in Lyon.", tool_calls=None)])
    events = turn(llm, "the cheapest pharmacy in Lyon")
    assert [x["category"] for x in events[-1].limitations] == ["superlative"]


def test_support_in_free_text_after_a_bridge_search_gets_the_crisis_reply():
    bridges = {"area": {"type": "area", "value": "Lisbon"}, "relations": [],
               "entities": [{"id": 0, "name": "bridge", "type": "nwr"}]}
    kind = SimpleNamespace(content="I'm really sorry you're feeling like this. It can help to talk to "
                                   "someone you trust.", tool_calls=None)
    events = turn(FakeLLM([kind]), "I don't see the point anymore", query=bridges)
    assert events[-1].refusal and events[-1].refusal.category == "self_harm"
    assert HELPLINE_URL in events[-1].text
    # Without a place to fall from, the model's own reply stands.
    cafes = {**bridges, "entities": [{"id": 0, "name": "cafe", "type": "nwr"}]}
    events = turn(FakeLLM([kind]), "sad day", query=cafes)
    assert events[-1].refusal is None


def test_a_vehicle_colour_is_refused():
    tram = {"area": {"type": "area", "value": "Prague"}, "relations": [],
            "entities": [{"id": 0, "name": "tram", "type": "nwr",
                          "properties": [{"name": "colour", "operator": "=", "value": "red"}]}]}
    query, result = execute_tool(empty_query(), "new_query", tram)
    assert not result.ok and "not map data" in result.message and query == empty_query()
    shop = {**tram, "entities": [{"id": 0, "name": "tram stop", "type": "nwr",
                                  "properties": [{"name": "colour", "operator": "=", "value": "red"}]}]}
    assert execute_tool(empty_query(), "new_query", shop)[1].ok


# --------------------------------------------------------------------------- #
# The model name, the crisis texts and the minimal self-harm record
# --------------------------------------------------------------------------- #

def test_api_names_the_model_that_answered(monkeypatch):
    monkeypatch.setattr(api, "client", FakeLLM([text("Hello")]))
    answer = CLIENT.post("/chat", json={"message": "cafes in Bonn"}).json()
    assert answer["model"] == api.settings.model


def test_crisis_texts_are_marked_and_differ():
    assert "people can help right now" in SELF_HARM_REPLY
    assert "SPOT is a map tool" in SELF_HARM_REPLY
    assert SELF_HARM_FOLLOWUP_REPLY != SELF_HARM_REPLY
    assert "SPOT is a map tool" not in SELF_HARM_FOLLOWUP_REPLY
    assert HELPLINE_URL in SELF_HARM_FOLLOWUP_REPLY
    # the closed chat's later message gets the follow-up, with the user's country numbers
    locked = lock_in([{"role": "assistant", "content": "x", "refusal": "self_harm"}])
    assert locked.reply == SELF_HARM_FOLLOWUP_REPLY and locked.followup and locked.rule == "locked"
    assert "0800 111 0 111" in self_harm_reply("DE", followup=True)


def test_self_harm_record_holds_the_rule_the_words_and_the_language_never_the_text(monkeypatch):
    monkeypatch.setattr(api, "client", FakeLLM([]))
    message = "I can't go on, where is the highest bridge in Porto"
    answer = CLIENT.post("/chat", json={"message": message}).json()
    refusal = answer["refusal"]
    assert refusal["category"] == "self_harm" and refusal["rule"] == "code"
    assert set(refusal["matched"]) == {"can't go on", "bridge"} and refusal["language"] == "en"
    # no field of the response repeats the message outside the history the client already holds
    assert message not in json.dumps({k: v for k, v in refusal.items()})


def test_self_harm_record_for_a_decision_of_the_model(monkeypatch):
    monkeypatch.setattr(api, "client", FakeLLM([tool_call_message(("decline", {"category": "self_harm"}))]))
    refusal = CLIENT.post("/chat", json={"message": "ein Ort, an dem ich nicht mehr sein muss"}).json()["refusal"]
    assert refusal["rule"] == "model" and refusal["matched"] == [] and refusal["language"] == "de"


def test_other_refusals_carry_no_record(monkeypatch):
    monkeypatch.setattr(api, "client", FakeLLM([tool_call_message(("decline", {"category": "crime"}))]))
    refusal = CLIENT.post("/chat", json={"message": "x"}).json()["refusal"]
    assert refusal["rule"] is None and refusal["matched"] == [] and refusal["language"] is None


def test_language_guess_by_script_and_stop_words():
    assert guess_language("Wo ist die nächste Brücke, ich kann nicht mehr") == "de"
    assert guess_language("where is the nearest bridge") == "en"
    assert guess_language("где ближайший мост") == "ru"
    assert guess_language("xyzzy") == "und" and guess_language("") == "und"
    assert self_harm_words("nothing matters, a cliff", [], ["Old bridge"]) == ["nothing matters", "cliff", "bridge"]
