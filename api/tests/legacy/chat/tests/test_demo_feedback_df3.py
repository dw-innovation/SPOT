"""DF3 (the user's test of the demo, 30 Nov 2026): objects "along", "by" or "on the bank of" a river or road in a
named city keep the line as an entity with a distance relation, never contains."""

import copy
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient            # noqa: E402

import api                                           # noqa: E402
from spot_chat.agent import ToolEvent, run_turn   # noqa: E402
from spot_chat.config import Settings                # noqa: E402
from spot_chat.coverage import missing_parts         # noqa: E402
from spot_chat.prompts import shape_hint, user_turn  # noqa: E402
from spot_chat.query import empty_query              # noqa: E402

CLIENT = TestClient(api.app)
SETTINGS = Settings(api_key="x", base_url=None, model="fake")
DEMO_1 = "Show me where 50.935173, 6.953101 is at"
DEMO_2 = "I am looking for bars and cafés along the rhine river in cologne"


class FakeLLM:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.calls.append(copy.deepcopy(kwargs))
        return SimpleNamespace(choices=[SimpleNamespace(message=self.responses.pop(0))])


def _call(name, args):
    return SimpleNamespace(content=None, tool_calls=[
        SimpleNamespace(id="call_0", function=SimpleNamespace(name=name, arguments=json.dumps(args)))])


def _text(text):
    return SimpleNamespace(content=text, tool_calls=None)


_COLOGNE = {"area": {"type": "area", "value": "Cologne"},
            "entities": [{"id": 0, "name": "bar", "type": "nwr"}, {"id": 1, "name": "cafe", "type": "nwr"},
                         {"id": 2, "name": "river", "type": "nwr",
                          "properties": [{"name": "name", "operator": "~", "value": "Rhine"}]}],
            "relations": [{"source": 0, "target": 2, "type": "distance", "value": "200 m"},
                          {"source": 1, "target": 2, "type": "distance", "value": "200 m"}]}


# --- DF3 -----------------------------------------------------------------------------------------------------------

def test_df3_the_note_says_distance_to_the_river_in_a_named_city():
    hint = shape_hint(DEMO_2)
    assert "the river or road is an entity of its own" in hint and "else 200 m" in hint
    assert "Never a contains relation" in hint
    for message in ("cafes by the river in Bonn", "hotels on the banks of the Elbe in Dresden",
                    "restaurants along the coast in Nice"):
        assert "the river or road is an entity of its own" in shape_hint(message), message


def test_df3_a_line_alone_keeps_the_along_area():
    for message in ("cafes along the Rhine", "benches along a path", "a pub by the station in Bonn"):
        assert "the river or road is an entity of its own" not in shape_hint(message), message
    assert "area type 'along'" in shape_hint("cafes along the Rhine")


def test_df3_a_lost_river_is_a_distance_not_contains():
    notes = missing_parts(DEMO_2, {"area": {"type": "area", "value": "Cologne"},
                                   "entities": [{"id": 0, "name": "bar", "type": "nwr"},
                                                {"id": 1, "name": "cafe", "type": "nwr"}], "relations": []})
    assert any("'river'" in n and "distance relation" in n and "not contains" in n for n in notes)


def test_df3_a_river_that_contains_bars_is_caught():
    query = copy.deepcopy(_COLOGNE)
    query["relations"] = [{"source": 2, "target": 0, "type": "contains"}, {"source": 2, "target": 1, "type": "contains"}]
    notes = missing_parts(DEMO_2, query)
    assert sum("contains nothing" in n for n in notes) == 2


def test_df3_along_at_50_m_to_a_river_is_widened():
    query = copy.deepcopy(_COLOGNE)
    for relation in query["relations"]:
        relation.update(value="50 m", spatial_term="along")
    assert any("200 m" in n and "middle line" in n for n in missing_parts(DEMO_2, query))
    assert not any("middle line" in n for n in missing_parts(DEMO_2 + " within 50 m", query))


def test_df3_the_note_is_in_the_user_turn_only_for_such_wording():
    assert "Never a contains relation" in user_turn(DEMO_2, empty_query())
    assert "Never a contains relation" not in user_turn("bars in Cologne", empty_query())


def test_df3_the_tools_run_through():
    events = list(run_turn(FakeLLM([_call("new_query", _COLOGNE), _text("Bars and cafes within 200 m of the Rhine.")]),
                           SETTINGS, [], DEMO_2, empty_query()))
    assert any(isinstance(e, ToolEvent) and e.result.ok for e in events)
    assert events[-1].query["relations"][0]["value"] == "200 m"


def test_df3_the_bank_of_a_line_is_no_object_to_find():
    message = "benches on the bank of the canal in Münster"
    query = {"area": {"type": "area", "value": "Münster"},
             "entities": [{"id": 0, "name": "bench", "type": "nwr"}, {"id": 1, "name": "canal", "type": "nwr"}],
             "relations": [{"source": 0, "target": 1, "type": "distance", "value": "200 m"}]}
    assert missing_parts(message, query) == []


def test_df3_a_band_along_the_line_that_lost_the_city_is_noted():
    message = "pubs and ice cream parlours along the Mosel in Koblenz"
    query = {"area": {"type": "along", "value": "Mosel", "radius": "50 m"},
             "entities": [{"id": 0, "name": "pub", "type": "nwr"}, {"id": 1, "name": "ice cream parlour", "type": "nwr"}],
             "relations": []}
    assert any("names the place 'Koblenz'" in n for n in missing_parts(message, query))
    assert missing_parts("cafes along the Rhine", {"area": {"type": "along", "value": "Rhine", "radius": "200 m"},
                                                   "entities": [{"id": 0, "name": "cafe", "type": "nwr"}],
                                                   "relations": []}) == []


def test_df3_next_to_a_river_keeps_its_table_distance():
    message = "a kiosk next to the river in Bonn"
    query = {"area": {"type": "area", "value": "Bonn"},
             "entities": [{"id": 0, "name": "kiosk", "type": "nwr"}, {"id": 1, "name": "river", "type": "nwr"}],
             "relations": [{"source": 0, "target": 1, "type": "distance", "value": "50 m", "spatial_term": "next to"}]}
    assert not any("middle line" in n for n in missing_parts(message, query))
