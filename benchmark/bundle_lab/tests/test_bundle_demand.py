"""Bundle lab, user demand: phrase normalisation, tag lookup and the classification (invented data)."""

import json

from bundle_lab import demand
from bundle_lab.demand import classify, norm_phrase, norm_tag, tag_pairs, user_testset_rows


def test_norm_phrase():
    assert norm_phrase("  The Water  Tower. ") == "water tower"
    assert norm_phrase("an ice-cream shop!") == "ice-cream shop"
    assert norm_phrase("ＣＡＦＥ") == "cafe"                 # NFKC
    assert norm_phrase("children’s playground") == "children's playground"
    assert norm_phrase("theatre") == "theatre"               # "the" only as a whole word


def test_tag_pairs_and_norm_tag():
    assert tag_pairs("amenity=bar, amenity=pub") == {"amenity=bar", "amenity=pub"}
    assert tag_pairs("height>***numeric***") == {"height=*"}
    assert tag_pairs("amenity=pub AND theme=irish") == {"amenity=pub", "theme=irish"}
    assert norm_tag(" Amenity = cafe ") == "amenity=cafe"
    assert norm_tag("opening_hours") == "opening_hours=*"
    assert norm_tag("") == ""


RANKED = [("bars", "i1", 9.0), ("cafes", "i2", 7.0)]
TAGS = {"amenity=bar": ["bars"], "amenity=cafe": ["cafes"], "amenity=fountain": ["fountains"],
        "opening_hours=*": ["hours"]}


def test_classify_hit_wrong_missing():
    assert classify({"osm": True, "attribute": False, "correct": 1, "tag": "amenity=bar"}, RANKED, TAGS) == \
        ("hit", ["bars"], 1)
    assert classify({"osm": True, "attribute": False, "correct": 2, "tag": "amenity=cafe"}, RANKED, TAGS) == \
        ("wrong", ["cafes"], 2)
    # no candidate fits, but the sheet holds the judge's tag: the right bundle exists and lost
    assert classify({"osm": True, "attribute": False, "correct": 0, "tag": "amenity=fountain"}, RANKED, TAGS) == \
        ("wrong", ["fountains"], 0)
    assert classify({"osm": True, "attribute": False, "correct": 0, "tag": "amenity=bench"}, RANKED, TAGS) == \
        ("missing", [], 0)
    # a candidate number beyond the list is ignored
    assert classify({"osm": True, "attribute": False, "correct": 7, "tag": ""}, RANKED, TAGS)[0] == "missing"


def test_classify_attribute_and_not_osm():
    assert classify({"osm": False, "attribute": False, "correct": 1, "tag": ""}, RANKED, TAGS) == ("not_osm", [], 0)
    # an attribute with a value finds its property bundle by key
    assert classify({"osm": True, "attribute": True, "correct": 0, "tag": "opening_hours=24/7"}, RANKED, TAGS) == \
        ("attribute", ["hours"], 0)
    assert classify({"osm": True, "attribute": True, "correct": 0, "tag": "phone=*"}, RANKED, TAGS) == \
        ("attribute", [], 0)


def test_user_testset_rows_only_with_a_right_bundle_and_split():
    info = {"bars": {"imr": "B"}, "hours": {"imr": "H"}}
    rows = [{"phrase": f"p{i}", "class": "hit", "right_ids": ["bars"], "prompts": 3} for i in range(10)]
    rows += [{"phrase": "opening times", "class": "attribute", "right_ids": ["hours"], "prompts": 5},
             {"phrase": "unicorn", "class": "missing", "right_ids": [], "prompts": 9},
             {"phrase": "graffiti", "class": "not_osm", "right_ids": [], "prompts": 9}]
    out = user_testset_rows(rows, info)
    assert {r["phrase"] for r in out} == {f"p{i}" for i in range(10)} | {"opening times"}
    assert {r["source"] for r in out} == {"user"}
    assert next(r for r in out if r["phrase"] == "opening times")["kind"] == "prop"
    assert sum(r["split"] == "dev" for r in out) == round(11 * 0.7)
    assert out == user_testset_rows(rows, info)               # the split is fixed


def test_spend_sums_usage_at_list_prices(tmp_path):
    path = tmp_path / "usage.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in [
        {"model": "GPT-oss-120b", "prompt_tokens": 1_000_000, "completion_tokens": 0},
        {"model": "GPT-oss-120b", "prompt_tokens": 0, "completion_tokens": 1_000_000}]) + "\n")
    s = demand.spend(path)
    assert s["models"]["GPT-oss-120b"]["calls"] == 2
    assert s["usd"] == 0.75


def test_records_accepts_a_bare_list_and_skips_malformed_items():
    assert demand.records({"requests": [{"n": 1}, {"x": 2}, "junk"]}, "requests") == [{"n": 1}]
    assert demand.records([{"n": 2, "items": []}], "requests") == [{"n": 2, "items": []}]
    assert demand.records("nonsense", "requests") == []
