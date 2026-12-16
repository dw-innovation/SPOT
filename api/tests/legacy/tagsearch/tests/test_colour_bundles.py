"""The colour sheet knows more colours.

The colour index (`index_colors.py`) has one document per descriptor; a descriptor written in two
rows gave two documents with different values, so which one a search found was chance.
"""

import csv
from pathlib import Path

from app.search_engine.index_colors import colour_documents

SHEET = Path(__file__).resolve().parents[4] / "data" / "tagsearch" / "datasets" / "colour_bundles.csv"
ROWS = list(csv.DictReader(SHEET.open(encoding="utf-8")))


def items(cell):
    return [x.strip().lower() for x in cell.split(",") if x.strip()]


def values_of(descriptor):
    return [doc["color_values"] for _, doc in colour_documents(ROWS) if doc["name"].lower() == descriptor]


def test_every_descriptor_is_in_one_row_only():
    seen = {}
    for row in ROWS:
        for d in items(row["Colour Descriptors"]):
            assert d not in seen, f"{d!r} in rows {seen[d]} and {row['Bundle ID']}"
            seen[d] = row["Bundle ID"]


def test_colours_people_name_that_had_no_row():
    # each was searched as written before, and no OSM colour value matched it
    for word, value in [("anthracite", "grey"), ("turquoise", "blue"), ("cyan", "blue"), ("graphite", "gray"),
                        ("terracotta", "orange"), ("bronze", "brown"), ("golden", "yellow")]:
        found = values_of(word)
        assert len(found) == 1 and value in found[0], (word, found)


def test_the_most_used_colour_values_are_in_a_row():
    # the most used values of colour, building:colour and roof:colour in the pinned extracts
    every = {v for row in ROWS for v in items(row["Colour Values"])}
    common = ["grey", "white", "brown", "black", "#333333", "red", "#ffffff", "beige", "green", "gray", "yellow",
              "#8b5a2b", "#666666", "silver", "orange", "blue", "#deb887", "#ffd39b", "darkgrey", "pink", "#8b7e66",
              "#708090", "#98f5ff", "#ffec8b", "#ffa07a", "#b0b0a9", "#b2b2b2", "#ff6347", "#eee8aa", "#fdfcf7"]
    assert [v for v in common if v not in every] == []
