"""Bundle lab: property rows, the `prop` source and the import proposal's ranking (invented data)."""

import pandas as pd

from bundle_lab import changes, properties
from bundle_lab.sheet import Bundle
from spot_api.chat.descriptors import _property_spec

SHEET = pd.DataFrame([
    {"index": "aaaa-1", "descriptors": "lift|elevator", "area/point": "point", "core/prop": "prop",
     "tags": "elevator=yes"},
    {"index": "bbbb-2", "descriptors": "floors|levels", "area/point": "point", "core/prop": "prop",
     "tags": "building:levels=***numeric***"},
    {"index": "cccc-3", "descriptors": "cafe", "area/point": "point", "core/prop": "core", "tags": "amenity=cafe"},
])

ENTRIES = [
    {"id": "P1", "kind": "new_property", "group": "contact", "descriptors": "phone number|telephone number",
     "tags": "phone=***any***, contact:phone=***any***", "fields": ["phone"], "answers": ["has phone"]},
    {"id": "P2", "kind": "new_property", "group": "access", "descriptors": "free of charge", "tags": "fee=no",
     "answers": ["gratis"]},
    {"id": "P3", "kind": "new_property", "group": "access", "descriptors": "with a fee", "tags": "fee=yes",
     "fields": ["fee"]},
    {"id": "P4", "kind": "descriptor_add", "group": "descriptor_add", "bundle": "bbbb", "add": "number of floors"},
    {"id": "P5", "kind": "fix", "group": "tags", "bundle": "aaaa", "tags": "highway=elevator"},
    {"id": "P6", "kind": "fix", "group": "tags", "bundle": "aaaa", "field": "core/prop", "before": "prop",
     "after": "core/prop"},
]

FIELDS = {"phone": {"key": "phone", "type": "tel"}, "fee": {"key": "fee", "type": "check"},
          "ele": {"key": "ele", "type": "number"}, "roof/shape": {"key": "roof:shape", "type": "combo"}}
LABELS = {"phone": {"label": "Telephone", "terms": ["phone number", "tel"]}, "fee": {"label": "Fee"},
          "ele": {"label": "Elevation (Meters)", "terms": ["altitude"]}, "roof/shape": {"label": "Roof Shape"}}


def test_rows_apply_alone_and_together():
    rows = [properties.to_row(e, SHEET) for e in ENTRIES]
    for r in rows:
        changes.apply_rows(SHEET, [r])
    out = changes.apply_rows(SHEET, rows)
    by_name = {d.split("|")[0]: r for d, r in zip(out["descriptors"], out.to_dict(orient="records"))}
    assert by_name["phone number"]["core/prop"] == "prop"
    assert by_name["phone number"]["tags"] == "phone=***any***, contact:phone=***any***"
    assert by_name["lift"]["tags"] == "elevator=yes, highway=elevator"
    assert by_name["lift"]["core/prop"] == "core/prop"
    assert by_name["floors"]["descriptors"] == "floors|levels|number of floors"
    assert {r["group"] for r in rows} == {"new_property", "descriptor_add", "tags"}
    assert all(r["source"].startswith("properties:") for r in rows)


def test_value_type_reads_tags_as_the_chat_does():
    kinds = {"flag": "flag (no value)", "numeric": "number (=, <, >)"}
    for tags in ("phone=***any***", "fee=no", "maxspeed=***numeric***", "roof:shape=***example***",
                 "operator~***example***"):
        spec = _property_spec(0, ["x"], tags)
        expected = kinds.get(spec.kind) or ("text search (~)" if spec.operator == "~" else "exact value (=)")
        assert properties.value_type(tags) == expected
    assert properties.query_support("phone=***any***, contact:phone=***any***") == "key exists (tags ? key)"
    assert properties.query_support("operator~***example***") == "text regex over letters and digits"


def test_field_phrases_strip_units_and_follow_the_key():
    assert properties.field_phrases(FIELDS, LABELS, "ele") == ["elevation", "altitude"]
    assert properties.field_phrases(FIELDS, LABELS, "roof:shape") == ["roof shape"]
    assert properties.field_phrases(FIELDS, LABELS, "website") == []
    assert properties.canonical_labels(FIELDS, LABELS, ENTRIES[2]) == {"fee"}


def test_prop_phrases_expect_every_row_of_the_key_and_relabel_tested_answers():
    phrases, relabel = properties.prop_phrases(ENTRIES, SHEET, FIELDS, LABELS, tested={"gratis"},
                                               descriptors={"phone number"})
    p1, p2, p3 = (changes.new_id(i) for i in ("P1", "P2", "P3"))
    assert phrases["telephone"] == [p1] and phrases["tel"] == [p1]
    assert "phone number" not in phrases                  # a descriptor is no test phrase
    assert sorted(phrases["fee"]) == sorted([p2, p3])     # the field's key is used by both fee rows
    assert phrases["has phone"] == [p1]                   # an answer no other source holds
    assert relabel == {"gratis": [p2]}                    # an answer another source holds


def test_greedy_order_counts_bundles_unblocked_by_each_key():
    blocked = {"b1": {frozenset({"craft"})}, "b2": {frozenset({"craft"})},
               "b3": {frozenset({"phone", "contact:phone"}), frozenset({"phone"})},
               "b4": {frozenset({"route", "network"})}}
    order = properties.greedy_order(blocked, {"craft": 10, "phone": 50, "route": 5, "network": 7, "contact:phone": 9})
    assert order[0] == ("craft", 2, 2)
    assert order[1] == ("phone", 1, 3)
    assert [k for k, n, _ in order[2:]] == ["contact:phone", "network", "route"]   # unblock nothing alone
    assert all(n == 0 for _, n, _ in order[2:])


def test_missing_alternatives_and_stored_bytes():
    b = Bundle("x", ("shop",), "shop=bakery, craft=bakery AND name~***example***", "core", "point")
    assert properties.missing_alternatives(b, {"shop", "name"}) == {frozenset(), frozenset({"craft"})}
    assert properties.missing_alternatives(b, {"name"}) == {frozenset({"shop"}), frozenset({"craft"})}
    assert properties.stored_bytes(1000, "phone", 12.0) == 1000 * (5 + 12 + 8)
    assert properties.stored_bytes(1000, "phone", None) is None
