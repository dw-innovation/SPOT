"""The small-CPU-model text parser, on invented model output (no network, no model
load, no GPU/CPU inference)."""

from __future__ import annotations

from image_lab import local_vlm


def test_numbered_lines_are_parsed_into_plain_words():
    text = "Assistant: 1. Building\n2. Lights\n3. Sign\n4. Sign\n5. Sign"
    assert local_vlm.parse_objects(text) == ["building", "lights", "sign"]


def test_a_trailing_full_stop_and_leading_article_are_stripped():
    text = "1. clock\n2. bell\n3. street lamp\n4. a building\n5. the street."
    assert local_vlm.parse_objects(text) == ["clock", "bell", "street lamp", "building", "street"]


def test_a_full_sentence_answer_yields_no_objects():
    text = "The street-level photo shows a series of metal beams and a metal framework."
    assert local_vlm.parse_objects(text) == []


def test_comma_separated_answer_is_parsed_too():
    text = "cafe, bench, street lamp, tree"
    assert local_vlm.parse_objects(text) == ["cafe", "bench", "street lamp", "tree"]


def test_duplicates_are_removed_keeping_the_first_order():
    text = "cafe, bench, cafe, tree"
    assert local_vlm.parse_objects(text) == ["cafe", "bench", "tree"]


def test_key_objects_drop_generic_nouns():
    assert local_vlm.pick_key_objects(["building", "sign", "clock", "fountain"]) == ["clock", "fountain"]


def test_key_objects_fall_back_to_the_first_word_when_everything_is_generic():
    assert local_vlm.pick_key_objects(["building", "sign", "window"]) == ["building"]


def test_key_objects_empty_when_nothing_was_parsed():
    assert local_vlm.pick_key_objects([]) == []
