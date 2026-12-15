"""Bundle lab: sheet parsing, IMR conversion, the retrieval test's scoring (invented data)."""

import pandas as pd
import pytest

from bundle_lab import hub_usage
from bundle_lab.retrieval import (descriptor_rows, gold_phrases, rank_of, ranked_bundles, split_70_30,
                                  summarise)
from bundle_lab.sheet import Bundle, bundles, index_rows, read_sheet, split_descriptors, tags_to_imr


def test_split_descriptors_strips_lowercases_and_dedups_in_order():
    assert split_descriptors(" Pub| bar |PUB||Tavern ") == ("pub", "bar", "tavern")


def test_tags_to_imr_like_tags_to_imr_py():
    assert tags_to_imr("amenity=bar, amenity=pub") == [{"or": [
        {"key": "amenity", "operator": "=", "value": "bar"},
        {"key": "amenity", "operator": "=", "value": "pub"}]}]
    # a single tag is still an "or" block, as in the original
    assert tags_to_imr("amenity=cafe") == [{"or": [{"key": "amenity", "operator": "=", "value": "cafe"}]}]
    # one AND group alone is passed through
    assert tags_to_imr("amenity=pub AND theme=irish") == [{"and": [
        {"key": "amenity", "operator": "=", "value": "pub"},
        {"key": "theme", "operator": "=", "value": "irish"}]}]
    # key and value unions expand to all pairs; brackets and quotes are stripped
    assert tags_to_imr('[shop|craft]="tailor|dressmaker"') == [{"or": [
        {"key": "shop", "operator": "=", "value": "tailor"},
        {"key": "shop", "operator": "=", "value": "dressmaker"},
        {"key": "craft", "operator": "=", "value": "tailor"},
        {"key": "craft", "operator": "=", "value": "dressmaker"}]}]
    assert tags_to_imr("height>***numeric***")[0]["or"][0]["operator"] == ">"
    assert tags_to_imr("name~***example***")[0]["or"][0] == {"key": "name", "operator": "~", "value": "***example***"}


def test_read_sheet_csv_semicolon_cp1252(tmp_path):
    path = tmp_path / "bundles.csv"
    text = "index;descriptors;area/point;core/prop;tags\nb1;Café|coffee shop;point;core;amenity=cafe\n"
    path.write_bytes(text.encode("cp1252"))
    result = bundles(read_sheet(path))
    assert result == [Bundle("b1", ("café", "coffee shop"), "amenity=cafe", "core", "point")]


def test_index_rows_one_per_descriptor():
    rows = index_rows([Bundle("b1", ("pub", "bar"), "amenity=pub", "core", "point")])
    assert [r["key"] for r in rows] == ["pub", "bar"]
    assert all(r["cluster_id"] == "b1" and r["descriptors"] == ["pub", "bar"] for r in rows)


SHEET = [
    Bundle("pubs", ("pub", "bar"), "amenity=pub, amenity=bar", "core", "point"),
    Bundle("cafes", ("cafe", "coffee shop"), "amenity=cafe", "core", "point"),
    Bundle("height", ("height", "tall"), "height>***numeric***", "prop", ""),
    Bundle("both", ("tower",), "man_made=tower", "core/prop", ""),
]


def test_gold_phrases_maps_like_compare_and_keeps_heldout_apart():
    gold = [
        ("dev sentence", {"entities": [{"name": "Pub", "properties": [{"name": "height", "value": "5 m"}]},
                                       {"name": "unknown thing"}]}),
        ("held sentence", {"entities": [{"name": "coffee-shop"}, {"name": "pub"}]}),
    ]
    rows, unmapped = gold_phrases(gold, SHEET, is_holdout=lambda s: s.startswith("held"))
    by_phrase = {(r["phrase"], r["kind"]): r for r in rows}
    assert by_phrase[("pub", "core")]["split"] == "dev"            # seen in a dev sentence
    assert by_phrase[("coffee-shop", "core")]["split"] == "holdout"
    assert by_phrase[("coffee-shop", "core")]["expected_ids"] == ["cafes"]
    assert by_phrase[("height", "prop")]["expected_ids"] == ["height"]
    assert unmapped == ["core:unknown thing"]
    rows, _ = gold_phrases(gold, SHEET, is_holdout=lambda s: False, hand_labels={"core:unknown thing": ["pubs", "gone"]})
    hand = [r for r in rows if r["source"] == "gold_hand"]
    assert [(r["phrase"], r["expected_ids"]) for r in hand] == [("unknown thing", ["pubs"])]


def test_descriptor_rows_expect_their_own_bundle():
    rows = {r["phrase"]: r for r in descriptor_rows(SHEET)}
    assert rows["coffee shop"]["expected_ids"] == ["cafes"]
    assert rows["tower"]["split"] == "all"


def _hit(bundle, score, imr):
    return {"_score": score, "_source": {"cluster_id": bundle, "imr": imr}}


def test_ranking_dedups_bundles_and_matches_by_id_or_tags():
    hits = [_hit("a", 9.0, [1]), _hit("a", 8.0, [1]), _hit("b", 7.0, [2]), _hit("c", 0.4, [3])]
    ranked = ranked_bundles(hits)
    assert [b for b, _ in ranked] == ["a", "b"]                      # duplicate and low score dropped
    row = {"expected_ids": ["b"], "expected_imrs": []}
    assert rank_of(row, ranked) == 2
    renamed = {"expected_ids": ["old-id"], "expected_imrs": [ranked[1][1]]}
    assert rank_of(renamed, ranked) == 2                             # same tags under a new id
    assert rank_of({"expected_ids": ["z"], "expected_imrs": []}, ranked) == 0


def test_summarise_hit_rates_and_mrr():
    rows = [{"source": "gold", "split": "dev"}] * 3 + [{"source": "gold", "split": "holdout"}]
    scores = summarise(rows, [1, 2, 0, 6])
    assert scores["gold/dev"] == {"n": 3, "hit@1": pytest.approx(1 / 3, abs=1e-4),
                                  "hit@5": pytest.approx(2 / 3, abs=1e-4), "mrr": pytest.approx(0.5, abs=1e-4)}
    assert scores["gold/holdout"]["hit@5"] == 0 and scores["gold/all"]["n"] == 4


def test_split_70_30_is_fixed():
    phrases = [f"phrase {i}" for i in range(100)]
    first = split_70_30(phrases)
    assert first == split_70_30(list(reversed(phrases)))
    assert sum(v == "dev" for v in first.values()) == 70


def test_hub_usage_prices_known_models():
    hub_usage._usage.clear()

    class Usage:
        prompt_tokens, completion_tokens, prompt_tokens_details = 1_000_000, 100_000, None

    hub_usage.record("GPT-oss-120b", Usage())
    hub_usage.record("unknown-model", Usage())
    out = hub_usage.report()
    assert out["models"]["GPT-oss-120b"]["usd"] == pytest.approx(0.21)
    assert out["models"]["unknown-model"]["usd"] is None and out["priced"] is False
    hub_usage._usage.clear()
