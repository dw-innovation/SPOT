"""bundle_lab.tagsearch_tune: the emulated scorings, the threshold choice and the invented words (no
Elasticsearch, invented numbers)."""

import numpy as np

from bundle_lab.tagsearch_tune import choose, index_body, invented_words, live_rank, query_body, s1_rank, sweep


def test_puts_the_meaning_before_one_shared_word():
    # descriptors 0 ("street", bundle 0) and 1 ("streetlight", bundle 1): BM25 only for "street"
    row = np.array([0.45, 0.93])
    doc_bundle = np.array([0, 1])
    assert [b for b, _ in s1_rank({0: 3.75}, row, doc_bundle, 2, 0.2)] == [1, 0]
    # today's sum: 3.75 + 0.725 for the street against 0.965
    assert [b for b, _ in live_rank({0: 3.75}, row, [0, 1], k=2)] == [0, 1]


def test_ties_go_to_the_cosine_then_the_bundle():
    # bundle 0: 0.2 * 1 + 0.8 * 0.5 = 0.6; bundle 1: 0.8 * 0.75 = 0.6, the higher cosine; bundle 2 = bundle 0
    row = np.array([0.5, 0.75, 0.5])
    ranked = s1_rank({0: 2.0, 2: 2.0}, row, np.array([0, 1, 2]), 3, 0.2)
    assert [b for b, _ in ranked] == [1, 0, 2]
    assert all(abs(score - 0.6) < 1e-9 for _, score in ranked)


def test_live_rank_keeps_the_cut_and_one_hit_per_bundle():
    row = np.array([0.9, 0.8, -0.5])
    ranked = live_rank({}, row, [0, 0, 1], k=3)
    assert [b for b, _ in ranked] == [0]            # the third scores (1 - 0.5) / 2 = 0.25 < 0.5


def test_the_threshold_keeps_the_right_answers_and_drops_the_negatives():
    top1 = ([["user", "dev", f"r{i}", 1, 0.6 + i / 100, "b"] for i in range(100)]
            + [["descriptors", "all", f"d{i}", 1, 1.0, "b"] for i in range(10)]
            + [["neg_invented", "dev", f"n{i}", 0, 0.3 + i / 100, "b"] for i in range(20)])
    picked = choose(top1, keep_right=0.99, lo=0.0, hi=1.0, step=0.01)
    assert picked["t"] == 0.61                       # drops only r0 (0.60) of the 100 right answers
    assert picked["dev"]["negatives_dropped"] == 1.0
    assert sweep(top1, "dev", 0.4)["negatives_dropped"] == 0.5


def test_invented_words_are_no_words():
    words = invented_words(50, known={"bar", "cafe"})
    assert len(words) == len(set(words)) == 50
    assert invented_words(50, known={"bar", "cafe"}) == words      # a fixed seed
    assert not {"bar", "cafe"} & {w for p in words for w in p.split()}


def test_the_analyzer_variants():
    assert query_body("today", "x") == {"match": {"name": "x"}}
    assert len(query_body("joined", "x")["bool"]["should"]) == 2
    body = index_body("joined")
    assert set(body["mappings"]["properties"]["name"]["fields"]) == {"words", "joined"}
    assert body["settings"]["analysis"]["filter"]["joined_words"]["token_separator"] == ""
