"""Numbers and lengths, read by the query API's rules (`parse_length`, `parse_number` in its
`app/lib/utils.py`), for the scorer and the gold.

The rules are shared as test vectors: `e2e/tests/data/length_vectors.v1.json` is a byte-identical
copy of the query API's `app/tests/data/length_vectors.v1.json` (`python -m e2e schema` compares
the copies; e2e/tests/test_lengths.py runs every vector against this module). In short: a comma is
a decimal comma unless every group after it has three digits and the first group is not "0"
("1,100" = 1100, "1,5" = 1.5, "0,500" = 0.5); with both marks the last one is the decimal mark;
a single "." is always a decimal point ("1.000" = 1), several are thousands separators; no unit
is metres; a length is rounded to the micrometre. Unlike the query API, nothing raises: what
does not read is None.
"""

from __future__ import annotations

import re

# Metres per unit, by the unit as written (lower case): the query API's LENGTH_UNITS.
LENGTH_UNITS = {
    "m": 1, "meter": 1, "meters": 1, "metre": 1, "metres": 1,
    "km": 1000, "kilometer": 1000, "kilometers": 1000, "kilometre": 1000, "kilometres": 1000,
    "cm": 0.01, "centimeter": 0.01, "centimeters": 0.01, "centimetre": 0.01, "centimetres": 0.01,
    "mm": 0.001, "millimeter": 0.001, "millimeters": 0.001, "millimetre": 0.001, "millimetres": 0.001,
    "ft": 0.3048, "foot": 0.3048, "feet": 0.3048, "'": 0.3048, "′": 0.3048,
    "in": 0.0254, "inch": 0.0254, "inches": 0.0254, '"': 0.0254, "″": 0.0254,
    "yd": 0.9144, "yard": 0.9144, "yards": 0.9144,
    "mi": 1609.344, "mile": 1609.344, "miles": 1609.344,
    "nmi": 1852, "nautical mile": 1852, "nautical miles": 1852,
}

QUANTITY = re.compile(r"\s*(?P<sign>[-+−]?)\s*(?P<number>\d+(?:[.,]\d+)*|[.,]\d+)\s*(?P<unit>\D.*?)?\s*")
FEET_INCHES = re.compile(r"\s*(?P<feet>\d+)\s*['′]\s*(?P<inches>\d+(?:\.\d+)?)\s*[\"″]\s*")


def _thousands_groups(groups: list[str]) -> bool:
    return 1 <= len(groups[0]) <= 3 and all(len(g) == 3 for g in groups[1:])


def read_number(text: str) -> float | None:
    """The number in "1,5", "1,100", "1.000,5", "12,345,678" or ".5" (no sign), else None."""
    if "," in text and "." in text:
        decimal = "," if text.rfind(",") > text.rfind(".") else "."
        thousands = "." if decimal == "," else ","
        whole, _, fraction = text.rpartition(decimal)
        groups = whole.split(thousands)
        if decimal in whole or not _thousands_groups(groups):
            return None
        return float("".join(groups) + "." + fraction)
    for mark in (",", "."):
        if mark in text:
            groups = text.split(mark)
            if len(groups) == 2 and not (mark == "," and _thousands_groups(groups) and groups[0] != "0"):
                return float(groups[0] + "." + groups[1])
            if _thousands_groups(groups) and groups[0] != "0":
                return float("".join(groups))
            return None
    try:
        return float(text)
    except ValueError:
        return None


def _quantity(value) -> tuple[float, str] | None:
    """(signed number, unit in lower case) of "1,5 km", "-3", 50 or "25'", else None."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    if isinstance(value, (int, float)):
        return (float(value), "") if value == value and abs(value) != float("inf") else None
    match = QUANTITY.fullmatch(value)
    if not match:
        return None
    number = read_number(match.group("number"))
    if number is None:
        return None
    if match.group("sign") in ("-", "−"):
        number = -number
    return number, " ".join((match.group("unit") or "").lower().split())


def parse_length(value, allow_negative: bool = False) -> float | None:
    """A length in metres from "1,5 km", "2 kilometres", "50 feet", "6'5\"" or 100, else None."""
    feet_inches = FEET_INCHES.fullmatch(value) if isinstance(value, str) else None
    if feet_inches:
        return round(float(feet_inches.group("feet")) * 0.3048 + float(feet_inches.group("inches")) * 0.0254, 6)
    quantity = _quantity(value)
    if quantity is None:
        return None
    number, unit = quantity
    unit = unit.rstrip(".") if unit not in ("'", '"') else unit
    if unit and unit not in LENGTH_UNITS:
        return None
    if number < 0 and not allow_negative:
        return None
    return round(number * LENGTH_UNITS.get(unit, 1), 6)


def parse_number(value) -> float | None:
    """A plain number from "10", "-1", "2,5" or "1,000,000"; None for anything with a unit."""
    quantity = _quantity(value)
    if quantity is None or quantity[1]:
        return None
    return quantity[0]
