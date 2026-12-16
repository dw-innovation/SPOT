"""The hub prototype's scene -> entity mapping, the query it builds, and the result writer
on invented data; no network and no hub calls."""

import json
from pathlib import Path

from image_lab import run
from spot_chat.descriptors import Descriptors

LIST = ("index,descriptors,area/point,core/prop,tags\n"
        "a,cafe|coffee shop,point,core,\"amenity=cafe, shop=coffee\"\n"
        "b,church|chapel,area,core,\"amenity=place_of_worship AND religion=christian, building=church\"\n"
        "c,bench,point,core,amenity=bench\n"
        "d,street lamp|street light,point,core,highway=street_lamp\n"
        "e,tree,point,core,natural=tree\n")


def descriptors(tmp_path: Path) -> Descriptors:
    path = tmp_path / "bundles.csv"
    path.write_text(LIST, encoding="utf-8")
    return Descriptors.load(path)


class FakeTagSearch:
    """A stand-in for `spot_chat.tag_search.TagSearch`: `lamp` reads as `street lamp`,
    everything else is unknown."""

    class _Match:
        def __init__(self, name):
            self.name = name

    def search(self, word):
        if word.lower() == "lamp":
            return (self._Match("street lamp"),)
        return ()


def test_an_exact_descriptor_is_kept_and_an_unknown_word_is_dropped(tmp_path):
    d = descriptors(tmp_path)
    mapped = run.map_to_entities(["cafe", "spaceship", "bench"], d, FakeTagSearch())
    assert mapped == ["cafe", "bench"]


def test_a_tag_search_candidate_is_renamed(tmp_path):
    d = descriptors(tmp_path)
    mapped = run.map_to_entities(["lamp"], d, FakeTagSearch())
    assert mapped == ["street lamp"]


def test_two_names_of_one_bundle_count_once(tmp_path):
    d = descriptors(tmp_path)
    mapped = run.map_to_entities(["cafe", "coffee shop"], d, FakeTagSearch())
    assert mapped == ["cafe"]


def test_at_most_max_entities(tmp_path):
    d = descriptors(tmp_path)
    mapped = run.map_to_entities(["cafe", "church", "bench", "street lamp", "tree"], d, FakeTagSearch(),
                                 max_entities=3)
    assert mapped == ["cafe", "church", "bench"]


def test_key_objects_come_first_in_the_query(tmp_path, monkeypatch):
    d = descriptors(tmp_path)
    monkeypatch.setenv("SPOT_BUNDLES_PATH", str(tmp_path / "bundles.csv"))
    scene = {"objects": ["bench", "cafe", "tree"], "key_objects": ["cafe"]}
    query = run.scene_to_query(scene, d, FakeTagSearch())
    assert query is not None
    assert [e["name"] for e in query["entities"]] == ["cafe", "bench", "tree"]


def test_no_mappable_object_gives_no_query(tmp_path):
    d = descriptors(tmp_path)
    scene = {"objects": ["spaceship", "unicorn"], "key_objects": []}
    assert run.scene_to_query(scene, d, FakeTagSearch()) is None


def test_load_done_is_empty_for_a_missing_file(tmp_path):
    assert run.load_done(tmp_path / "missing.jsonl") == {}


def test_load_done_reads_ids_already_written(tmp_path):
    path = tmp_path / "out.jsonl"
    path.write_text(json.dumps({"id": "x1", "cost_usd": 0.1}) + "\n" + json.dumps({"id": "x2"}) + "\n")
    done = run.load_done(path)
    assert set(done) == {"x1", "x2"} and done["x1"]["cost_usd"] == 0.1


class FakeUsage:
    def __init__(self, prompt_tokens, completion_tokens):
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens


class FakeMessage:
    def __init__(self, content):
        self.content = content


class FakeChoice:
    def __init__(self, content):
        self.message = FakeMessage(content)


class FakeResponse:
    def __init__(self, content, prompt_tokens=100, completion_tokens=50):
        self.choices = [FakeChoice(content)]
        self.usage = FakeUsage(prompt_tokens, completion_tokens)


class FakeCompletions:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


class FakeChat:
    def __init__(self, response):
        self.completions = FakeCompletions(response)


class FakeClient:
    def __init__(self, response):
        self.chat = FakeChat(response)


def test_call_scene_sends_a_given_system_prompt_verbatim_with_the_plain_schema():
    scene = {"objects": ["cafe"], "key_objects": ["cafe"], "visible_text": ["OPEN"], "scene": "a cafe"}
    client = FakeClient(FakeResponse(json.dumps(scene)))
    prompt = "An invented prompt for this test."
    run.call_scene(client, "GPT-5-nano", b"fakejpeg", system_prompt=prompt)
    sent = client.chat.completions.calls[0]
    assert sent["messages"][0] == {"role": "system", "content": prompt}
    assert sent["response_format"]["json_schema"]["schema"] == run.SCENE_SCHEMA


def test_the_run_writes_one_row_per_image_and_tracks_cost_and_a_budget_stop(tmp_path):
    scene = {"objects": ["cafe"], "key_objects": ["cafe"], "visible_text": [], "scene": "a cafe"}
    client = FakeClient(FakeResponse(json.dumps(scene)))
    truth_rows = [{"id": "x1", "file": "x1.jpg", "lat": 0.0, "lon": 0.0, "hit_radius_m": 300, "split": "dev"},
                 {"id": "x2", "file": "x2.jpg", "lat": 0.0, "lon": 0.0, "hit_radius_m": 300, "split": "dev"}]
    test_dir = tmp_path / "test"
    test_dir.mkdir()
    from PIL import Image

    for row in truth_rows:
        Image.new("RGB", (40, 40)).save(test_dir / row["file"])
    out = tmp_path / "out.jsonl"
    d = descriptors(tmp_path)
    result = run.run(truth_rows, client, "GPT-5-nano", 512, "low", out, d, FakeTagSearch(),
                     run_query=False, budget=None, test_dir=test_dir)
    assert result["n"] == 2
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert {r["id"] for r in rows} == {"x1", "x2"}
    assert all(r["query"]["entities"][0]["name"] == "cafe" for r in rows)
    assert all(r["cost_usd"] > 0 for r in rows)

    # Resumable: a second run with the same out path does nothing more (ids already done).
    result2 = run.run(truth_rows, client, "GPT-5-nano", 512, "low", out, d, FakeTagSearch(),
                      run_query=False, budget=None, test_dir=test_dir)
    assert result2["n"] == 0


def test_a_budget_about_to_be_passed_stops_the_run_before_the_call(tmp_path):
    scene = {"objects": ["cafe"], "key_objects": ["cafe"], "visible_text": [], "scene": "a cafe"}
    # A price table is read from `run.PRICES`; this wires an expensive fake price so one call
    # alone would already be over budget.
    client = FakeClient(FakeResponse(json.dumps(scene), prompt_tokens=1_000_000, completion_tokens=1_000_000))
    truth_rows = [{"id": "x1", "file": "x1.jpg", "lat": 0.0, "lon": 0.0, "hit_radius_m": 300, "split": "dev"}]
    test_dir = tmp_path / "test"
    test_dir.mkdir()
    from PIL import Image

    Image.new("RGB", (40, 40)).save(test_dir / "x1.jpg")
    out = tmp_path / "out.jsonl"
    d = descriptors(tmp_path)
    # spent_so_far already at the budget: no call should be made at all.
    result = run.run(truth_rows, client, "GPT-5-nano", 512, "low", out, d, FakeTagSearch(),
                     run_query=False, budget=0.01, spent_so_far=0.01, test_dir=test_dir)
    assert result == {"spent": 0.0, "stopped": True, "n": 0}
    assert not out.exists() or out.read_text() == ""


def test_hit_test_counts_overpass_points_in_the_box(tmp_path, monkeypatch):
    d = descriptors(tmp_path)
    query = {"entities": [{"name": "cafe"}]}
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}

    def fake_run_overpass(_query):
        return {"elements": [{"lat": 50.001, "lon": 7.0}, {"center": {"lat": 50.01, "lon": 7.0}}]}

    monkeypatch.setattr(run, "run_overpass", fake_run_overpass)
    result = run.hit_test(query, truth, d)
    assert result["hit"] is True and result["n_results"] == 2


def test_score_scenes_maps_scenes_made_outside_the_hub_with_no_hub_cost(tmp_path):
    from image_lab import score_scenes

    d = descriptors(tmp_path)
    scenes = {"x1": {"objects": ["cafe", "spaceship"], "key_objects": ["cafe"], "visible_text": [],
                    "scene": "a cafe"}}
    truth_rows = [{"id": "x1", "lat": 0.0, "lon": 0.0, "hit_radius_m": 300, "split": "dev"}]
    rows = score_scenes.score_scenes(scenes, truth_rows, d, FakeTagSearch(), run_query=False)
    assert len(rows) == 1
    assert rows[0]["cost_usd"] == 0.0
    assert rows[0]["query"]["entities"][0]["name"] == "cafe"


def test_score_scenes_skips_an_id_with_no_truth_row(tmp_path):
    from image_lab import score_scenes

    d = descriptors(tmp_path)
    scenes = {"unknown": {"objects": ["cafe"], "key_objects": [], "visible_text": [], "scene": ""}}
    rows = score_scenes.score_scenes(scenes, [], d, FakeTagSearch(), run_query=False)
    assert rows == []


def test_tuned_scene_to_query_fetches_once_then_picks_the_rarest(tmp_path, monkeypatch):
    """The rarity-ranked rule (drop generic nouns, rank by rarity), wired as a live query
    builder: this checks it fetches the missing candidates exactly once (one `_fetch_batch`
    call) and builds a query from the rarest non-generic ones, on invented cache data."""
    from image_lab import entity_cache

    monkeypatch.setattr(entity_cache, "CACHE", tmp_path)
    d = descriptors(tmp_path)
    scene = {"key_objects": ["cafe"], "objects": ["cafe", "bench", "building"]}
    truth = {"lat": 1.0, "lon": 2.0}
    calls = []

    def fake_fetch_batch(south, west, north, east, entities, timeout=120):
        calls.append(list(entities))
        # "cafe" is rarer (fewer results) than "bench" in this invented box.
        counts = {"cafe": 5, "bench": 500, "building": 50000}
        return [{"n_results": counts.get(name, 0), "points": []} for name, _ in entities]

    monkeypatch.setattr(entity_cache, "_fetch_batch", fake_fetch_batch)
    query = run.tuned_scene_to_query("img1", scene, truth, d, FakeTagSearch(), max_entities=2)
    assert len(calls) == 1                             # one batched fetch, not one per candidate
    assert query is not None
    names = [e["name"] for e in query["entities"]]
    assert names[0] == "cafe"                           # rarest kept first ("building" is generic)
    assert "building" not in names


def test_tuned_scene_to_query_reuses_an_already_cached_entity(tmp_path, monkeypatch):
    from image_lab import entity_cache

    monkeypatch.setattr(entity_cache, "CACHE", tmp_path)
    d = descriptors(tmp_path)
    cached = {"name": "cafe", "tags": "amenity=cafe, shop=coffee", "n_results": 3, "points": []}
    path = entity_cache.cache_path("img1", "cafe")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(cached))

    def fail_if_called(*args, **kwargs):
        raise AssertionError("should not re-fetch an already-cached entity")

    monkeypatch.setattr(entity_cache, "_fetch_batch", fail_if_called)
    scene = {"key_objects": ["cafe"], "objects": ["cafe"]}
    truth = {"lat": 1.0, "lon": 2.0}
    query = run.tuned_scene_to_query("img1", scene, truth, d, FakeTagSearch(), max_entities=1)
    assert query is not None and query["entities"][0]["name"] == "cafe"


def test_tuned_scene_to_query_with_no_mappable_object_gives_no_query(tmp_path, monkeypatch):
    from image_lab import entity_cache

    monkeypatch.setattr(entity_cache, "CACHE", tmp_path)
    d = descriptors(tmp_path)
    scene = {"key_objects": [], "objects": ["spaceship", "unicorn"]}
    truth = {"lat": 1.0, "lon": 2.0}
    assert run.tuned_scene_to_query("img1", scene, truth, d, FakeTagSearch()) is None


def test_search_scene_to_query_builds_the_text_first_rescue(tmp_path, monkeypatch):
    """The text-first method, wired as a live query builder: a name-filtered anchor it found
    offline comes out as the query's own entity list, through one batched fetch."""
    from image_lab import entity_cache

    monkeypatch.setattr(entity_cache, "CACHE", tmp_path)
    d = descriptors(tmp_path)
    scene = {"key_objects": ["cafe"], "objects": ["cafe", "bench"], "visible_text": ["La Crète"]}
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    calls = []

    def fake_fetch_batch(south, west, north, east, entities, timeout=120):
        calls.append(list(entities))
        rows = {
            "cafe": {"n_results": 60, "points": [[50.0, 7.0, "La Crète"]] + [[60.0, 8.0, None]] * 59},
            "bench": {"n_results": 10, "points": [[61.0, 9.0, None]]},
        }
        return [rows.get(name, {"n_results": 0, "points": []}) for name, _ in entities]

    monkeypatch.setattr(entity_cache, "_fetch_batch", fake_fetch_batch)
    query = run.search_scene_to_query("img1", scene, truth, d, FakeTagSearch(), max_candidates=2)
    assert len(calls) == 1
    assert query is not None
    assert [e["name"] for e in query["entities"]] == ["cafe"]   # narrowed to the name-matched point


def test_search_scene_to_query_with_no_mappable_object_gives_no_query(tmp_path, monkeypatch):
    from image_lab import entity_cache

    monkeypatch.setattr(entity_cache, "CACHE", tmp_path)
    d = descriptors(tmp_path)
    scene = {"key_objects": [], "objects": ["spaceship", "unicorn"], "visible_text": []}
    truth = {"lat": 1.0, "lon": 2.0, "hit_radius_m": 300}
    assert run.search_scene_to_query("img1", scene, truth, d, FakeTagSearch()) is None
