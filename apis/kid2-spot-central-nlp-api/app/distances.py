"""Distances in the IMR in one clean form, "<number> <unit>".

The model writes distances as the user said them: "50 feet", "2 kilometres", "1,5 km", "1,100 m",
"25'". The query API reads them with one parser (`parse_length` in its `lib/utils.py`); this module
reads them by the same rules and writes them back in the form every version of the query API and
the benchmark read: the number with "." as the decimal point and no thousands separators, and the
unit's short symbol (m, km, cm, mm, ft, in, yd, mi, nmi). The user's unit is kept, so the editor
still shows "2 km", not "2000 m". A bare number is metres. What does not read as a distance (a
travel time such as "5 minutes", a negative distance, words around the number) is left as the
model wrote it: the query API's check refuses it with the reason.

The number is written with as few decimals as keep its length, read by the query API (in metres,
to the micrometre), what the value as written gives: "1,2345678 km" becomes "1.2345678 km"
(1234.5678 m), not "1.234568 km" (1234.568 m), and 6'5" becomes "6.416667 ft". The rules are
shared with the query API as test vectors (`tests/data/length_vectors.v1.json`, a copy of the
query API's `app/tests/data/length_vectors.v1.json`; a drift test compares the two).
"""

import re

# The unit's short symbol, by the unit as written (lower case); the same units as the query API.
UNIT_SYMBOLS = {
    "m": "m", "meter": "m", "meters": "m", "metre": "m", "metres": "m",
    "km": "km", "kilometer": "km", "kilometers": "km", "kilometre": "km", "kilometres": "km",
    "cm": "cm", "centimeter": "cm", "centimeters": "cm", "centimetre": "cm", "centimetres": "cm",
    "mm": "mm", "millimeter": "mm", "millimeters": "mm", "millimetre": "mm", "millimetres": "mm",
    "ft": "ft", "foot": "ft", "feet": "ft", "'": "ft", "′": "ft",
    "in": "in", "inch": "in", "inches": "in", '"': "in", "″": "in",
    "yd": "yd", "yard": "yd", "yards": "yd",
    "mi": "mi", "mile": "mi", "miles": "mi",
    "nmi": "nmi", "nautical mile": "nmi", "nautical miles": "nmi",
}

# Metres per unit symbol, the query API's LENGTH_UNITS.
METRES_PER_SYMBOL = {"m": 1, "km": 1000, "cm": 0.01, "mm": 0.001, "ft": 0.3048, "in": 0.0254, "yd": 0.9144,
                     "mi": 1609.344, "nmi": 1852}

# Sign (also the Unicode minus), number with . or , marks, then any unit text.
_QUANTITY = re.compile(r"\s*(?P<sign>[-+−]?)\s*(?P<number>\d+(?:[.,]\d+)*|[.,]\d+)\s*(?P<unit>\D.*?)?\s*")
_FEET_INCHES = re.compile(r"\s*(?P<feet>\d+)\s*['′]\s*(?P<inches>\d+(?:\.\d+)?)\s*[\"″]\s*")


def _thousands_groups(groups) -> bool:
    return 1 <= len(groups[0]) <= 3 and all(len(g) == 3 for g in groups[1:])


def read_number(text: str):
    """The number in "1,5", "1,100", "1.000,5", "12,345,678" or ".5", else None.

    A comma is a decimal comma unless every group after it has three digits and the first group
    is not "0" ("1,100" = 1100, "1,5" = 1.5, "0,500" = 0.5). With both marks, the last one is the
    decimal mark. A single "." is always a decimal point ("1.000" = 1); several are thousands
    separators ("1.000.000").
    """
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
    return float(text)


def _number_text(number: float, metres_per_unit: float = 1, metres: float | None = None) -> str:
    """The number as text, with no exponent and as few decimals as keep `metres` (default: the
    number in metres, rounded to the micrometre as the query API rounds) when read again:
    1100.0 -> "1100", 1.5 -> "1.5", 1.2345678 (km) -> "1.2345678"."""
    target = round(number * metres_per_unit, 6) if metres is None else metres
    for decimals in range(16):
        rounded = round(number, decimals)
        if round(rounded * metres_per_unit, 6) == target:
            break
    text = f"{rounded:.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _read(value):
    """(number, unit symbol, metres) of a distance as written, else None (see `clean_distance`)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if value != value or value in (float("inf"), float("-inf")) or value < 0:
            return None
        return float(value), "m", round(float(value), 6)
    if not isinstance(value, str):
        return None
    feet_inches = _FEET_INCHES.fullmatch(value)
    if feet_inches:
        feet, inches = float(feet_inches.group("feet")), float(feet_inches.group("inches"))
        return feet + inches / 12, "ft", round(feet * 0.3048 + inches * 0.0254, 6)
    match = _QUANTITY.fullmatch(value)
    if not match:
        return None
    number = read_number(match.group("number"))
    unit = " ".join((match.group("unit") or "").lower().split())
    unit = unit.rstrip(".") if unit not in ("'", '"') else unit
    if number is None or (unit and unit not in UNIT_SYMBOLS) or match.group("sign") in ("-", "−"):
        return None
    symbol = UNIT_SYMBOLS.get(unit, "m")
    return number, symbol, round(number * METRES_PER_SYMBOL[symbol], 6)


def length_in_metres(value):
    """The distance in metres as the query API reads it (`parse_length`), or None when it is no
    distance ("5 minutes", "-200 m", "about 200 m")."""
    found = _read(value)
    return found[2] if found else None


def clean_distance(value):
    """The distance as "<number> <unit>" ("1,5 km" -> "1.5 km", 50 -> "50 m", "50 feet" -> "50 ft").

    A value that does not read as a distance (and anything that is not text or a number) is
    returned unchanged.
    """
    found = _read(value)
    if found is None:
        return value
    number, symbol, metres = found
    return f"{_number_text(number, METRES_PER_SYMBOL[symbol], metres)} {symbol}"
