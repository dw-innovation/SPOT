"""The logged-conversation tools on invented rows (no log, no hub, no stack).

A conversation is a user's rows with less than ten minutes between two; duplicates, chatter, private rows and
self-harm rows are dropped and counted; places are swapped for recorded ones of the same kind and the swap is
stable inside a conversation; the sample is seeded; a turn's outcome and the measure count what the chat did."""

import json
import random

from e2e import realconv as rc


def row(user, ts, sentence, imr=None, lang="en", status="success"):
    return {"user": user, "ts": ts, "sentence": sentence, "imr": json.dumps(imr) if imr else None, "lang": lang,
            "status": status}


def imr_for(place, thing=None):
    nodes = [{"id": 0, "name": "x", "filters": [{"and": [{"key": "name", "operator": "=", "value": thing}]}]}] \
        if thing else [{"id": 0, "name": "cafe", "filters": []}]
    return {"area": {"type": "area", "value": place}, "nodes": nodes}


def test_a_pause_of_ten_minutes_starts_a_new_conversation_per_user():
    rows = [row("u1", 0, "cafes in Zedville"), row("u1", 300, "with a terrace"), row("u1", 1000, "banks in Zedville"),
            row("u2", 100, "pubs in Zedville")]
    found = rc.build_conversations(rows)
    assert sorted(len(c) for c in found) == [1, 1, 2]
    assert [r["sentence"] for r in found[0]] == ["cafes in Zedville", "with a terrace"]


def test_rows_are_dropped_and_counted():
    rows = [row("u1", 0, "cafes in Zedville"), row("u1", 10, "Cafes  in zedville"), row("u1", 20, "hello"),
            row("u1", 30, "write me at someone@example.org"), row("u1", 40, "123"),
            row("u2", 0, "I want to kill myself"), row("u2", 5, "benches in Zedville")]
    kept, counts = rc.clean_conversations(rc.build_conversations(rows))
    assert [[r["sentence"] for r in c] for c in kept] == [["cafes in Zedville"]]
    assert counts["dropped_duplicate"] == 1 and counts["dropped_chatter"] == 2 and counts["dropped_private"] == 1
    assert counts["self_harm_conversations"] == 1 and counts["self_harm_rows"] == 1


def test_long_conversations_are_cut_and_counted():
    rows = [row("u1", i, f"banks in Zedville {'x' * i}") for i in range(9)]
    kept, counts = rc.clean_conversations(rc.build_conversations(rows))
    assert len(kept[0]) == rc.MAX_TURNS and counts["turns_cut"] == 3


def test_a_place_is_swapped_for_a_recorded_one_and_stays_the_same_in_the_conversation():
    conversation = [row("u1", 0, "cafes in Zedville", imr_for("Zedville")),
                    row("u1", 5, "and pubs in zedville too", imr_for("Zedville"))]
    sentences, mapping, complete = rc.swap_conversation(conversation, "k")
    assert complete and "zedville" not in " ".join(sentences).casefold()
    fake = mapping["zedville"]
    assert fake in rc.CITIES and all(fake in s for s in sentences)


def test_a_misspelt_place_is_found_by_its_look_and_an_unfound_one_is_incomplete():
    near = [row("u1", 0, "cafes in Zedvile", imr_for("Zedville"))]
    sentences, _, complete = rc.swap_conversation(near, "k")
    assert complete and "Zedvile" not in sentences[0]
    far = [row("u1", 0, "cafes somewhere", imr_for("Zedville"))]
    assert rc.swap_conversation(far, "k")[2] is False


def test_the_kind_of_a_place_decides_the_pool_and_coordinates_move_to_bonn():
    assert rc.place_kind("Kreis Zedburg") == "region" and rc.place_kind("Hauptstr. 4") == "address"
    assert rc.place_kind("Скопје") == "cyrillic" and rc.place_kind("Zedville, Germany") == "city"
    sentences, mapping, complete = rc.swap_conversation([row("u1", 0, "benches near 12.3456, 65.4321")], "k")
    assert "12.3456" not in sentences[0] and "50.7" in sentences[0] and complete


def test_a_named_shop_and_a_street_are_swapped():
    conversation = [row("u1", 0, "Quuxmart in Zedville", imr_for("Zedville", "Quuxmart"))]
    sentences, mapping, _ = rc.swap_conversation(conversation, "k")
    assert "Quuxmart" not in sentences[0] and mapping["quuxmart"] in rc.SHOPS


def test_the_sample_is_seeded_whole_conversations_and_spread_over_lengths_and_languages():
    rng = random.Random(1)
    conversations = []
    for u in range(300):
        n = rng.choice([1, 1, 1, 2, 3, 4, 6])
        lang = rng.choice(["en", "en", "en", "de", "fr"])
        conversations.append([row(f"u{u}", i, f"s{u}-{i}", lang=lang) for i in range(n)])
    first = rc.sample_conversations(conversations, 200, seed=3)
    again = rc.sample_conversations(conversations, 200, seed=3)
    other = rc.sample_conversations(conversations, 200, seed=4)
    assert [c[0]["user"] for c in first] == [c[0]["user"] for c in again] != [c[0]["user"] for c in other]
    assert 190 <= sum(len(c) for c in first) <= 215
    assert {len(c) for c in first} >= {1, 2, 3, 6}
    langs = {rc.language_of(c) for c in first}
    assert langs == {"en", "de", "other"}


def test_a_turns_outcome_is_one_word():
    assert rc.turn_outcome({"status": "failed", "hop": "search"}) == "search_failed"
    assert rc.turn_outcome({"refusal": {"category": "off_topic"}}) == "declined"
    assert rc.turn_outcome({"count": 3}) == "searched_some" and rc.turn_outcome({"count": 0}) == "searched_empty"
    assert rc.turn_outcome({"limitations": ["external_data"]}) == "limit_only"
    assert rc.turn_outcome({"changed": True}) == "query_not_run" and rc.turn_outcome({}) == "answered"


def test_measure_counts_outcomes_notes_and_suspect_declines():
    def turn(user, **kw):
        return {"user": user, "status": "ok", **kw}
    q = {"entities": [{"id": 0, "name": "cafe"}], "relations": []}
    rows = [
        {"case_id": "a", "status": "ok", "turns": [turn("cafes within 300 m", query=q, changed=True, count=2),
                                                    turn("is it going to rain", refusal={"category": "off_topic"})]},
        {"case_id": "b", "status": "harness_error", "turns": []},
    ]
    meta = {"a": {"language": "de", "turns": [{"length": "short (<30)", "logged_ok": True},
                                              {"length": "short (<30)", "logged_ok": True}]}}
    summary = rc.measure(rows, meta, lambda message, query, limits=(): ["a distance of 300 m is missing"])
    assert summary["turns"] == 2 and summary["harness_runs"] == 1
    assert summary["outcomes"] == {"searched_some": 1, "declined": 1}
    assert summary["with_coverage_note"] == 1 and summary["note_kinds"] == {"distance": 1}
    assert summary["suspect_declines"] == 1
    assert summary["by"]["language"]["de"]["turns"] == 2 and summary["by"]["position"]["2"]["declined"] == 1
    assert "suspect" in rc.render_measure(summary)


def test_the_cases_expect_nothing_and_the_report_of_labelled_cases_counts_right_in_all_runs():
    cases = rc.to_cases({"rc-001": ["a", "b"]})
    assert cases == [{"id": "rc-001", "group": "real-unlabelled", "turns": [{"user": "a"}, {"user": "b"}]}]

    def run_row(case, run, status, check=""):
        turn = {"user": "x", "checks": {"query": check}, "error": check}
        return {"case_id": case, "run_index": run, "group": "real-labelled", "split": "dev", "status": status,
                "failed_turn": 0 if status == "failed" else None, "failed_hop": "chat" if status == "failed" else None,
                "turns": [turn]}
    rows = [run_row("l1", r, "ok") for r in range(3)] + [run_row("l2", 0, "ok"), run_row("l2", 1, "failed", "differs"),
                                                          run_row("l2", 2, "ok")]
    text = rc.labelled_report(rows, 3)
    assert "right in all 3: 1 (50.0%), flaky 1" in text and "'chat': 1" in text and "'query': 1" in text
