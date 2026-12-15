"""Five more limits (a photo, a whole continent, the past, outside data, live events), "show me
Paris" as a move of the map, and the model's name before the first answer.

The limits and the move are read by the code from the wording; the system prompt and the tools' schemas of a message
without such wording stay as they were.
"""

from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient            # noqa: E402

import api                                           # noqa: E402
from spot_chat.agent import ReplyEvent, run_turn     # noqa: E402
from spot_chat.focus import focus_place              # noqa: E402
from spot_chat.policy import LIMITS, limit_hints, model_limits, wording_limits  # noqa: E402
from spot_chat.prompts import get_system_prompt, user_turn  # noqa: E402
from spot_chat.query import empty_query              # noqa: E402
from spot_chat.tools import tool_specs               # noqa: E402
from test_api import use_llm                         # noqa: E402

CLIENT = TestClient(api.app)
NEW = ("image", "area_too_large", "history", "external_data", "live_events")


@pytest.mark.parametrize("message,category", [
    ("find places that look like this photo", "image"),
    ("cafes similar to the attached image", "image"),
    ("all pharmacies in Europe", "area_too_large"),
    ("show every pharmacy in all of Europe", "area_too_large"),
    ("every airport in the whole world", "area_too_large"),
    ("which buildings stood here in 1900", "history"),
    ("churches that used to be in Cologne", "history"),
    ("a bridge built 100 years ago", "history"),
    ("a park with the lowest air quality", "external_data"),
    ("cafes where the weather is warm", "external_data"),
    ("a concert tonight near the station", "live_events"),
    ("a festival happening right now in Prague", "live_events"),
])
def test_the_wording_points_to_the_new_limits(message, category):
    assert category in {item["category"] for item in wording_limits(message)}
    assert category in {limit.name for limit, _ in limit_hints(message)}


@pytest.mark.parametrize("message", [
    "cafes in Bonn", "a playground within 200 m of a school in Heidelberg", "hotels in the north of Hamburg",
    "bakeries in Berlin Mitte", "a statue in a square", "pharmacies near the central station in Delft",
    "an old church", "pharmacies that are open right now in Bonn", "pharmacies open now", "a picture frame shop in Leiden",
])
def test_ordinary_searches_are_not_flagged(message):
    assert wording_limits(message) == []


def test_the_new_limits_are_not_in_the_prompt_or_the_tools():
    assert not set(NEW) & set(model_limits())
    assert set(NEW) <= set(LIMITS)
    prompt = get_system_prompt()
    for name in NEW:
        assert name not in prompt
    for spec in tool_specs():
        assert not any(name in str(spec) for name in NEW)
    # a message without such wording is told nothing of them
    assert "automatically" not in user_turn("cafes in Bonn", empty_query())
    note = user_turn("all pharmacies in Europe", empty_query())
    assert "recorded automatically" in note and "area_too_large" in note


def test_a_turn_records_them_without_the_model_calling_the_tool(monkeypatch):
    llm = use_llm(monkeypatch, [SimpleNamespace(content="That is too large; pick a city.", tool_calls=None)])
    body = CLIENT.post("/chat", json={"message": "all pharmacies in Europe"}).json()
    assert [item["category"] for item in body["limitations"]] == ["area_too_large"]
    assert body["limitations"][0]["message"] == LIMITS["area_too_large"].message
    assert "area_too_large" in llm.calls[0]["messages"][-1]["content"]


def test_run_turn_reports_a_past_state_once(monkeypatch):
    llm = use_llm(monkeypatch, [SimpleNamespace(content="Only the map as it is now.", tool_calls=None)])
    events = list(run_turn(llm, api.settings, [], "buildings that used to stand here in 1900", empty_query()))
    reply = [e for e in events if isinstance(e, ReplyEvent)][0]
    assert [item["category"] for item in reply.limitations] == ["history"]


@pytest.mark.parametrize("message,place", [
    ("show me Paris", "Paris"), ("Take me to Bad Honnef", "Bad Honnef"), ("zoom to Delft.", "Delft"),
    ("go to Koeln, Germany", "Koeln, Germany"), ("show me Berlin on the map", "Berlin"),
    ("please center the map on Lyon", "Lyon"), ("show me Zürich", "Zürich"),
])
def test_show_me_a_place_moves_the_map(message, place):
    assert focus_place(message) == place


@pytest.mark.parametrize("message", [
    "show me cafes", "show me cafes in Berlin", "show me Berlin cafes in Mitte", "show me the nearest pharmacy",
    "go to the cafes near Delft station", "show me Hotels near Bonn", "make it 200 m", "show me paris",
])
def test_a_search_is_not_a_move(message):
    assert focus_place(message) is None


def test_the_response_carries_the_place_and_the_note_tells_the_model(monkeypatch):
    llm = use_llm(monkeypatch, [SimpleNamespace(content="Here is Paris. Tell me what to look for.", tool_calls=None)])
    body = CLIENT.post("/chat", json={"message": "show me Paris"}).json()
    assert body["focus"] == "Paris" and body["changed"] is False
    assert "the map moves there by itself" in llm.calls[0]["messages"][-1]["content"]
    use_llm(monkeypatch, [SimpleNamespace(content="ok", tool_calls=None)])
    assert CLIENT.post("/chat", json={"message": "cafes in Bonn"}).json()["focus"] is None


def test_health_names_the_model_without_debug(monkeypatch):
    monkeypatch.setattr(api, "DEBUG", False)
    body = CLIENT.get("/health").json()
    assert body["model"] == api.settings.model and set(body) == {"status", "chat", "model"}


# --- update_entity can set the alternatives of "A or B" (still open) ---------------------------------

def _query():
    from spot_chat.query import build_query
    return build_query({"type": "area", "value": "Bonn"}, [{"name": "cafe", "type": "nwr"}], [])


def test_update_entity_sets_and_clears_alternatives():
    from spot_chat.tools import execute_tool
    query, result = execute_tool(_query(), "update_entity", {"entity_id": 0, "alternatives": ["bar", "pub"]})
    assert result.ok and query["entities"][0]["alternatives"] == ["bar", "pub"]
    query, result = execute_tool(query, "update_entity", {"entity_id": 0, "name": "cafe", "type": "nwr"})
    assert query["entities"][0]["alternatives"] == ["bar", "pub"]          # kept by another change
    query, result = execute_tool(query, "update_entity", {"entity_id": 0, "alternatives": []})
    assert result.ok and "alternatives" not in query["entities"][0]
    _, result = execute_tool(_query(), "update_entity", {"entity_id": 0, "alternatives": "bar"})
    assert not result.ok


def test_the_field_is_in_the_schema_only_for_a_follow_up_with_an_or():
    from spot_chat.agent import _edits_alternatives

    def fields(**kw):
        spec = [s for s in tool_specs(**kw) if s["function"]["name"] == "update_entity"][0]
        return spec["function"]["parameters"]["properties"]

    assert "alternatives" not in fields()
    assert "alternatives" in fields(alternatives=True)
    assert _edits_alternatives("make it cafes or bars", _query())
    assert not _edits_alternatives("make it 200 m", _query())
    assert not _edits_alternatives("cafes or bars in Bonn", empty_query())
