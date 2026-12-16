"""Reading the model's answer.

The model answers with the YAML the prompt shows (`data/prompt.txt`); a JSON object is read as
well. The answer is read once, with one repair, and never guessed at:

- Code fences, a leading ``yaml``/``json`` word, ``</s>``, control characters and text before the first
  key are removed.
- Every YAML scalar is read as text: the YAML 1.1 type guessing of `yaml.safe_load` turned
  ``on`` into True, ``NO`` into False, ``010`` into 8 and ``24:7`` into 1447. Only the fields
  that are numbers in the IMR become numbers: ``id``, ``source``, ``target`` and ``minPoints``
  when they are whole numbers. ``null`` and an empty value are None. Quoted values stay as
  written. An unquoted ``~`` is the operator "~" (it used to become None) and, anywhere else
  (a value, a count), None, YAML's null (it stayed the text "~").
- Values of ``name``, ``value``, ``spatial_term``, ``operator`` and ``type`` that hold ``: `` or
  `` #``, or start with a YAML sign (``&``, ``*``, ``@``, ``%``, ``!``, ``|``, ``>``, a
  backtick or a lone quote), are quoted before reading: plain, "Bar # 1" was read as "Bar",
  "&Co" as nothing, "Café: Bar" not at all, and ``operator: >`` as a folded text block. When
  the quoted text does not read, the text as written is tried. The old repair called itself
  about 970 times on a check that was always true and could cut values at ``:`` or ``#``.
- On those lines a YAML comment after the value is left out when it is clearly one: ``#`` after
  two spaces or a tab (``5  # metres``), after a quoted value (``'Bar'  # x``), or after one
  space where the value before it is a number with its unit (``5 m # about``) or the field is
  ``operator``, ``type`` or ``spatial_term``. A name such as "Bar # 1" stays whole.
- A value in single quotes that holds an apostrophe (``'Ben & Jerry's'``), or in double quotes
  that holds a double quote, is quoted again, the outer quotes taken off; it did not read.

A text that still does not read raises ModelOutputError (a ValueError) with the reason.
"""

import json
import re

import yaml

INT_FIELDS = {"id", "source", "target", "minPoints", "minpoints"}
QUOTED_FIELDS = ("name", "value", "spatial_term", "operator", "type")
NULL_WORDS = {"", "null", "Null", "NULL"}
_INT = re.compile(r"^[+-]?\d+$")
_FENCE = re.compile(r"^\s*```[a-zA-Z]*\s*$")
# Groups: indent (with an optional list dash), key, colon, and the value.
_FIELD_LINE = re.compile(r"^(\s*(?:-\s+)?)(" + "|".join(QUOTED_FIELDS) + r")(\s*:\s+)(.+?)\s*$")
_FIRST_KEY = re.compile(r"^\s*(area|entities|relations|filter)\s*:", re.MULTILINE)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")  # YAML refuses them; seen: a trailing NUL
_YAML_SIGNS = ("&", "*", "@", "%", "!", "|", ">", "`", "'", '"', "{", "[")


class ModelOutputError(ValueError):
    """The model's answer could not be read as YAML or JSON."""


def strip_wrapping(text: str) -> str:
    """The answer without code fences, end tokens and text before the YAML or JSON."""
    text = _CONTROL.sub("", text.replace("</s>", ""))
    lines = [line for line in text.splitlines() if not _FENCE.match(line)]
    text = "\n".join(lines).strip()
    if text.lower().startswith(("yaml\n", "json\n")):
        # 5 is the length of "yaml\n" and of "json\n".
        text = text[5:]
    if text.lstrip().startswith("{"):
        return text.strip()
    match = _FIRST_KEY.search(text)
    if match and match.start() > 0:
        text = text[match.start():]
    return text.strip("\n")


def _typed(value, key=None):
    """YAML read as text, with the IMR's whole numbers and nulls restored."""
    if isinstance(value, dict):
        return {k: _typed(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_typed(v) for v in value]
    if value is TILDE:
        return "~" if key == "operator" else None
    if isinstance(value, str):
        if value in NULL_WORDS:
            return None
        if key in INT_FIELDS and _INT.match(value.strip()):
            return int(value)
    return value


class _TextLoader(yaml.SafeLoader):
    """A safe loader that reads every plain scalar as text (no YAML 1.1 type guessing), except
    an unquoted ``~``, which `_typed` makes the operator "~" or None."""


class _Tilde:
    """An unquoted ``~`` as read, before `_typed` knows its field."""


TILDE = _Tilde()
_TILDE_TAG = "tag:spot,2026:tilde"
# No implicit resolvers (bool, int, float, null, timestamp): plain scalars stay text. Only the
# tilde is added back on the next line.
_TextLoader.yaml_implicit_resolvers = {}
_TextLoader.add_implicit_resolver(_TILDE_TAG, re.compile(r"^~$"), ["~"])
_TextLoader.add_constructor(_TILDE_TAG, lambda loader, node: TILDE)


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


_COMMENT = re.compile(r"(?:[ ]{2,}|\t)#")
_AFTER_QUOTE = re.compile(r"^\s+#")
# a number with its unit or sign: 5, 5 m, 1,5 km, >= 3, 100 metres.
_NUMBER_VALUE = re.compile(r"^[<>=~]*\s*[+-]?\d[\d.,]*\s*[^\W\d_]*\.?$")
_WORD_FIELDS = ("operator", "type", "spatial_term")  # never hold a "#"


def _closing_quote(value: str):
    """The index of the quote that closes the quoted text `value` starts with, else None."""
    quote = value[0]
    index = 1
    while index < len(value):
        char = value[index]
        if quote == '"' and char == "\\":
            index += 2
            continue
        if char == quote:
            if quote == "'" and value[index + 1:index + 2] == "'":
                index += 2  # '' is an apostrophe inside single quotes
                continue
            return index
        index += 1
    return None


def without_comment(key: str, value: str) -> str:
    """The value without a YAML comment after it, when it is clearly a comment."""
    if value[:1] in ("'", '"'):
        end = _closing_quote(value)
        if end is not None and _AFTER_QUOTE.match(value[end + 1:]):
            return value[:end + 1]
        return value
    match = _COMMENT.search(value)
    if match:
        return value[:match.start()].rstrip()
    if " #" in value:
        before = value[:value.index(" #")].rstrip()
        if before and (key in _WORD_FIELDS or _NUMBER_VALUE.match(before)):
            return before
    return value


def _inner_quote_problem(value: str) -> bool:
    """A value in quotes that holds its own kind of quote unescaped ('Ben & Jerry's')."""
    if len(value) < 2 or value[0] != value[-1] or value[0] not in "'\"":
        return False
    inner = value[1:-1]
    if value[0] == "'":
        return "'" in inner.replace("''", "")
    return re.search(r'(?<!\\)"', inner) is not None


def quote_risky_values(text: str) -> str:
    """Quote the values of name/value/spatial_term/operator/type lines YAML cannot read plain."""
    fixed = []
    for line in text.splitlines():
        match = _FIELD_LINE.match(line)
        if match:
            head, key, colon, value = match.groups()
            value = without_comment(key, value)
            already = len(value) >= 2 and value[0] == value[-1] and value[0] in "'\""
            if _inner_quote_problem(value):
                value = _quote(value[1:-1])
            elif not already and (": " in value or " #" in value or value.startswith(_YAML_SIGNS)
                                  or value.endswith(":")):
                value = _quote(value)
            line = f"{head}{key}{colon}{value}"
        fixed.append(line)
    return "\n".join(fixed)


def _load_yaml(text: str):
    return _typed(yaml.load(text, Loader=_TextLoader))


def parse_model_output(text):
    """The model's answer as a dict (YAML or a JSON object); ModelOutputError when it does not read."""
    if text is None or not str(text).strip():
        raise ModelOutputError("the model gave an empty answer")
    text = strip_wrapping(str(text))
    if text.startswith("{"):
        try:
            result = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ModelOutputError(f"the model's JSON does not read: {exc}") from exc
    else:
        try:
            result = _load_yaml(quote_risky_values(text))
        except yaml.YAMLError as first:
            try:
                result = _load_yaml(text)
            except yaml.YAMLError:
                raise ModelOutputError(f"the model's YAML does not read: {first}") from first
    if not isinstance(result, dict):
        raise ModelOutputError(f"the model's answer is not a mapping but {type(result).__name__}")
    return result


def validate_and_fix_yaml(yaml_text):
    """The name the inference modules use; see parse_model_output."""
    return parse_model_output(yaml_text)
