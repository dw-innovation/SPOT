"""The placeholder values of the bundles leave the tag search in lower case (the fused
search applies `lowercase_placeholders` to every answer: test_fusion_ts1_ts4_ts15.py), with the
road bundle as the index holds it (`area:highway=***ANY***`).
"""

from app.search_engine.search_ops import lowercase_placeholders

ROAD = [{"or": [{"key": "highway", "operator": "=", "value": "primary"},
                {"and": [{"key": "area:highway", "operator": "=", "value": "***ANY***"}]}]}]


def test_the_road_bundle_answers_any_in_lower_case():
    imr = lowercase_placeholders(ROAD)
    assert imr[0]["or"][1]["and"][0]["value"] == "***any***"
    assert imr[0]["or"][0]["value"] == "primary"


def test_every_placeholder_and_nothing_else():
    imr = [{"or": [{"key": "name", "operator": "~", "value": "***Example***"},
                   {"key": "height", "operator": ">", "value": " ***NUMERIC*** "},
                   {"key": "brand", "operator": "=", "value": "LIDL"},
                   {"key": "ref", "operator": "=", "value": 7}]}]
    values = [leaf["value"] for leaf in lowercase_placeholders(imr)[0]["or"]]
    assert values == ["***example***", "***numeric***", "LIDL", 7]


def test_the_input_is_not_changed():
    lowercase_placeholders(ROAD)
    assert ROAD[0]["or"][1]["and"][0]["value"] == "***ANY***"
