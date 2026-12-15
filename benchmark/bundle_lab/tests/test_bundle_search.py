"""Bundle lab: score fusion, non-English test rows and the patched tag search's fusion (invented data)."""

import pytest

from bundle_lab import search_exp, tagsearch_fusion


def test_sum_is_the_live_fusion_and_lets_a_shared_word_win():
    # doc 0 "street" shares a word (BM25 3.0) but is far in meaning; doc 1 "streetlight" is the close one
    bm25 = {0: 3.0}
    cos = {0: 0.2, 1: 0.95, 2: 0.5}
    knn = [1, 2, 0]
    assert search_exp.fuse("sum_k10", bm25, cos, knn) == [0, 1, 2]
    assert search_exp.fuse("knn", bm25, cos, knn) == [1, 2, 0]
    assert search_exp.fuse("bm25", bm25, cos, knn) == [0]
    # normalised: 0.3 * 1 + 0.7 * 0.2 = 0.44 for "street" < 0.7 * 0.95 for "streetlight"
    assert search_exp.fuse("norm0.3", bm25, cos, knn)[0] == 1
    assert search_exp.fuse("norm0.9", bm25, cos, knn)[0] == 0
    # rrf: 1/(10+1) + 1/(10+3) for doc 0 beats 1/(10+1) for doc 1
    assert search_exp.fuse("rrf10", bm25, cos, knn)[:2] == [0, 1]


def test_sum_keeps_only_the_k_nearest_and_the_confidence_cut():
    bm25 = {3: 0.2}
    cos = {0: 0.9, 1: 0.8, 2: 0.7, 3: 0.1}
    order = search_exp.fuse("sum_k2", bm25, cos, [0, 1, 2, 3])
    assert order == [0, 1]              # doc 2 is not among the 2 nearest, doc 3 scores 0.2 < 0.5
    assert search_exp.fuse("bm25and_sum_k2", bm25, cos, [0, 1, 2, 3], bm25_and={2: 4.0})[0] == 2
    with pytest.raises(ValueError):
        search_exp.fuse("max", bm25, cos, [0])


def test_documents_reduce_to_bundles_in_rank_order_and_the_dev_score():
    assert search_exp.to_bundles([4, 1, 2, 3, 0], doc_bundle=[0, 1, 1, 2, 0]) == [0, 1, 2]
    rows = [{"split": "dev", "source": "user"}, {"split": "holdout", "source": "user"},
            {"split": "dev", "source": "user_ml"}, {"split": "dev", "source": "wiki"}]
    assert search_exp.dev_score(rows, [2, 1, 1, 0]) == 0.5
    assert search_exp.dev_score(rows, [2, 1, 1, 0], ("user_ml",)) == 1.0


def test_user_ml_rows_keep_non_english_originals_of_test_phrases():
    user = [{"phrase": "bus stop", "kind": "core", "split": "dev", "expected_ids": ["b1"], "expected_imrs": ["x"]}]
    extract = [
        {"lang": "de", "items": [{"text": "Bushaltestelle", "en": "bus stop"}, {"text": "Kiosk", "en": "kiosk"}]},
        {"lang": "de", "items": [{"text": "Bushaltestelle.", "en": "bus stop"}]},
        {"lang": "fr", "items": [{"text": "bus stops", "en": "bus stop"}]},          # an English plural
        {"lang": "en", "items": [{"text": "bus halt", "en": "bus stop"}]},           # an English prompt
    ]
    rows = search_exp.user_ml_rows(extract, user, english={"bus stop"})
    assert [(r["phrase"], r["lang"], r["prompts"], r["split"], r["expected_ids"]) for r in rows] == [
        ("bushaltestelle", "de", 2, "dev", ["b1"])]


def test_wiki_ml_rows_and_the_sample_per_language():
    presets = [{"preset": "amenity/cafe", "name_de": "Café", "terms_de": ["Kaffeehaus"], "name_fr": "Café",
                "terms_fr": ["salon de thé"]},
               {"preset": "shop/none", "name_de": "Nichts", "terms_de": []}]
    rows = search_exp.wiki_ml_rows(presets, {"amenity/cafe": ["c1"]}, {"c1": "imr-c1"}, english={"café"})
    assert [(r["phrase"], r["lang"]) for r in rows] == [("kaffeehaus", "de"), ("salon de thé", "fr")]
    assert all(r["expected_imrs"] == ["imr-c1"] and r["split"] in ("dev", "holdout") for r in rows)
    many = [{"phrase": f"p{i}", "lang": "de" if i % 2 else "fr"} for i in range(10)]
    sample = search_exp.sample_per_lang(many, 2)
    assert len(sample) == 4 and sample == search_exp.sample_per_lang(many, 2)


def hit(name, score, bundle="b"):
    return {"_score": score, "_source": {"name": name, "cluster_id": bundle, "imr": [], "descriptors": [name]}}


def test_the_patched_api_fuses_like_the_emulation():
    bm25 = [hit("street", 3.0, "s")]
    cos = [{"_score": 1.2, "_source": {"name": "street"}}]                 # cosine 0.2 (+1 in the script)
    knn = [hit("streetlight", (1 + 0.95) / 2, "l"), hit("street", (1 + 0.2) / 2, "s")]
    ranked = tagsearch_fusion.fuse_hits(bm25, cos, knn, fusion="norm", weight=0.3)
    assert [s["name"] for _, s in ranked] == ["streetlight", "street"]
    assert ranked[0][0] == pytest.approx(0.7 * 0.95)
    emulated = search_exp.fuse("norm0.3", {0: 3.0}, {0: 0.2, 1: 0.95}, [1, 0])
    assert emulated == [1, 0]
    ranked = tagsearch_fusion.fuse_hits(bm25, cos, knn, fusion="rrf", rrf_k=10)
    assert [s["name"] for _, s in ranked] == ["street", "streetlight"]
    with pytest.raises(ValueError):
        tagsearch_fusion.fuse_hits(bm25, cos, knn, fusion="max")


def test_team_package_finds_rows_that_build_on_earlier_rows():
    from bundle_lab import team
    from bundle_lab.changes import new_id
    rows = [
        {"id": "L1", "kind": "fix", "bundle_index": "a", "field": "descriptors", "before": "bar", "after": "cocktail bar"},
        {"id": "G1", "kind": "fix", "bundle_index": "a", "field": "descriptors", "before": "cocktail bar", "after": "lounge"},
        {"id": "G2", "kind": "new_core", "bundle_index": "", "field": "bundle", "before": "", "after": "descriptors: tea room"},
        {"id": "G3", "kind": "descriptor_add", "bundle_index": new_id("G2"), "field": "descriptors", "before": "",
         "after": "tea house"},
        {"id": "G4", "kind": "fix", "bundle_index": "b", "field": "descriptors", "before": "bar", "after": "pub"},
    ]
    assert team.dependencies(rows) == {"G1": ["L1"], "G3": ["G2"]}


def test_team_drop_note_names_dropped_fixes_and_asked_for_bundles():
    import pandas as pd
    from bundle_lab.team import drop_note
    team = pd.DataFrame([
        {"id": "L1", "kind": "fix", "bundle_name": "tea room", "evidence": "typo", "trial_verdict": "drop: x"},
        {"id": "P1", "kind": "new_property", "bundle_name": "fax number", "evidence": "users: 'fax' 2 (sum 2)",
         "trial_verdict": "drop: y"},
        {"id": "G1", "kind": "new_core", "bundle_name": "kiosk", "evidence": "users: 'kiosk' 1",
         "trial_verdict": "keep: z"},
    ])
    note = drop_note(team)
    assert "L1 (tea room)" in note and "P1 (fax number)" in note and "G1" not in note
    assert "not a recommendation" in note
    assert drop_note(team.assign(trial_verdict="keep")) == "The trial dropped no row."
