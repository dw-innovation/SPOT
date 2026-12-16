"""JSON and text as the website's TypeScript routes handled them, so the API answers and stores the same bytes.

The routes read bodies with `JSON.parse`, answered with `JSON.stringify` (through `NextResponse.json`) and stored with
the MongoDB Node driver. Python's `json` differs from those in ways a client or a stored record can see:

- **Numbers.** JavaScript has one number type, a double. `JSON.parse("1.0")` is `1`, written back as `1` and stored as
  a 32-bit integer; `3000000000` is stored as a double; `1e-7` is written `1e-7` (Python: `1e-07`), `1e16` as
  `10000000000000000` (Python: `1e+16`). `parse` gives every number the type the Node driver stores it as (an `int` for
  an integral value in the 32-bit range, else a `float`), and `stringify` writes numbers as JavaScript does.
- **Key order.** A JavaScript object lists keys that are array indexes ("0", "7") first, in numeric order, then the
  others in the order they came. Both `parse` and `stringify` keep that order, so a stored record and a hash of
  `JSON.stringify` (the outline's hash in an error record) are the same.
- **Words** `NaN`, `Infinity` and `-Infinity` are no JSON for `JSON.parse`: refused here too.
- **Lone surrogates.** `JSON.parse('"\\ud800"')` keeps a lone surrogate; `JSON.stringify` writes it as `\\ud800`, and
  the Node driver stores it as U+FFFD. `stringify` and `for_bson` do the same.
- **Strings** are measured and cut in UTF-16 code units (`length`, `slice`), trimmed with JavaScript's white space,
  and turned into text with JavaScript's `String()`.
"""

from __future__ import annotations

import datetime as _dt
import json
import math
import re
from decimal import Decimal
from typing import Any

INT32_MIN, INT32_MAX = -(2 ** 31), 2 ** 31 - 1


class Undefined:
    """JavaScript's `undefined` in a value that is written out: `stringify` leaves the key out (an array writes
    `null`); `for_bson` stores `null`, as the Node driver does (its `ignoreUndefined` is off)."""

    _one = None

    def __new__(cls):
        if cls._one is None:
            cls._one = super().__new__(cls)
        return cls._one

    def __repr__(self) -> str:
        return "undefined"

    def __bool__(self) -> bool:
        return False


UNDEFINED = Undefined()


# --- reading ----------------------------------------------------------------------------------------------------

def js_number(value: float | int) -> int | float:
    """A number as a JavaScript number is stored by the Node driver: an integral value in the 32-bit range as an int
    (BSON int32), any other as a float (a double)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        if INT32_MIN <= value <= INT32_MAX:
            return value
        value = float(value)
    if value == 0 and math.copysign(1.0, value) < 0:
        return value  # -0: the driver stores a double (the sign is kept), an answer writes it as 0
    if math.isfinite(value) and value.is_integer() and INT32_MIN <= value <= INT32_MAX:
        return int(value)
    return value


def _number(text: str) -> int | float:
    # float() rounds a long literal to the nearest double, as JavaScript's parser does; 1e400 is infinity in both
    return js_number(float(text))


def _refuse(word: str):
    raise ValueError("%s is not JSON" % word)


def is_index(key: str) -> bool:
    """An array index as a property name: JavaScript lists these first, in numeric order."""
    return key.isdigit() and key.isascii() and (key == "0" or key[0] != "0") and int(key) < 2 ** 32 - 1


def js_ordered(pairs) -> dict:
    """A dict with the keys in the order a JavaScript object has them (a repeated key keeps its first place and its
    last value, as `JSON.parse` does)."""
    out: dict = {}
    for key, value in pairs:
        out[key] = value
    if any(is_index(k) for k in out):
        indexes = sorted((k for k in out if is_index(k)), key=int)
        out = {**{k: out[k] for k in indexes}, **{k: v for k, v in out.items() if not is_index(k)}}
    return out


def parse(text: str) -> Any:
    """`JSON.parse`. Raises ValueError for text that is not JSON (RecursionError, for a nesting too deep for Python,
    is turned into a ValueError too)."""
    try:
        return json.loads(text, parse_int=_number, parse_float=_number, parse_constant=_refuse,
                          object_pairs_hook=js_ordered)
    except RecursionError as exc:  # pragma: no cover - depends on the interpreter's limit
        raise ValueError("nested too deep") from exc


def decode_body(raw: bytes) -> str:
    """`await request.text()`: UTF-8 with a leading byte order mark dropped and bad bytes replaced."""
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    return raw.decode("utf-8", errors="replace")


# --- writing ----------------------------------------------------------------------------------------------------

def number_text(value: float | int) -> str:
    """JavaScript's Number::toString for a finite number (the shortest digits that read back, as `repr`)."""
    if isinstance(value, int) and abs(value) < 2 ** 53:
        return str(value)
    value = float(value)
    if value == 0:
        return "0"
    sign = "-" if value < 0 else ""
    digits_tuple = Decimal(repr(abs(value))).as_tuple()
    digits = "".join(map(str, digits_tuple.digits)).rstrip("0") or "0"
    # value = 0.<digits> x 10^n
    n = digits_tuple.exponent + len("".join(map(str, digits_tuple.digits)))
    k = len(digits)
    if k <= n <= 21:
        return sign + digits + "0" * (n - k)
    if 0 < n <= 21:
        return sign + digits[:n] + "." + digits[n:]
    if -6 < n <= 0:
        return sign + "0." + "0" * (-n) + digits
    e = n - 1
    mantissa = digits if k == 1 else digits[0] + "." + digits[1:]
    return "%s%se%s%d" % (sign, mantissa, "+" if e >= 0 else "-", abs(e))


_ESCAPE = re.compile(r'["\\\x00-\x1f\ud800-\udfff]')
_SHORT = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}


def _quote(text: str) -> str:
    return '"' + _ESCAPE.sub(lambda m: _SHORT.get(m.group(0)) or "\\u%04x" % ord(m.group(0)), text) + '"'


def iso(value: _dt.datetime) -> str:
    """`Date.prototype.toISOString`: UTC, milliseconds, `Z` (a naive datetime is UTC, as pymongo returns it)."""
    if value.tzinfo is not None:
        value = value.astimezone(_dt.timezone.utc).replace(tzinfo=None)
    return value.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (value.microsecond // 1000)


def _write(value: Any, out: list) -> bool:
    """Appends the JSON of `value`; False for a value JSON.stringify leaves out (undefined)."""
    if value is None:
        out.append("null")
    elif value is True:
        out.append("true")
    elif value is False:
        out.append("false")
    elif isinstance(value, str):
        out.append(_quote(value))
    elif isinstance(value, (int, float)):
        out.append(number_text(value) if math.isfinite(value) else "null")
    elif isinstance(value, dict):
        out.append("{")
        first = True
        for key in _js_keys(value):
            mark = len(out)
            if not first:
                out.append(",")
            out.append(_quote(str(key)) + ":")
            if _write(value[key], out):
                first = False
            else:
                del out[mark:]
        out.append("}")
    elif isinstance(value, (list, tuple)):
        out.append("[")
        for i, item in enumerate(value):
            if i:
                out.append(",")
            if not _write(item, out):
                out.append("null")
        out.append("]")
    elif isinstance(value, Undefined):
        return False
    elif isinstance(value, _dt.datetime):
        out.append(_quote(iso(value)))
    else:  # an ObjectId and the like: their JSON is their text
        out.append(_quote(str(value)))
    return True


def _js_keys(value: dict) -> list:
    keys = list(value)
    if any(isinstance(k, str) and is_index(k) for k in keys):
        indexes = sorted((k for k in keys if isinstance(k, str) and is_index(k)), key=int)
        keys = indexes + [k for k in keys if not (isinstance(k, str) and is_index(k))]
    return keys


def stringify(value: Any) -> str | None:
    """`JSON.stringify(value)`; None where JavaScript gives undefined."""
    out: list = []
    if not _write(value, out):
        return None
    return "".join(out)


# --- what the Node driver stores ----------------------------------------------------------------------------------

_SURROGATE = re.compile(r"[\ud800-\udfff]")


def _clean_text(text: str) -> str:
    return _SURROGATE.sub("�", text)


def for_bson(value: Any) -> Any:
    """A value as the Node driver writes it: undefined as null, a lone surrogate as U+FFFD, keys in JavaScript's
    order."""
    if isinstance(value, Undefined):
        return None
    if isinstance(value, str):
        return _clean_text(value)
    if isinstance(value, dict):
        return {_clean_text(str(k)): for_bson(value[k]) for k in _js_keys(value)}
    if isinstance(value, (list, tuple)):
        return [for_bson(v) for v in value]
    return value


# --- strings -----------------------------------------------------------------------------------------------------

def utf16_length(text: str) -> int:
    """`text.length`."""
    return len(text) + sum(1 for ch in text if ord(ch) > 0xFFFF)


def utf16_slice(text: str, end: int) -> str:
    """`text.slice(0, end)`: cut in UTF-16 code units (a cut inside a pair leaves its first half, a lone surrogate)."""
    if end <= 0:
        return ""
    if len(text) * 2 <= end or all(ord(ch) <= 0xFFFF for ch in text):
        return text[:end]
    units = 0
    for i, ch in enumerate(text):
        width = 2 if ord(ch) > 0xFFFF else 1
        if units + width > end:
            if width == 2 and units + 1 == end:
                return text[:i] + chr(0xD800 + ((ord(ch) - 0x10000) >> 10))
            return text[:i]
        units += width
    return text


def utf8_length(text: str) -> int:
    """`Buffer.byteLength(text, "utf8")` (a lone surrogate counts as the 3 bytes of U+FFFD)."""
    return len(_clean_text(text).encode("utf-8"))


_JS_SPACE = "\t\n\x0b\x0c\r                  　﻿"


def trim(text: str) -> str:
    """`text.trim()`: JavaScript's white space and line terminators, not Python's."""
    return text.strip(_JS_SPACE)


def to_string(value: Any) -> str:
    """`String(value)` for a value that came from JSON."""
    if value is None:
        return "null"
    if isinstance(value, Undefined):
        return "undefined"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        if isinstance(value, float) and math.isnan(value):
            return "NaN"
        if isinstance(value, float) and math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        return number_text(value)
    if isinstance(value, (list, tuple)):
        return ",".join("" if v is None or isinstance(v, Undefined) else to_string(v) for v in value)
    if isinstance(value, dict):
        return "[object Object]"
    return str(value)


def truthy(value: Any) -> bool:
    """JavaScript's truthiness of a JSON value (every object and array is true)."""
    if isinstance(value, (dict, list, tuple)):
        return True
    if isinstance(value, float) and math.isnan(value):
        return False
    return bool(value)


def is_plain_object(value: Any) -> bool:
    """`value && typeof value === "object" && !Array.isArray(value)` for a value from JSON."""
    return isinstance(value, dict)
