"""Geocode cache, IPv4 lookups, the run summary and the run comparison."""

import copy
import json
import socket

from e2e import net
from e2e.compare import compare_rows
from e2e.geocode import GeocodeCache, GeocodeCacheMiss, cache_key
from e2e.hops import features_summary

POLYGON = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}


def test_geocode_takes_the_first_area_like_the_frontend(tmp_path):
    cache = GeocodeCache(tmp_path)
    cache.store("Bonn", [
        {"display_name": "Bonn (a point)", "osm_type": "node", "osm_id": 1, "geojson": {"type": "Point", "coordinates": [0, 0]}},
        {"display_name": "Bonn, Germany", "osm_type": "relation", "osm_id": 2, "geojson": POLYGON},
        {"display_name": "Bonn, elsewhere", "osm_type": "relation", "osm_id": 3, "geojson": POLYGON}])
    area = cache.lookup("  bonn ")  # the NLP lowercases the sentence
    assert (area.display_name, area.osm, area.candidates) == ("Bonn, Germany", "relation/2", 2)
    assert area.key == cache_key("Bonn") and cache.geometry(area.key) == POLYGON


def test_geocode_without_area_and_cache_miss(tmp_path):
    cache = GeocodeCache(tmp_path)
    cache.store("Nowhere", [{"display_name": "a street", "geojson": {"type": "LineString", "coordinates": []}}])
    assert cache.lookup("nowhere") is None
    try:
        cache.lookup("Atlantis")
    except GeocodeCacheMiss as error:
        assert "python -m e2e geocode" in str(error)
    else:
        raise AssertionError("a name that was never recorded must fail")


def test_ipv4_only_resolves_to_ipv4():
    with net.ipv4_only():
        families = {info[0] for info in socket.getaddrinfo("localhost", 80)}
    assert families == {socket.AF_INET}


def test_call_never_raises():
    response = net.call("GET", "http://127.0.0.1:9/nothing", timeout=2)
    assert response.status == 0 and not response.ok and response.error


def test_features_summary_drops_geometries():
    body = {"results": {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": POLYGON, "properties": {
            "osm_ids": ["way/5"], "set_name": "park", "tags": {"leisure": "park"}, "center": {"type": "Point"}}}]},
        "sets": {"stats": {"park": 1}}, "status": "success", "timing": [1]}
    summary = features_summary(body)
    assert summary["features"] == [{"osm_ids": ["way/5"], "set_name": "park", "tags": {"leisure": "park"},
                                    "geometry_type": "Polygon"}]
    assert summary["count"] == 1 and "geometry" not in json.dumps(summary["features"]).replace("geometry_type", "")


def row(*hops):
    return {"hops": [{"hop": h, "turn": 0, "input": {"q": i}, "status": 200, "ok": True, "output": o,
                      "seconds": 1.0, "started_at": "t"} for h, i, o in hops]}


def test_compare_allows_llm_differences_only():
    a = row(("chat", 1, {"reply": "Set up.", "query": {"q": 1}}), ("convert", 1, {"n": 1}), ("run", 1, {"features": [1, 2]}))
    b = copy.deepcopy(a)
    b["hops"][0]["output"]["reply"] = "I set it up."
    b["hops"][0]["seconds"] = 9.0
    b["hops"][2]["output"]["features"] = [2, 1]  # order does not count
    found = compare_rows(a, b)
    assert found["broken"] == [] and found["llm"] == ["chat (turn 0: reply)"] and found["same"] == 2
    b["hops"][1]["output"] = {"n": 2}  # same input, other output: not repeatable
    assert compare_rows(a, b)["broken"] == ["convert (turn 0): same input, other output"]


def test_compare_reports_truncated_sets_apart():
    def out(kept):
        return {"features": [{"set_name": "restaurant", "id": k} for k in kept] + [{"set_name": "park", "id": 9}],
                "warnings": [{"type": "maxNodesExceeded", "sets": ["restaurant"]}]}
    a, b = row(("run", 1, out([1, 2]))), row(("run", 1, out([1, 3])))
    found = compare_rows(a, b)
    assert found["broken"] == [] and found["truncated"] == ["run (turn 0: restaurant)"]
    b["hops"][0]["output"]["features"][-1]["id"] = 8  # an untruncated set differs
    assert compare_rows(a, b)["broken"]


def test_diff_ignores_the_order_of_the_query_apis_sets():
    from e2e.compare import normalise
    a = {"sets": {"distinct_sets": ["bank", "pharmacy"], "stats": {"bank": 2, "pharmacy": 1}}}
    b = {"sets": {"distinct_sets": ["pharmacy", "bank"], "stats": {"pharmacy": 1, "bank": 2}}}
    assert normalise(a) == normalise(b)
