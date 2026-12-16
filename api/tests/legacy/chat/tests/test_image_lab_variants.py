"""The entity-selection variants, on invented cache rows (no network, no hub call)."""

from __future__ import annotations

import json

from image_lab import entity_cache, variants


def write_cache(tmp_path, monkeypatch, image_id: str, rows: dict[str, dict]) -> None:
    """`rows`: {entity name: {"n_results": int, "points": [[lat, lon, osm_name], ...]}}."""
    monkeypatch.setattr(entity_cache, "CACHE", tmp_path)
    for name, row in rows.items():
        path = entity_cache.cache_path(image_id, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"name": name, "tags": None, **row}))


def test_is_generic_matches_the_plans_structural_nouns():
    assert variants.is_generic("building")
    assert variants.is_generic("Streetlights")   # case-insensitive, and the plural form
    assert variants.is_generic("cafe") is False


def test_variant_a_drops_generic_nouns_but_keeps_a_generic_key_object():
    scene = {"key_objects": ["building"], "objects": ["building", "window", "cafe", "tree"]}
    candidates = ["building", "window", "cafe", "tree"]
    kept = variants.variant_a(scene, candidates, max_entities=5)
    assert kept == ["building", "cafe"]  # building kept (a key object), window/tree dropped


def test_variant_a_caps_at_max_entities():
    scene = {"key_objects": [], "objects": []}
    candidates = ["cafe", "bench", "church", "bakery"]
    assert variants.variant_a(scene, candidates, max_entities=2) == ["cafe", "bench"]


def test_rank_by_rarity_orders_rarest_first(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 500, "points": []},
        "bench": {"n_results": 3000, "points": []},
        "bakery": {"n_results": 5, "points": []},
    })
    ranked = variants.rank_by_rarity("img1", ["cafe", "bench", "bakery"])
    assert ranked == ["bakery", "cafe", "bench"]


def test_rank_by_rarity_sorts_an_uncached_name_last(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {"cafe": {"n_results": 10, "points": []}})
    ranked = variants.rank_by_rarity("img1", ["cafe", "spaceship"])
    assert ranked == ["cafe", "spaceship"]


def test_rank_by_rarity_sorts_a_zero_result_entity_last_not_first(tmp_path, monkeypatch):
    # A zero-result entity is a tag-search mismap (nothing of that bundle in the box at all), not
    # "very rare": ranking it first would throw away entities that could actually hit.
    write_cache(tmp_path, monkeypatch, "img1", {
        "mismapped thing": {"n_results": 0, "points": []},
        "bakery": {"n_results": 5, "points": []},
        "cafe": {"n_results": 500, "points": []},
    })
    ranked = variants.rank_by_rarity("img1", ["mismapped thing", "cafe", "bakery"])
    assert ranked == ["bakery", "cafe", "mismapped thing"]


def test_variant_b_filters_generic_then_ranks_by_rarity(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 500, "points": []},
        "bakery": {"n_results": 5, "points": []},
    })
    scene = {"key_objects": [], "objects": []}
    candidates = ["building", "cafe", "bakery"]  # "building" is generic, no key object override
    kept = variants.variant_b("img1", scene, candidates, max_entities=3)
    assert kept == ["bakery", "cafe"]


def test_variant_c_keeps_the_filter_when_it_matches_text(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "restaurant": {"n_results": 2, "points": [[50.0, 7.0, "La Crète"], [51.0, 8.0, "Other Place"]]},
    })
    scene = {"visible_text": ["LA CRETE"]}  # a model's plain-ASCII read of "La Crète"
    names, override = variants.variant_c("img1", scene, ["restaurant"])
    assert names == ["restaurant"]
    assert override is not None
    assert override["points"] == [[50.0, 7.0, "La Crète"]]


def test_variant_c_falls_back_when_no_text_matches(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "restaurant": {"n_results": 1, "points": [[50.0, 7.0, "Unrelated Name"]]},
    })
    scene = {"visible_text": ["SOMETHING ELSE ENTIRELY"]}
    names, override = variants.variant_c("img1", scene, ["restaurant"])
    assert names == ["restaurant"]
    assert override is None


def test_variant_c_override_replaces_the_anchors_points_in_scoring(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "restaurant": {"n_results": 2, "points": [[50.0, 7.0, "La Crete"], [60.0, 8.0, "Far Place"]]},
    })
    scene = {"visible_text": ["la crete"]}
    names, override = variants.variant_c("img1", scene, ["restaurant"])
    assert override is not None and override["n_results"] == 1
    truth = {"lat": 50.0001, "lon": 7.0001, "hit_radius_m": 300}
    without_filter = variants.score_variant("img1", names, truth)
    with_filter = variants.score_variant("img1", names, truth, override=override)
    # Both hit here (the matching point is close either way), but the filtered n_results is lower,
    # which is what lets a filtered query clear the 50-result cap when the unfiltered one cannot.
    assert with_filter["n_results"] < without_filter["n_results"]
    assert with_filter["hit"] is True


def test_variant_d_picks_the_radius_with_the_fewest_kept_points(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 3, "points": [[50.0, 7.0, None], [50.001, 7.0, None], [60.0, 8.0, None]]},
        "bakery": {"n_results": 1, "points": [[50.0, 7.0, None]]},
    })
    names, override = variants.variant_d("img1", ["cafe", "bakery"])
    assert names == ["cafe", "bakery"]
    assert override is not None
    assert override["name"] == "cafe"
    # at 50 m only the exact-same point matches; at 100/200 m the second point (about 111 m away)
    # also qualifies, so 50 m keeps strictly fewer points and must be chosen.
    assert override["radius_m"] == 50
    assert override["n_results"] == 1


def test_variant_d_falls_back_with_fewer_than_two_entities():
    names, override = variants.variant_d("img1", ["cafe"])
    assert names == ["cafe"]
    assert override is None


def test_variant_d_falls_back_when_every_radius_empties_the_anchor(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 1, "points": [[50.0, 7.0, None]]},
        "bakery": {"n_results": 1, "points": [[60.0, 8.0, None]]},   # far from the cafe point
    })
    names, override = variants.variant_d("img1", ["cafe", "bakery"])
    assert names == ["cafe", "bakery"]
    assert override is None


def test_variant_d_falls_back_when_an_entity_is_not_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(entity_cache, "CACHE", tmp_path)
    names, override = variants.variant_d("img1", ["cafe", "bakery"])
    assert names == ["cafe", "bakery"]
    assert override is None


def test_score_variant_combines_cached_rows_offline(tmp_path, monkeypatch):
    write_cache(tmp_path, monkeypatch, "img1", {
        "cafe": {"n_results": 1, "points": [[50.001, 7.0, None]]},
        "bakery": {"n_results": 1, "points": [[60.0, 8.0, None]]},
    })
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = variants.score_variant("img1", ["cafe", "bakery"], truth)
    assert result["n_results"] == 2
    assert result["loose_hit"] is True
    assert result["hit"] is True


def test_score_variant_with_no_cached_entity_is_a_miss(tmp_path, monkeypatch):
    monkeypatch.setattr(entity_cache, "CACHE", tmp_path)
    truth = {"lat": 50.0, "lon": 7.0, "hit_radius_m": 300}
    result = variants.score_variant("img1", ["nowhere"], truth)
    assert result == {"hit": False, "loose_hit": False, "n_results": 0, "nearest_m": None}
