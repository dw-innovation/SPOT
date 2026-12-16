"""Readings the prompt without gold examples lost, as rules.

Worked on the official benchmark's dev part only (its held-out part is for the scores): a cluster with no
spacing and no distance to another object is 50 m (the chat's tools and the gold standard use the same
default; the prompt said 100 m), a cluster's distance to another object also when it is a spatial term,
"in the vicinity of" is the 500 m of "in vicinity of", and an object a place has is its own entity with
"contains", not a property.
"""

from pathlib import Path

PROMPT = (Path(__file__).resolve().parents[4] / "data" / "nlp" / "data" / "prompt.txt").read_text(encoding="utf-8")


def _line(start: str) -> str:
    return next(line for line in PROMPT.splitlines() if line.strip().startswith(start))


def test_a_cluster_without_spacing_or_relation_is_50_m():
    rule = _line("If no spacing is mentioned at all")
    assert "or 50 m if it has no distance to another entity" in rule and "100 m if there is none" not in rule
    assert "spatial term" in rule and "only inside another entity" in rule


def test_vicinity_is_500_m():
    assert '"in the vicinity of"' in _line("- 500 m:") and '"vicinity"' in _line("- 500 m:")
    assert "vicinity" not in _line("- 250 m:")


def test_an_object_a_place_has_is_an_entity_with_contains():
    rule = _line("- An object that a place has or holds")
    assert '"contains" relation (source = the place)' in rule and "never a property" in rule
