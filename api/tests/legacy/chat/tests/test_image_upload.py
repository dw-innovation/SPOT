"""The chat's photo search (SPOT_IMAGE_UPLOAD): tiny generated images and recorded nano answers, no
hub, no Overpass and no geocoder (every network call is replaced or made to fail the test)."""

from __future__ import annotations

import base64
import io
import json
import logging
import urllib.request
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
PIL = pytest.importorskip("PIL")
from PIL import Image                                  # noqa: E402
from fastapi.testclient import TestClient              # noqa: E402

import api                                             # noqa: E402
from image_lab import entity_cache                     # noqa: E402
from spot_chat import images                           # noqa: E402
import spot_api.query as query_module                  # noqa: E402
from test_spot_chat import FakeLLM, tool_call_message  # noqa: E402

CLIENT = TestClient(api.app)

# A recorded GPT-5-nano answer (plain scene schema) for a church square photo.
SCENE = {"objects": ["church", "fountain", "bench", "window", "table", "street lamp"],
         "key_objects": ["church", "fountain"],
         "visible_text": ["Mustermann Bakery", "B-XY 123"],
         "scene": "A square with a church and a fountain, a man at a bench."}
COLOGNE = (50.90, 6.85, 50.98, 6.99)       # about 9 km x 9 km
NRW = (50.3, 5.9, 52.5, 9.5)               # far more than 10 km


def tiny_jpeg(exif_gps: bool = True, size=(40, 30)) -> str:
    """A generated photo with a GPS block in its EXIF, as base64."""
    picture = Image.new("RGB", size, (120, 160, 200))
    out = io.BytesIO()
    if exif_gps:
        exif = Image.Exif()
        exif[0x010F] = "PhoneMaker"                       # Make
        gps = exif.get_ifd(0x8825)
        gps[1], gps[2], gps[3], gps[4] = "N", (50.0, 56.0, 1.0), "E", (6.0, 57.0, 2.0)
        picture.save(out, "JPEG", exif=exif)
    else:
        picture.save(out, "JPEG")
    return base64.b64encode(out.getvalue()).decode()


class NanoAnswer:
    """What the OpenAI client returns for one structured-output call."""

    def __init__(self, scene):
        self.usage = SimpleNamespace(prompt_tokens=500, completion_tokens=150)
        self.choices = [SimpleNamespace(message=SimpleNamespace(content=json.dumps(scene)))]


class FakeHub:
    """The chat model's scripted answers, and nano's recorded scene for every image call."""

    def __init__(self, scene=SCENE, chat=()):
        self.scene, self.chat_answers = scene, list(chat)
        self.image_calls, self.chat_calls = [], []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def with_options(self, **kwargs):
        return self

    def create(self, **kwargs):
        content = kwargs["messages"][-1]["content"]
        if isinstance(content, list):                    # the image call
            self.image_calls.append(kwargs)
            return NanoAnswer(self.scene)
        self.chat_calls.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=self.chat_answers.pop(0))])


class FakeDescriptors:
    """A small tag list: bundle ids are ints, as the real table's."""

    def __init__(self):
        self.entities = {"church": {1}, "chapel": {1}, "fountain": {2}, "bench": {3}, "street lamp": {4},
                         "bar": {5}, "river": {6}, "cafe": {7}}
        self.entity_display = {k: k for k in self.entities}

    def knows_entity(self, name):
        return name.lower() in self.entities

    def entity_bundles(self, name):
        return frozenset(self.entities.get(name.lower(), ())) or frozenset({name.lower()})


COUNTS = {"church": 12, "fountain": 30, "bench": 900, "street lamp": 4000}


@pytest.fixture
def on(monkeypatch):
    """The image path on, nothing on the network: the geocoder knows two places, Overpass answers
    from `COUNTS`, and any other outgoing request fails the test."""
    monkeypatch.setattr(api, "IMAGE_UPLOAD", True)
    monkeypatch.setattr(api, "image_limits", images.ImageLimits(
        {"user_day": 5, "user_month": 50, "global_day": 500, "global_day_eur": 5.0}))
    descriptors = FakeDescriptors()
    monkeypatch.setattr(api, "get_descriptors", lambda: descriptors)
    monkeypatch.setattr(api, "get_tag_search", lambda: None)
    monkeypatch.setattr(images, "COUNTS_SOURCE", "overpass")      # the database is not there; see the query test below
    monkeypatch.setattr(images, "geocode", lambda place: {"Cologne": COLOGNE, "North Rhine-Westphalia": NRW}.get(place))
    import image_lab.osm_check as osm_check
    monkeypatch.setattr(osm_check, "bundle_tags", lambda d, name: f"amenity={name.replace(' ', '_')}"
                        if d.knows_entity(name) else None)
    fetched = []

    def fake_batch(south, west, north, east, entities, **kwargs):
        fetched.append(((south, west, north, east), [n for n, _ in entities], kwargs))
        return [{"n_results": COUNTS.get(name, 5), "points": [[50.93, 6.95, None]]} for name, _ in entities]

    monkeypatch.setattr(entity_cache, "_fetch_batch", fake_batch)

    def no_network(*args, **kwargs):
        raise AssertionError(f"an outgoing request: {args[0] if args else kwargs}")

    monkeypatch.setattr(urllib.request, "urlopen", no_network)
    return SimpleNamespace(fetched=fetched, descriptors=descriptors)


def use(monkeypatch, hub):
    monkeypatch.setattr(api, "client", hub)
    return hub


# ------------------------------------------------------------------------------------------------ #
# The photo, in memory
# ------------------------------------------------------------------------------------------------ #

def test_prepare_strips_exif_and_gps_and_downscales():
    raw = base64.b64decode(tiny_jpeg(size=(2048, 1536)))
    assert Image.open(io.BytesIO(raw)).getexif().get_ifd(0x8825)    # the upload carries GPS
    clean = images.prepare(base64.b64encode(raw).decode())
    picture = Image.open(io.BytesIO(clean))
    assert max(picture.size) == 1024
    assert not picture.getexif() and "exif" not in picture.info and "icc_profile" not in picture.info
    assert b"PhoneMaker" not in clean and b"GPS" not in clean


def test_prepare_takes_a_data_url_png_and_webp():
    for fmt in ("PNG", "WEBP"):
        out = io.BytesIO()
        Image.new("RGB", (8, 8)).save(out, fmt)
        url = f"data:image/{fmt.lower()};base64," + base64.b64encode(out.getvalue()).decode()
        assert images.prepare(url)[:2] == b"\xff\xd8"          # always re-encoded as JPEG


@pytest.mark.parametrize("bad", ["not base64 !!", "", base64.b64encode(b"GIF89a....").decode(),
                                 base64.b64encode(b"just some text").decode()])
def test_prepare_refuses_what_is_no_photo(bad):
    with pytest.raises(images.ImageError):
        images.prepare(bad)


def test_the_photo_is_never_written_to_disk(on, monkeypatch, tmp_path):
    import builtins

    opened = []
    real_open = builtins.open

    def watching_open(file, mode="r", *args, **kwargs):
        if any(m in str(mode) for m in "wax"):
            opened.append(str(file))
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", watching_open)
    use(monkeypatch, FakeHub())
    body = CLIENT.post("/chat", json={"message": "a photo from Cologne", "image": tiny_jpeg()}).json()
    assert body["image_status"] == "ok"
    image_bytes = base64.b64decode(tiny_jpeg())
    for path in opened:            # only the image lab's per-request count cache, in a temporary folder
        assert "spot-image-" in path
        with real_open(path, "rb") as handle:
            assert image_bytes[:200] not in handle.read()


# ------------------------------------------------------------------------------------------------ #
# One photo turn
# ------------------------------------------------------------------------------------------------ #

def test_photo_with_a_place_gives_a_provisional_search_and_chips(on, monkeypatch, caplog):
    hub = use(monkeypatch, FakeHub())
    caplog.set_level(logging.INFO, logger="spot.api")
    body = CLIENT.post("/chat", json={"message": "a photo from Cologne", "image": tiny_jpeg()}).json()
    assert body["image_status"] == "ok"
    assert len(hub.image_calls) == 1 and hub.image_calls[0]["model"] == "GPT-5-nano"
    sent = hub.image_calls[0]["messages"][-1]["content"][1]["image_url"]["url"]
    assert b"PhoneMaker" not in base64.b64decode(sent.split(",", 1)[1])     # stripped before the call
    assert body["query"]["area"] == {"type": "area", "value": "Cologne"}
    # the fair rule: generic nouns dropped, the rarest first, at most 3
    assert [e["name"] for e in body["query"]["entities"]] == ["church", "fountain", "bench"]
    chips = {o["name"]: o for o in body["image_objects"]}
    assert set(chips) == {"church", "fountain", "bench", "street lamp"}
    assert chips["church"]["in_search"] and chips["church"]["key"] and not chips["street lamp"]["in_search"]
    assert "pick the ones that matter" in body["reply"] and "big area" not in body["reply"]
    # the counts were fetched in the user's area, never around a true spot, with one short attempt
    box, names, kwargs = on.fetched[0]
    assert box == COLOGNE and kwargs["attempts"] == 1 and len(kwargs["endpoints"]) == 1
    # the history keeps the objects for later turns; nano's sentence and the text it read go nowhere
    note = body["history"][0]["content"]
    assert note.startswith("a photo from Cologne") and "Recognised: church" in note
    text = json.dumps(body) + caplog.text
    for private in ("Mustermann", "B-XY", "a man at a bench", "A square with"):
        assert private not in text
    assert "image=ok" in caplog.text and "church" not in caplog.text   # the chat log: counts only


def test_photo_uses_the_map_view_when_no_place_is_named(on, monkeypatch):
    use(monkeypatch, FakeHub())
    body = CLIENT.post("/chat", json={"message": "where is this?", "image": tiny_jpeg(),
                                      "map_view": list(COLOGNE)}).json()
    assert body["image_status"] == "ok" and body["query"]["area"] == {"type": "bbox"}
    assert on.fetched[0][0] == COLOGNE


def test_photo_uses_the_chats_current_area(on, monkeypatch):
    use(monkeypatch, FakeHub())
    query = {"area": {"type": "area", "value": "Cologne"}, "entities": [{"name": "bar"}], "relations": []}
    body = CLIENT.post("/chat", json={"message": "this one", "image": tiny_jpeg(), "query": query}).json()
    assert body["query"]["area"]["value"] == "Cologne"


def test_photo_without_an_area_asks_and_searches_nothing(on, monkeypatch):
    hub = use(monkeypatch, FakeHub())
    body = CLIENT.post("/chat", json={"message": "where is this?", "image": tiny_jpeg()}).json()
    assert body["image_status"] == "need_area" and "Where roughly was this taken?" in body["reply"]
    assert body["query"]["entities"] == [] and on.fetched == []
    assert [o["name"] for o in body["image_objects"]][:2] == ["church", "fountain"]
    # the answer: a place alone; the search comes from the objects already seen, no second image call
    follow = CLIENT.post("/chat", json={"message": "Cologne", "history": body["history"],
                                        "query": body["query"], "image_objects": body["image_objects"]}).json()
    assert follow["image_status"] == "ok" and follow["query"]["area"]["value"] == "Cologne"
    assert len(hub.image_calls) == 1


def test_a_wide_area_is_searched_with_advice_to_narrow_it(on, monkeypatch):
    use(monkeypatch, FakeHub())
    body = CLIENT.post("/chat", json={"message": "taken in North Rhine-Westphalia", "image": tiny_jpeg()}).json()
    assert body["image_status"] == "ok" and body["query"]["entities"]
    assert images.WIDE_AREA in body["reply"]
    assert images.side_km(on.fetched[0][0]) <= images.MAX_FETCH_KM + 0.1    # the counts: a bounded box


def test_overpass_down_still_gives_a_plain_search(on, monkeypatch):
    use(monkeypatch, FakeHub())
    monkeypatch.setattr(entity_cache, "_fetch_batch", lambda *a, **k: None)
    body = CLIENT.post("/chat", json={"message": "a photo from Cologne", "image": tiny_jpeg()}).json()
    assert body["image_status"] == "ok"
    assert [e["name"] for e in body["query"]["entities"]] == ["church", "fountain", "bench"]
    assert "could not be checked" in body["reply"]


def test_nothing_recognised_and_a_failed_call(on, monkeypatch):
    use(monkeypatch, FakeHub(scene={"objects": ["window", "sky"], "key_objects": [], "visible_text": [],
                                    "scene": "a wall"}))
    body = CLIENT.post("/chat", json={"message": "from Cologne", "image": tiny_jpeg()}).json()
    assert body["image_status"] == "nothing" and body["query"]["entities"] == []

    class Down(FakeHub):
        def create(self, **kwargs):
            raise RuntimeError("hub down")

    use(monkeypatch, Down())
    body = CLIENT.post("/chat", json={"message": "from Cologne", "image": tiny_jpeg()}).json()
    assert body["image_status"] == "failed" and body["query"]["entities"] == []


def test_a_broken_upload_is_a_400(on, monkeypatch):
    hub = use(monkeypatch, FakeHub())
    response = CLIENT.post("/chat", json={"message": "from Cologne", "image": "not a photo"})
    assert response.status_code == 400 and hub.image_calls == []


def test_a_refused_body_never_echoes_the_photo(on, monkeypatch):
    """pydantic's 422 lists the refused value (`input`): never the photo."""
    use(monkeypatch, FakeHub())
    marker = "QUJD" * 2_000_001                              # one character over the limit
    for body in ({"message": "from Cologne", "image": marker},          # too long
                 {"image": "QUJDQUJDQUJD"},                             # no message: the whole body is the input
                 {"message": "from Cologne", "image": 12345, "x": "QUJDQUJDQUJD"},
                 ["QUJDQUJDQUJD"]):                                     # no object at all
        response = CLIENT.post("/chat", json=body)
        assert response.status_code == 422 and "QUJDQUJD" not in response.text and "12345" not in response.text
    response = CLIENT.post("/chat", json={"message": 5})                 # other errors are as before
    assert response.status_code == 422 and response.json()["detail"][0]["input"] == 5


def test_a_large_photo_is_downscaled_before_it_is_decoded_in_full():
    """A 12 MP JPEG is decoded at a fraction of its size (draft mode) and still comes out upright."""
    picture = Image.new("RGB", (4000, 3000), (10, 200, 30))
    exif = Image.Exif()
    exif[0x0112] = 6                                          # "turn 90 degrees": a portrait photo
    out = io.BytesIO()
    picture.save(out, "JPEG", exif=exif)
    clean = Image.open(io.BytesIO(images.prepare(base64.b64encode(out.getvalue()).decode())))
    assert clean.size == (768, 1024) and not clean.getexif()


def test_a_decompression_bomb_is_refused():
    out = io.BytesIO()
    Image.new("L", (12_000, 12_000)).save(out, "PNG", optimize=True)          # 144 MP in 0.14 MB
    assert len(out.getvalue()) < 200_000
    with pytest.raises(images.ImageError):
        images.prepare(base64.b64encode(out.getvalue()).decode())


def test_the_counts_come_from_spots_query_by_default(on, monkeypatch):
    """SPOT_IMAGE_COUNTS=query (the default): one search of SPOT's own query, a Python call, with a set per object; no
    Overpass and no outgoing request."""
    use(monkeypatch, FakeHub())
    monkeypatch.setattr(images, "COUNTS_SOURCE", "query")
    monkeypatch.setattr(entity_cache, "_fetch_batch", lambda *a, **k: pytest.fail("Overpass was asked"))
    monkeypatch.setattr(entity_cache, "bundle_tags", lambda d, name: f"amenity={name.replace(' ', '_')}"
                        if d.knows_entity(name) else None)
    sent = []

    def run(path, body):
        sent.append((path, body))
        counts = {node["name"]: COUNTS.get(node["filters"][0]["or"][0]["value"].replace("_", " "), 5)
                  for node in body["nodes"]}
        features = [{"properties": {"set_name": name, "center": {"coordinates": [6.95, 50.93]}, "tags": {}}}
                    for name in counts]
        return query_module.Answer(200, json.dumps({"results": {"features": features}, "sets": {"stats": counts}}).encode(),
                                   "application/json")

    monkeypatch.setattr(query_module, "run", run)
    body = CLIENT.post("/chat", json={"message": "a photo from Cologne", "image": tiny_jpeg()}).json()
    assert body["image_status"] == "ok" and "could not be checked" not in body["reply"]
    assert [e["name"] for e in body["query"]["entities"]] == ["church", "fountain", "bench"]
    path, query = sent[0]
    assert path == "/run-spot-query" and query["edges"] == []
    assert query["area"] == {"type": "bbox", "bbox": [COLOGNE[1], COLOGNE[0], COLOGNE[3], COLOGNE[2]]}
    assert query["nodes"][0]["filters"] == [{"or": [{"key": "amenity", "operator": "=", "value": "church"}]}]


def test_query_filters_and_a_query_that_does_not_answer(monkeypatch):
    assert images._imr_filters(['["amenity"="cafe"]', '["shop"="coffee"]["organic"]']) == [{"or": [
        {"key": "amenity", "operator": "=", "value": "cafe"},
        {"and": [{"key": "shop", "operator": "=", "value": "coffee"},
                 {"key": "organic", "operator": "=", "value": "***any***"}]}]}]
    entities = [("cafe", ['["amenity"="cafe"]'])]

    def down(path, body):
        raise OSError("connection refused")

    monkeypatch.setattr(query_module, "run", down)
    assert images.query_api_batch(50.0, 6.0, 50.1, 6.1, entities) is None
    monkeypatch.setattr(query_module, "run", lambda path, body: query_module.Answer(500, b"{}", "application/json"))
    assert images.query_api_batch(50.0, 6.0, 50.1, 6.1, entities) is None      # a database that is not there


def test_the_counts_source_is_read_at_start_and_checked(monkeypatch):
    monkeypatch.setattr(images, "COUNTS_SOURCE", "query")
    monkeypatch.setenv("SPOT_IMAGE_COUNTS", "overpass")
    images.configure()
    assert images.COUNTS_SOURCE == "overpass"
    monkeypatch.setenv("SPOT_IMAGE_COUNTS", "somewhere")
    with pytest.raises(RuntimeError):
        images.configure()
    monkeypatch.delenv("SPOT_IMAGE_COUNTS")
    monkeypatch.setenv("SPOT_IMAGE_WIDE_KM", "junk")
    with pytest.raises(ValueError):
        images.configure()


# ------------------------------------------------------------------------------------------------ #
# Chips and follow-ups
# ------------------------------------------------------------------------------------------------ #

def test_picking_chips_rebuilds_the_search_without_a_new_image_call(on, monkeypatch):
    hub = use(monkeypatch, FakeHub())
    first = CLIENT.post("/chat", json={"message": "a photo from Cologne", "image": tiny_jpeg()}).json()
    picks = [{**o, "in_search": o["name"] in ("church", "street lamp")} for o in first["image_objects"]]
    body = CLIENT.post("/chat", json={"message": "only these", "history": first["history"],
                                      "query": first["query"], "image_objects": picks}).json()
    assert body["image_status"] == "picks"
    assert [e["name"] for e in body["query"]["entities"]] == ["church", "street lamp"]
    assert body["query"]["area"]["value"] == "Cologne"
    assert len(hub.image_calls) == 1


def test_a_written_follow_up_is_a_normal_chat_turn_and_keeps_the_chips(on, monkeypatch):
    hub = use(monkeypatch, FakeHub(chat=[
        tool_call_message(("remove_entities", {"entity_ids": [2]})),
        SimpleNamespace(content="Removed the bench.", tool_calls=None)]))
    first = CLIENT.post("/chat", json={"message": "a photo from Cologne", "image": tiny_jpeg()}).json()
    body = CLIENT.post("/chat", json={"message": "only the church and the fountain", "history": first["history"],
                                      "query": first["query"], "image_objects": first["image_objects"]}).json()
    assert body["image_status"] is None and body["reply"] == "Removed the bench."
    assert [e["name"] for e in body["query"]["entities"]] == ["church", "fountain"]
    chips = {o["name"]: o["in_search"] for o in body["image_objects"]}
    assert chips == {"church": True, "fountain": True, "bench": False, "street lamp": False}
    # the model sees what the photo showed through the note in the history
    assert any("Recognised: church" in m["content"] for m in hub.chat_calls[0]["messages"])
    assert len(hub.image_calls) == 1


def test_chips_a_client_invents_are_dropped(on, monkeypatch):
    use(monkeypatch, FakeHub(chat=[SimpleNamespace(content="Fine.", tool_calls=None)]))
    body = CLIENT.post("/chat", json={"message": "ok", "image_objects": [
        {"name": "<script>", "in_search": True}, {"name": "made up thing", "in_search": True}]}).json()
    assert body["image_objects"] == [] and body["image_status"] is None


# ------------------------------------------------------------------------------------------------ #
# Limits and the gate
# ------------------------------------------------------------------------------------------------ #

def test_the_daily_limit_per_user_stops_the_image_call(on, monkeypatch):
    hub = use(monkeypatch, FakeHub())
    monkeypatch.setattr(api, "image_limits", images.ImageLimits(
        {"user_day": 2, "user_month": 50, "global_day": 500, "global_day_eur": 5.0}))
    monkeypatch.setattr(api, "API_KEY", "k")
    headers = {"X-API-Key": "k", "X-Spot-User": "u1"}
    for _ in range(2):
        assert CLIENT.post("/chat", json={"message": "from Cologne", "image": tiny_jpeg()},
                           headers=headers).json()["image_status"] == "ok"
    body = CLIENT.post("/chat", json={"message": "from Cologne", "image": tiny_jpeg()}, headers=headers).json()
    assert body["image_status"] == "limit" and "limit of 2 photos" in body["reply"]
    assert body["query"]["entities"] == [] and len(hub.image_calls) == 2
    other = CLIENT.post("/chat", json={"message": "from Cologne", "image": tiny_jpeg()},
                        headers={"X-API-Key": "k", "X-Spot-User": "u2"}).json()
    assert other["image_status"] == "ok"


def test_limits_month_global_and_euros():
    clock = [1_800_000_000.0]
    limits = images.ImageLimits({"user_day": 0, "user_month": 3, "global_day": 0, "global_day_eur": 0},
                                clock=lambda: clock[0])
    for day in range(3):
        assert limits.check("u") is None
        clock[0] += 86400
    assert limits.check("u") == ("user_month", 3)
    clock[0] += 31 * 86400
    assert limits.check("u") is None
    caps = images.ImageLimits({"user_day": 0, "user_month": 0, "global_day": 2, "global_day_eur": 0})
    assert caps.check("a") is None and caps.check("b") is None and caps.check("c") == ("global_day", 2)
    euros = images.ImageLimits({"user_day": 0, "user_month": 0, "global_day": 0, "global_day_eur": 0.001})
    assert euros.check("a") is None
    euros.add_cost(0.002)
    assert euros.check("b") == ("global_day_eur", 0)


def test_image_gate_is_called_before_the_model_and_allows_today(on, monkeypatch):
    seen = []
    real = images.image_gate
    monkeypatch.setattr(images, "image_gate", lambda *a: seen.append(a) or real(*a))
    hub = use(monkeypatch, FakeHub())
    CLIENT.post("/chat", json={"message": "from Cologne", "image": tiny_jpeg()})
    assert len(seen) == 1 and len(hub.image_calls) == 1 and real("u", "m", []).allowed
    monkeypatch.setattr(images, "image_gate", lambda *a: images.GateDecision(False, "Not now."))
    body = CLIENT.post("/chat", json={"message": "from Cologne", "image": tiny_jpeg()}).json()
    assert body["reply"] == "Not now." and len(hub.image_calls) == 1


def test_a_harmful_message_with_a_photo_is_declined_before_the_image_call(on, monkeypatch):
    hub = use(monkeypatch, FakeHub())
    import spot_chat.agent as agent
    monkeypatch.setattr(api, "harmful_target", lambda *a: "targeting_people")
    monkeypatch.setattr(agent, "harmful_target", lambda *a: "targeting_people")
    hub.chat_answers = []
    body = CLIENT.post("/chat", json={"message": "from Cologne", "image": tiny_jpeg()}).json()
    assert body["refusal"]["category"] == "targeting_people" and hub.image_calls == []


# ------------------------------------------------------------------------------------------------ #
# Pasted image links: never opened, a hint instead
# ------------------------------------------------------------------------------------------------ #

@pytest.mark.parametrize("message", [
    "where is this? https://example.org/photos/square.jpg",
    "https://cdn.example.com/a/b/IMG_0042.JPEG?w=800&sig=abc",
    "look: www.example.net/pic.webp, in Cologne",
    "https://example.org/x.heic#frag"])
def test_an_image_link_gets_a_hint_and_nothing_is_fetched(on, monkeypatch, message):
    hub = use(monkeypatch, FakeHub())
    body = CLIENT.post("/chat", json={"message": message}).json()
    assert body["image_status"] == "link" and body["reply"] == images.LINK_HINT
    assert hub.image_calls == [] and hub.chat_calls == [] and on.fetched == []   # and urlopen never ran
    assert body["query"]["entities"] == []


@pytest.mark.parametrize("message", ["bars near https://example.org/page.html in Cologne",
                                     "the photo.jpg is on my phone, cafes in Cologne",
                                     "https://example.org/jpg-guide and bars"])
def test_other_links_and_file_names_are_plain_text(message):
    assert not images.has_image_link(message)


def test_with_the_setting_off_an_image_link_is_a_normal_turn(monkeypatch):
    monkeypatch.setattr(api, "IMAGE_UPLOAD", False)
    llm = FakeLLM([SimpleNamespace(content="I can only help with building map searches in SPOT.", tool_calls=None)
                   for _ in range(8)])
    monkeypatch.setattr(api, "client", llm)
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("fetched")))
    body = CLIENT.post("/chat", json={"message": "where is this? https://example.org/square.jpg"}).json()
    assert body["reply"] != images.LINK_HINT and body["image_objects"] == [] and body["image_status"] is None
    assert llm.calls                                                         # today's chat turn
    sent = [m for call in llm.calls for m in call["messages"]]
    assert all(not isinstance(m["content"], list) for m in sent)            # text only, no image part


# ------------------------------------------------------------------------------------------------ #
# Off by default: everything as before
# ------------------------------------------------------------------------------------------------ #

def test_off_by_default(monkeypatch):
    monkeypatch.delenv("SPOT_IMAGE_UPLOAD", raising=False)
    assert images.enabled() is False


def test_with_the_setting_off_a_photo_is_refused_and_the_body_cap_is_unchanged(monkeypatch):
    monkeypatch.setattr(api, "IMAGE_UPLOAD", False)
    llm = FakeLLM([])
    monkeypatch.setattr(api, "client", llm)
    response = CLIENT.post("/chat", json={"message": "from Cologne", "image": tiny_jpeg()})
    assert response.status_code == 400 and llm.calls == []
    # a client that sends the map view with every turn is not refused: the field is ignored, the turn as before
    llm = FakeLLM([SimpleNamespace(content="Hello.", tool_calls=None)])
    monkeypatch.setattr(api, "client", llm)
    response = CLIENT.post("/chat", json={"message": "hello", "map_view": [50.9, 6.8, 51.0, 7.0]})
    assert response.status_code == 200 and response.json()["reply"] == "Hello."
    big = CLIENT.post("/chat", json={"message": "x", "image": "A" * 300_000})
    assert big.status_code == 413


def test_with_the_setting_on_a_photo_body_is_accepted(on, monkeypatch):
    use(monkeypatch, FakeHub())
    noise = Image.effect_noise((900, 700), 100).convert("RGB")
    out = io.BytesIO()
    noise.save(out, "JPEG", quality=95)
    body = {"message": "from Cologne", "image": base64.b64encode(out.getvalue()).decode()}
    assert len(json.dumps(body)) > api.MAX_BODY_BYTES                  # larger than a text turn may be
    assert CLIENT.post("/chat", json=body).status_code == 200


def test_a_turn_without_an_image_is_unchanged_with_the_setting_on(on, monkeypatch):
    llm = FakeLLM([tool_call_message(("new_query", {
        "area": {"type": "area", "value": "Cologne"},
        "entities": [{"id": 0, "name": "bar", "type": "nwr"}], "relations": []})),
        SimpleNamespace(content="Bars in Cologne.", tool_calls=None)])
    monkeypatch.setattr(api, "client", llm)
    body = CLIENT.post("/chat", json={"message": "bars in cologne"}).json()
    assert body["reply"] == "Bars in Cologne." and body["image_objects"] == [] and body["image_status"] is None
    assert [e["name"] for e in body["query"]["entities"]] == ["bar"] and on.fetched == []


def test_health_says_whether_photos_are_on(monkeypatch):
    monkeypatch.setattr(api, "DEBUG", False)
    # the chat's part of /health (the API's /health adds the modules up; the website's /api/chatModel reads this)
    monkeypatch.setattr(api, "IMAGE_UPLOAD", False)
    assert "image_upload" not in api.health()
    monkeypatch.setattr(api, "IMAGE_UPLOAD", True)
    assert api.health()["image_upload"] == "on"


def test_place_in_message():
    assert images.place_in_message("a photo from Cologne") == "Cologne"
    assert images.place_in_message("taken in Bad Godesberg last year") == "Bad Godesberg"
    assert images.place_in_message("where is this?") is None
    assert images.place_in_message("Lisbon") is None
    assert images.place_in_message("Lisbon", bare_ok=True) == "Lisbon"


def test_a_place_the_geocoder_does_not_know_is_still_the_area(on, monkeypatch):
    use(monkeypatch, FakeHub())
    body = CLIENT.post("/chat", json={"message": "a photo from Atlantis", "image": tiny_jpeg()}).json()
    assert body["image_status"] == "ok" and body["query"]["area"] == {"type": "area", "value": "Atlantis"}
    assert on.fetched == [] and "could not be checked" in body["reply"]


# --- the chips: nano's names mapped to sensible descriptors (recorded tag search answers, no network) ---

def _match(name, score, *others):
    from spot_chat.tag_search import Match
    return (Match(name, (name, *others), "b", score),)


WELCOME_BUNDLE = tuple(f"information point {i}" for i in range(80)) + ("welcome sign", "welcome to sign")
RECORDED_TAG_SEARCH = {
    "window": _match("rock window", 7.4, "rock arch", "natural arch"),
    "sign": _match("destination sign", 5.8, "exit sign", "route sign"),
    "welcome to bonn sign": _match("welcome to sign", 16.6, *WELCOME_BUNDLE),
    "boat": _match("boat charter", 6.3, "boat rental", "kayak rental"),
    "people": _match("old peoples home", 7.9, "nursing home"),
    "sky": _match("skyway", 0.8, "skybridge"),
    "clouds": _match("water", 0.7, "natural pool"),
    "arch": _match("rock arch", 7.8, "rock window"),
    "stone": _match("stumbling stone", 7.0),
    "lamp": _match("street lamp", 9.3, "street light"),
    "lamppost": _match("lamp post", 0.9),
    "pole": _match("utility pole", 7.1, "power pole", "telegraph pole"),
    "windows": _match("window installer", 7.3, "glazier"),
    "church tower": _match("church", 10.3),
    "tower": _match("tower", 7.5),
    "ground": _match("ground station", 6.5, "satellite ground station"),
    "pad": _match("pad vending machine", 8.3, "vending machine"),
    "roofed": _match("roofing", 8.4, "roofer"),
    "bicycle": _match("bicycle street", 6.4, "cycle street"),
    "neptunbad window": _match("rock window", 7.4, "rock arch"),
}


class RecordedTagSearch:
    def __init__(self, answers=None):
        self.answers = RECORDED_TAG_SEARCH if answers is None else answers
        self.asked = []

    def search(self, word):
        self.asked.append(word)
        return self.answers.get(word, ())


class PhotoDescriptors:
    NAMES = {"street sign": 1, "pedestrian crossing": 2, "street lamp": 3, "lamp post": 3, "church": 4, "tower": 5,
             "building": 6, "tree": 7, "utility pole": 8, "power pole": 8, "welcome sign": 9, "welcome to sign": 9,
             "destination sign": 10, "rock window": 11, "rock arch": 11, "boat charter": 12, "skyway": 13,
             "water": 14, "stumbling stone": 15, "window installer": 16, "old peoples home": 17}

    entities = {k: {v} for k, v in NAMES.items()}
    entity_display = {k: k for k in NAMES}

    def knows_entity(self, name):
        return name.lower() in self.NAMES

    def entity_bundles(self, name):
        return frozenset({self.NAMES.get(name.lower(), name.lower())})


def photo_chips(raw):
    return images.photo_names(raw, PhotoDescriptors(), RecordedTagSearch())


def test_chips_a_window_is_not_a_rock_window():
    assert photo_chips(["window", "windows", "arch", "arches"]) == []
    assert photo_chips(["natural window"]) == []           # no recorded answer: nothing invented
    # a photo that says rock may keep the rock formation
    answers = {"rock window": _match("rock window", 14.0, "rock arch")}
    assert images.photo_names(["rock window"], PhotoDescriptors(), RecordedTagSearch(answers)) == ["rock window"]


def test_chips_a_sign_is_a_street_sign_and_a_welcome_sign_is_dropped():
    assert photo_chips(["sign", "signs"]) == ["street sign"]
    # the welcome bundle (80+ information boards, 500+ hits in a town) is refused; the last word is still a sign
    assert photo_chips(["welcome to Bonn sign"]) == ["street sign"]
    assert "welcome to sign" not in photo_chips(["welcome to Bonn sign"])


def test_chips_a_crosswalk_is_a_pedestrian_crossing():
    assert photo_chips(["crosswalk"]) == ["pedestrian crossing"]


def test_chips_drop_a_business_or_a_special_case_that_only_shares_a_word():
    assert photo_chips(["boat", "people", "stone", "sky", "clouds"]) == []


def test_chips_keep_the_kind_of_thing_and_use_its_closest_name():
    assert photo_chips(["lamp", "lamppost", "pole"]) == ["street lamp", "utility pole"] or \
        photo_chips(["lamp", "lamppost", "pole"]) == ["street lamp", "power pole"]
    assert photo_chips(["church tower", "tower"]) == ["tower"]
    assert photo_chips(["Building", "trees", "tree"]) == ["building", "tree"]


def test_chips_work_without_a_tag_search():
    assert images.photo_names(["building", "window", "tree"], PhotoDescriptors(), None) == ["building", "tree"]


def test_photo_turn_chips_from_a_recorded_scene():
    scene = {"key_objects": ["church tower", "sign"], "objects": ["window", "boat", "tree", "building"]}
    chips = images.objects_from_scene(scene, PhotoDescriptors(), RecordedTagSearch())
    assert [c["name"] for c in chips] == ["tower", "street sign", "tree", "building"]
    assert [c["key"] for c in chips] == [True, True, False, False]


def test_chips_seen_on_the_live_demo_photos():
    # Kinderdijk and Cologne Ehrenfeld: "skyway", "ground station", "pad vending machine", "roofed",
    # "bicycle street", "window installer" came from sky, ground, pad, roofed, bicycle and a sign's text
    assert photo_chips(["sky", "ground", "pad", "roofed", "bicycle", "windows", "neptunbad window"]) == []
