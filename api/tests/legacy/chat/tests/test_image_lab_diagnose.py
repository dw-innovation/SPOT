"""`image_lab.diagnose`'s cause classification and oracle, on invented data; no network, no hub
call. `ground_bundles` and the entity cache are monkeypatched so each test controls exactly what
is "really there" near the spot and what is cached, without a real Overpass fetch."""

from __future__ import annotations

import json
from pathlib import Path

from image_lab import diagnose, entity_cache, osm_tags
from spot_chat.descriptors import Descriptors

LIST = ("index,descriptors,area/point,core/prop,tags\n"
        "a,cafe|coffee shop,point,core,\"amenity=cafe, shop=coffee\"\n"
        "b,bakery,point,core,shop=bakery\n"
        "c,bench,point,core,amenity=bench\n"
        "d,street lamp|street light,point,core,highway=street_lamp\n"
        "e,fountain,point,core,amenity=fountain\n"
        "f,church|chapel,area,core,amenity=place_of_worship\n")


def descriptors(tmp_path: Path, monkeypatch) -> Descriptors:
    """The chat's descriptor table AND `osm_tags`' own bundle index (`display_name`,
    `get_index`), both pointed at the same invented sheet so a bundle id means the same bundle
    on both sides (`osm_tags` otherwise reads the real default sheet via `SPOT_BUNDLES_PATH`)."""
    path = tmp_path / "bundles.csv"
    path.write_text(LIST, encoding="utf-8")
    monkeypatch.setenv("SPOT_BUNDLES_PATH", str(path))
    osm_tags.get_index.cache_clear()
    osm_tags._sheet_rows.cache_clear()
    return Descriptors.load(path)


class FakeTagSearch:
    """`word -> bundle name` the test wants the tag search to answer; everything else: no match."""

    class _Match:
        def __init__(self, name):
            self.name = name

    def __init__(self, answers: dict):
        self.answers = answers

    def search(self, word):
        name = self.answers.get(word.lower())
        return (self._Match(name),) if name else ()


TRUTH = {"id": "img1", "lat": 50.0, "lon": 7.0, "hit_radius_m": 300, "objects": ["cafe", "bench"]}


def write_cache(tmp_path, monkeypatch, image_id: str, rows: dict[str, dict]) -> None:
    monkeypatch.setattr(entity_cache, "CACHE", tmp_path)
    for name, row in rows.items():
        path = entity_cache.cache_path(image_id, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"name": name, "tags": None, **row}))


# --------------------------------------------------------------------------- #
# classify_miss
# --------------------------------------------------------------------------- #

def test_not_mapped_when_no_hand_object_is_really_near(tmp_path, monkeypatch):
    d = descriptors(tmp_path, monkeypatch)
    monkeypatch.setattr(diagnose, "ground_bundles", lambda image_id: {})   # nothing really there
    result = diagnose.classify_miss(TRUTH, {}, [], [], d, FakeTagSearch({}), "img1")
    assert result["cause"] == "not mapped"


def test_object_not_seen_when_the_right_bundle_was_never_a_candidate(tmp_path, monkeypatch):
    d = descriptors(tmp_path, monkeypatch)
    cafe_bundle = next(iter(d.entity_bundles("cafe")))
    monkeypatch.setattr(diagnose, "ground_bundles", lambda image_id: {cafe_bundle: [{"lat": 50.0, "lon": 7.0}]})
    # the scene never named anything that maps to the cafe bundle, and the tag search finds no
    # match for it among the scene's own words either
    result = diagnose.classify_miss(TRUTH, {"objects": ["bench"], "key_objects": []}, ["bench"], ["bench"],
                                    d, FakeTagSearch({}), "img1")
    assert result["cause"] == "object not seen"


def test_tag_mis_mapped_when_a_scene_word_resolves_near_but_not_to_the_right_bundle(tmp_path, monkeypatch):
    d = descriptors(tmp_path, monkeypatch)
    cafe_bundle = next(iter(d.entity_bundles("cafe")))
    monkeypatch.setattr(diagnose, "ground_bundles", lambda image_id: {cafe_bundle: [{"lat": 50.0, "lon": 7.0}]})
    # the scene said "coffee place", which the tag search maps to "cafe" -- a right bundle --
    # but it was never added as a candidate (as if the run's own mapping had taken a different,
    # wrong candidate instead)
    tag_search = FakeTagSearch({"coffee place": "cafe"})
    result = diagnose.classify_miss(TRUTH, {"objects": ["coffee place"], "key_objects": []}, ["bench"], ["bench"],
                                    d, tag_search, "img1")
    assert result["cause"] == "tag mis-mapped"
    assert result["mismap"][0] == "coffee place"
    assert result["mismap"][1] == [cafe_bundle]


def test_right_objects_but_not_picked_when_a_candidate_was_never_chosen(tmp_path, monkeypatch):
    d = descriptors(tmp_path, monkeypatch)
    cafe_bundle = next(iter(d.entity_bundles("cafe")))
    monkeypatch.setattr(diagnose, "ground_bundles", lambda image_id: {cafe_bundle: [{"lat": 50.0, "lon": 7.0}]})
    # "cafe" is a candidate (the scene named it, it mapped correctly) but the picked top-3 never
    # included it
    result = diagnose.classify_miss(TRUTH, {"objects": ["cafe", "bench"], "key_objects": []}, ["cafe", "bench"],
                                    ["bench"], d, FakeTagSearch({}), "img1")
    assert result["cause"] == "right objects but not picked"


def test_radius_cause_when_the_oracle_can_narrow(tmp_path, monkeypatch):
    d = descriptors(tmp_path, monkeypatch)
    cafe_bundle = next(iter(d.entity_bundles("cafe")))
    bench_bundle = next(iter(d.entity_bundles("bench")))
    monkeypatch.setattr(diagnose, "ground_bundles", lambda image_id: {
        cafe_bundle: [{"lat": 50.0005, "lon": 7.0}], bench_bundle: [{"lat": 50.0006, "lon": 7.0}]})
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 5000, "points": [[50.0005, 7.0, None]] * 1},
        "bench": {"n_results": 3, "points": [[50.0006, 7.0, None]]},
    })
    result = diagnose.classify_miss(TRUTH, {"objects": ["cafe", "bench"], "key_objects": []}, ["cafe", "bench"],
                                    ["cafe", "bench"], d, FakeTagSearch({}), "img1")
    assert result["cause"] == "picked but the radius too small or too large"


def test_no_combination_narrows_when_the_oracle_cannot(tmp_path, monkeypatch):
    d = descriptors(tmp_path, monkeypatch)
    cafe_bundle = next(iter(d.entity_bundles("cafe")))
    # only one right bundle is really near: the oracle needs at least two to try an AND
    monkeypatch.setattr(diagnose, "ground_bundles", lambda image_id: {cafe_bundle: [{"lat": 50.0, "lon": 7.0}]})
    write_cache(tmp_path, monkeypatch, "img1", {"cafe": {"n_results": 5000, "points": [[50.0, 7.0, None]]}})
    result = diagnose.classify_miss(TRUTH, {"objects": ["cafe"], "key_objects": []}, ["cafe"], ["cafe"],
                                    d, FakeTagSearch({}), "img1")
    assert result["cause"] == "picked and near, but no combination narrows to 50"


# --------------------------------------------------------------------------- #
# oracle_narrows
# --------------------------------------------------------------------------- #

def test_oracle_narrows_true_when_a_pair_combination_clears_the_cap(tmp_path, monkeypatch):
    d = descriptors(tmp_path, monkeypatch)
    cafe_bundle = next(iter(d.entity_bundles("cafe")))
    bench_bundle = next(iter(d.entity_bundles("bench")))
    truth = {"id": "img1", "lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    monkeypatch.setattr(diagnose, "ground_bundles", lambda image_id: {
        cafe_bundle: [{"lat": 50.0001, "lon": 7.0}], bench_bundle: [{"lat": 50.0002, "lon": 7.0}]})
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 5000, "points": [[50.0001, 7.0, None]]},
        "bench": {"n_results": 3, "points": [[50.0002, 7.0, None]]},
    })
    assert diagnose.oracle_narrows("img1", [cafe_bundle, bench_bundle], truth, d) is True


def test_oracle_narrows_false_with_fewer_than_two_right_bundles():
    assert diagnose.oracle_narrows("img1", [0], {"id": "img1", "lat": 0, "lon": 0, "hit_radius_m": 300},
                                   None) is False


def test_oracle_narrows_false_when_nothing_is_near_the_truth(tmp_path, monkeypatch):
    d = descriptors(tmp_path, monkeypatch)
    cafe_bundle = next(iter(d.entity_bundles("cafe")))
    bench_bundle = next(iter(d.entity_bundles("bench")))
    truth = {"id": "img1", "lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    monkeypatch.setattr(diagnose, "ground_bundles", lambda image_id: {
        cafe_bundle: [{"lat": 51.0, "lon": 8.0}], bench_bundle: [{"lat": 51.0001, "lon": 8.0}]})
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 5000, "points": [[51.0, 8.0, None]]},
        "bench": {"n_results": 3, "points": [[51.0001, 8.0, None]]},
    })
    # the narrowed combination is near each other, but nowhere near the true spot (50.0, 7.0)
    assert diagnose.oracle_narrows("img1", [cafe_bundle, bench_bundle], truth, d) is False


# --------------------------------------------------------------------------- #
# ground_bundles / ground_path
# --------------------------------------------------------------------------- #

def test_ground_bundles_matches_elements_to_bundles(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnose, "GROUND", tmp_path)
    diagnose.ground_path.cache_clear() if hasattr(diagnose.ground_path, "cache_clear") else None
    path = diagnose.ground_path("img1")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "id": "img1", "truncated": False, "count": 2,
        "elements": [{"type": "node", "lat": 50.0, "lon": 7.0, "tags": {"amenity": "cafe"}},
                    {"type": "node", "lat": 50.1, "lon": 7.1, "tags": {"amenity": "bench"}}],
    }))
    by_bundle = diagnose.ground_bundles("img1")
    assert len(by_bundle) == 2
    assert all(len(points) == 1 for points in by_bundle.values())


def test_ground_bundles_empty_when_no_ground_fetch(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnose, "GROUND", tmp_path)
    assert diagnose.ground_bundles("never_fetched") == {}


def test_ground_path_is_per_image(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnose, "GROUND", tmp_path)
    assert diagnose.ground_path("a") != diagnose.ground_path("b")


# --------------------------------------------------------------------------- #
# pair_distances
# --------------------------------------------------------------------------- #

def test_pair_distances_keyed_by_bundle_pair(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnose, "GROUND", tmp_path)
    for image_id, tags_pair in (
        ("img1", [{"amenity": "cafe"}, {"amenity": "bench"}]),
        ("img2", [{"amenity": "cafe"}, {"amenity": "bench"}]),
    ):
        path = diagnose.ground_path(image_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "id": image_id, "truncated": False, "count": 2,
            "elements": [{"type": "node", "lat": 50.0, "lon": 7.0, "tags": tags_pair[0]},
                        {"type": "node", "lat": 50.001, "lon": 7.0, "tags": tags_pair[1]}],
        }))
    distances = diagnose.pair_distances({"img1": {}, "img2": {}})
    assert len(distances) == 1
    (key, ds), = distances.items()
    assert len(ds) == 2
    assert all(d > 0 for d in ds)


def test_pair_distances_empty_without_two_bundles_near(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnose, "GROUND", tmp_path)
    path = diagnose.ground_path("img1")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "id": "img1", "truncated": False, "count": 1,
        "elements": [{"type": "node", "lat": 50.0, "lon": 7.0, "tags": {"amenity": "cafe"}}],
    }))
    assert diagnose.pair_distances({"img1": {}}) == {}
