"""The entity cache's offline scoring: fetch once per entity, score every variant
from the cached points with no further network call. Invented data only, no network."""

from __future__ import annotations

import json

from image_lab import entity_cache


def test_entity_key_is_stable_and_short():
    a = entity_cache.entity_key("cafe")
    b = entity_cache.entity_key("cafe")
    c = entity_cache.entity_key("bench")
    assert a == b
    assert a != c
    assert len(a) == 24


def test_cache_path_is_per_image_and_entity(tmp_path, monkeypatch):
    monkeypatch.setattr(entity_cache, "CACHE", tmp_path)
    p1 = entity_cache.cache_path("img1", "cafe")
    p2 = entity_cache.cache_path("img2", "cafe")
    assert p1 != p2
    assert p1.parent.name == "img1"


def test_offline_is_hit_matches_score_is_hit_for_the_same_points():
    from image_lab.score import is_hit

    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    points = [[50.001, 7.0, None], [50.01, 7.0, "Some Name"]]
    entity_rows = [{"n_results": 2, "points": points}]
    offline = entity_cache.offline_is_hit(entity_rows, truth)
    live = is_hit([(p[0], p[1]) for p in points], truth)
    assert offline["hit"] == live["hit"]
    assert offline["loose_hit"] == live["loose_hit"]
    assert offline["n_results"] == live["n_results"] == 2
    assert offline["nearest_m"] == live["nearest_m"]


def test_offline_is_hit_uses_the_true_count_not_just_the_capped_points():
    # A box with far more matches than were cached (n_results > len(points)) must still fail the
    # 50-result cap, even though only a few points were stored.
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    entity_rows = [{"n_results": 5000, "points": [[50.001, 7.0, None]]}]
    result = entity_cache.offline_is_hit(entity_rows, truth)
    assert result["loose_hit"] is True
    assert result["hit"] is False          # 5000 > the 50-result cap
    assert result["n_results"] == 5000


def test_offline_is_hit_combines_several_entities_as_one_query_would():
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    rows = [{"n_results": 1, "points": [[50.001, 7.0, None]]},
           {"n_results": 2, "points": [[60.0, 8.0, None], [61.0, 8.0, None]]}]
    result = entity_cache.offline_is_hit(rows, truth)
    assert result["n_results"] == 3
    assert result["loose_hit"] is True      # the first entity's point is within the radius
    assert result["hit"] is True            # 3 <= the 50-result cap


def test_offline_near_keeps_only_anchor_points_close_to_the_other_entity():
    # second point is far from both "other" points
    anchor = {"points": [[50.0, 7.0, None], [51.0, 8.0, None]]}
    other = {"points": [[50.0005, 7.0005, None]]}     # a few tens of metres from the first anchor point
    result = entity_cache.offline_near(anchor, other, radius_m=100)
    assert result["points"] == [[50.0, 7.0, None]]
    assert result["n_results"] == 1


def test_offline_near_with_no_other_points_keeps_nothing():
    anchor = {"points": [[50.0, 7.0, None]]}
    other = {"points": []}
    assert entity_cache.offline_near(anchor, other, radius_m=200) == {"points": [], "n_results": 0}


def test_offline_name_filter_matches_a_substring_either_way():
    row = {"points": [[50.0, 7.0, "La Crète"], [51.0, 8.0, "Some Other Place"], [52.0, 9.0, None]]}
    result = entity_cache.offline_name_filter(row, ["CRETE"])
    assert result["points"] == [[50.0, 7.0, "La Crète"]]
    assert result["n_results"] == 1


def test_offline_name_filter_with_no_visible_text_keeps_nothing():
    row = {"points": [[50.0, 7.0, "La Crète"]]}
    assert entity_cache.offline_name_filter(row, []) == {"points": [], "n_results": 0}
    assert entity_cache.offline_name_filter(row, [""]) == {"points": [], "n_results": 0}


def test_fetch_image_skips_already_cached_entities(tmp_path, monkeypatch):
    monkeypatch.setattr(entity_cache, "CACHE", tmp_path)
    cached = {"name": "cafe", "tags": "amenity=cafe", "n_results": 3, "points": [[1.0, 2.0]]}
    path = entity_cache.cache_path("img1", "cafe")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(cached))

    def fail_if_called(*args, **kwargs):
        raise AssertionError("should not fetch an already-cached entity")

    monkeypatch.setattr(entity_cache, "_fetch_batch", fail_if_called)

    class FakeDescriptors:
        def entity_bundles(self, name):
            return frozenset({name})

    def box_around(lat, lon):
        return (lat - 0.01, lon - 0.01, lat + 0.01, lon + 0.01)

    results = entity_cache.fetch_image("img1", 1.0, 2.0, ["cafe"], FakeDescriptors(), box_around,
                                       {entity_cache.entity_key("cafe")})
    assert results == {"cafe": cached}


def test_fetch_image_writes_a_cache_file_per_new_entity(tmp_path, monkeypatch):
    monkeypatch.setattr(entity_cache, "CACHE", tmp_path)

    class FakeDescriptors:
        def entity_bundles(self, name):
            return frozenset({name})

    def box_around(lat, lon):
        return (lat - 0.01, lon - 0.01, lat + 0.01, lon + 0.01)

    def fake_bundle_tags(_descriptors, name):
        return {"cafe": "amenity=cafe", "bench": "amenity=bench"}.get(name)

    def fake_fetch_batch(south, west, north, east, entities, timeout=120):
        return [{"n_results": 1, "points": [[1.0, 2.0]]} for _ in entities]

    monkeypatch.setattr(entity_cache, "bundle_tags", fake_bundle_tags)
    monkeypatch.setattr(entity_cache, "_fetch_batch", fake_fetch_batch)

    results = entity_cache.fetch_image("img1", 1.0, 2.0, ["cafe", "bench"], FakeDescriptors(), box_around, set())
    assert set(results) == {"cafe", "bench"}
    assert entity_cache.cache_path("img1", "cafe").exists()
    assert entity_cache.cache_path("img1", "bench").exists()
    assert results["cafe"]["n_results"] == 1


def test_fetch_image_leaves_an_entity_with_no_overpass_filters_as_zero_results(tmp_path, monkeypatch):
    monkeypatch.setattr(entity_cache, "CACHE", tmp_path)

    class FakeDescriptors:
        def entity_bundles(self, name):
            return frozenset({name})

    def box_around(lat, lon):
        return (lat - 0.01, lon - 0.01, lat + 0.01, lon + 0.01)

    def fake_bundle_tags(_descriptors, name):
        return None     # no bundle tags: unmappable to an Overpass filter

    def fail_if_called(*args, **kwargs):
        raise AssertionError("should not call Overpass for an entity with no filters")

    monkeypatch.setattr(entity_cache, "bundle_tags", fake_bundle_tags)
    monkeypatch.setattr(entity_cache, "_fetch_batch", fail_if_called)

    results = entity_cache.fetch_image("img1", 1.0, 2.0, ["mystery"], FakeDescriptors(), box_around, set())
    assert results["mystery"] == {"name": "mystery", "tags": None, "n_results": 0, "points": []}
