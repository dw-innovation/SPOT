"""The free-mode turn of the persona tool on invented recorded answers (no hub, no stack).

The state is carried through the folder between two calls; no expectation fails a turn; a hub error is written as
a harness record and does not change the state."""

import json
from types import SimpleNamespace

from e2e import conversations as cv
from e2e import persona
from e2e.hops import HopResult
from e2e.tests.test_conversations import AREA, CAFE, BAR, Stub, answer, q


class FakeBridge:
    def __init__(self, *a, **k):
        pass

    def start(self):
        pass

    def close(self):
        pass


def run(monkeypatch, tmp_path, stub, text):
    monkeypatch.setattr("e2e.frontend.FrontendBridge", FakeBridge)
    monkeypatch.setattr(cv, "SuiteHops", lambda settings, bridge, geocoder: stub)
    monkeypatch.setattr("e2e.geocode.GeocodeCache", lambda folder: None)
    settings = SimpleNamespace(geocode_dir=tmp_path, root=cv.E2E_DIR.parent.parent)
    return persona.play_one(settings, tmp_path / "conv", text)


def test_state_is_carried_between_calls_and_nothing_is_checked(monkeypatch, tmp_path):
    first = run(monkeypatch, tmp_path, Stub([answer(q([CAFE]))]), "cafes in Bonn")
    assert first["status"] == "ok" and first["count"] == 3 and first["summary"]["pills"] == ["cafes"]
    stub = Stub([answer(q([CAFE, BAR]))])
    second = run(monkeypatch, tmp_path, stub, "and bars")
    assert second["turn"] == 1 and second["status"] == "ok"
    assert stub.sent_queries[0]["entities"] == [CAFE]                 # the first turn's query went back
    lines = (tmp_path / "conv" / "turns.jsonl").read_text().splitlines()
    assert [json.loads(line)["user"] for line in lines] == ["cafes in Bonn", "and bars"]


def test_a_hub_error_is_a_harness_record_and_leaves_the_state(monkeypatch, tmp_path):
    run(monkeypatch, tmp_path, Stub([answer(q([CAFE]))]), "cafes in Bonn")
    before = (tmp_path / "conv" / "state.json").read_text()
    down = HopResult(False, 502, {"detail": "invented"}, 0.1, "502")
    record = run(monkeypatch, tmp_path, Stub([down, down]), "and bars")
    assert record["harness"] is True and record["status"] == "harness_error"
    assert (tmp_path / "conv" / "state.json").read_text() == before
