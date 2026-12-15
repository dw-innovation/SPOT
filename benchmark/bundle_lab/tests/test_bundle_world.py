"""Bundle lab: world sources (taginfo, wiki, iD) and the import key table (invented data)."""

import json
from pathlib import Path

import pytest

from bundle_lab import imports, world
from bundle_lab.sheet import Bundle


def bundle(tags, bid="b1", descriptors=("thing",)):
    return Bundle(id=bid, descriptors=tuple(descriptors), tags=tags, kind="core", geometry="point")


def test_bundle_filters_number_the_alternatives_and_mark_and_groups():
    fs = world.bundle_filters(bundle("amenity=cafe, amenity=***any*** AND cuisine=coffee_shop"))
    assert [(f["key"], f["value"], f["in_and"], f["group"]) for f in fs] == [
        ("amenity", "cafe", False, 0), ("amenity", "***any***", True, 1), ("cuisine", "coffee_shop", True, 1)]
    # a single AND group is one alternative
    fs = world.bundle_filters(bundle("power=plant AND plant:source=wind"))
    assert {f["group"] for f in fs} == {0} and all(f["in_and"] for f in fs)


def test_coverage_counts_exact_tags_and_lone_wildcards_only():
    index = world.sheet_tag_index([
        bundle("amenity=cafe", "a"),
        bundle("amenity=***any*** AND cuisine=pizza", "b"),
        bundle("craft=***any***", "c"),
        bundle("name~^Old", "d"),
    ])
    assert world.covers(index, "amenity", "cafe")
    assert world.covers(index, "cuisine", "pizza")             # a tag inside an AND group counts as held
    assert not world.covers(index, "amenity", "bank")          # amenity=***any*** only inside an AND group
    assert world.covers(index, "craft", "carpenter")           # a lone wildcard covers every value ...
    assert not world.covers(index, "craft", "carpenter", wildcards=False)   # ... but not exactly
    assert world.covers(index, "name", "Old Mill", wildcards=False)          # "~" values are patterns
    popular = [{"key": "amenity", "value": "bank", "count_all": 5}, {"key": "amenity", "value": "cafe", "count_all": 9},
               {"key": "cuisine", "value": "kebab", "count_all": 7}, {"key": "shop", "value": "bakery", "count_all": 8}]
    assert [t["value"] for t in world.uncovered(popular, index)] == ["bakery", "bank"]   # main keys only


def test_parse_deprecated_template():
    text = """{{Deprecated features/item|lang={{{lang|}}}|date=2015-12-08
|dkey=amenity|dvalue=car_repair
|suggestion={{Tag|shop|car_repair}}
|redundant}}
{{Deprecated features/item|lang={{{lang|}}}|date=2009-10
|dkey=amenity|dvalue=garages
|suggestion={{Tag|amenity|parking}} +<br /> {{Tag|parking|}}<br /> '''or'''<br /> {{Tag|landuse|garages}}
|50}}
{{Deprecated features/item|lang={{{lang|}}}|date=2010
|dkey=wood
|suggestion={{Tag|leaf_type}}
|1}}"""
    rows = world.parse_deprecated_template(text)
    assert [(r["key"], r["value"]) for r in rows] == [("amenity", "car_repair"), ("amenity", "garages"), ("wood", "")]
    assert rows[0]["replacement"] == "shop=car_repair"
    assert rows[1]["replacement"] == "amenity=parking, parking, landuse=garages"
    assert rows[2]["replacement"] == "leaf_type"


def test_parse_wiki_titles_and_id_deprecated():
    assert world.parse_wiki_titles(["Tag:amenity=bar", "Key:wood", "Category:X", "DE:Tag:shop=bakery",
                                     "Tag:cycleway=opposite lane", "Key:man made"]) == [
        ("amenity", "bar"), ("wood", ""), ("cycleway", "opposite_lane"), ("man_made", "")]
    rows = world.parse_id_deprecated([
        {"old": {"amenity": "sauna"}, "replace": {"leisure": "sauna"}},
        {"old": {"highway": "ford"}, "replace": {"ford": "yes"}},
        {"old": {"a": "1", "b": "2"}, "replace": {}},               # multi-tag entries are left out
        {"old": {"railway": "platform"}, "replace": {"railway": "platform", "public_transport": "platform"}},
        {"old": {"wood": "*"}, "replace": {"leaf_type": "$1"}},
    ])
    assert [(r["key"], r["value"], r["replacement"]) for r in rows] == [
        ("amenity", "sauna", "leisure=sauna"), ("highway", "ford", "ford=yes"), ("wood", "", "leaf_type=$1")]


def test_id_presets_and_their_bundles():
    presets = {
        "amenity/cafe": {"tags": {"amenity": "cafe"}, "terms": []},
        "amenity/place_of_worship/christian": {"tags": {"amenity": "place_of_worship", "religion": "christian"}},
        "amenity": {"tags": {"amenity": "*"}},
        "hidden": {"tags": {"amenity": "cafe"}, "searchable": False},
    }
    tr = {"en": {"en": {"presets": {"presets": {
        "amenity/cafe": {"name": "Cafe", "terms": "coffee, tea house", "aliases": "Coffee Shop"},
        "amenity/place_of_worship/christian": {"name": "Church", "terms": "chapel"}}}}},
          "de": {"de": {"presets": {"presets": {"amenity/cafe": {"name": "Café", "terms": "Kaffeehaus"}}}}}}
    rows = {r["preset"]: r for r in world.id_presets(presets, tr)}
    assert "hidden" not in rows
    assert rows["amenity/cafe"]["terms_en"] == ["coffee", "tea house", "Coffee Shop"]
    assert rows["amenity/cafe"]["name_de"] == "Café"
    sheet = [bundle("amenity=cafe, amenity=coffee_shop", "cafe"),
             bundle("amenity=place_of_worship AND religion=christian", "church"),
             bundle("amenity=place_of_worship", "worship")]
    assert world.preset_bundles({"amenity": "cafe"}, sheet) == ["cafe"]
    assert world.preset_bundles({"amenity": "place_of_worship", "religion": "christian"}, sheet) == ["church"]
    assert world.preset_bundles({"amenity": "*"}, sheet) == []


def test_fetcher_reads_the_cache_and_never_fetches_offline(tmp_path):
    fetch = world.Fetcher(tmp_path, offline=True)
    url = "https://example.invalid/api"
    with pytest.raises(FileNotFoundError):
        fetch.get(url, {"q": "x"})
    fetch.path(f"{url}?q=x").write_text(json.dumps({"ok": 1}), "utf-8")
    assert fetch.get(url, {"q": "x"}) == {"ok": 1} and fetch.requests == 0


def test_import_classes_and_blocked_bundles():
    script, local = {"amenity", "shop"}, {"amenity", "shop", "craft"}
    assert imports.classify("amenity", script, local) == "kept"
    assert imports.classify("craft", script, local) == "unclear"
    assert imports.classify("colour", script, local) == "dropped"
    keep = {"amenity", "shop"}
    assert not imports.bundle_blocked(bundle("craft=tailor, shop=tailor"), keep)          # one alternative is enough
    assert imports.bundle_blocked(bundle("craft=tailor"), keep)
    assert imports.bundle_blocked(bundle("amenity=***any*** AND colour=red"), keep)        # every key of a group


def test_probe_query_follows_the_query_api_schema():
    query = imports.probe_query("craft", [13.37, 52.505, 13.42, 52.53])
    assert query["nodes"][0]["filters"] == [{"key": "craft", "operator": "=", "value": "***any***"}]
    schema = imports.ROOT / "schemas" / "imr.v2.json"  # the chat checkout's copy of the query API's
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(query, json.loads(schema.read_text("utf-8")))
