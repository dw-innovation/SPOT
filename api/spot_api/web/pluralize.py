"""`pluralize` 8.0.0 (the website's `pluralize` package) in Python: `plural`, `singular`, `is_plural`, `is_singular`.

The chat's query is turned into the website's search with these (the display name of an object: "cafe" is shown as
"cafes"), and the website's answers must stay the same, so this is the package's own algorithm on the package's own rule
lists (`pluralize_rules.py`), not another library's idea of a plural. The last rule that matches wins, the case of the
word is kept, as in the package.
"""

from __future__ import annotations

import re
from functools import lru_cache

from . import pluralize_rules as R


def _compile(rules):
    return [(re.compile(source, re.IGNORECASE), replacement) for source, _flags, replacement in rules]


_PLURAL = _compile(R.PLURAL)
_SINGULAR = _compile(R.SINGULAR)
_UNCOUNTABLE = frozenset(R.UNCOUNTABLES)


def _restore_case(word: str, token: str) -> str:
    if word == token:
        return token
    if word == word.lower():
        return token.lower()
    if word == word.upper():
        return token.upper()
    if word[0] == word[0].upper():
        return token[:1].upper() + token[1:].lower()
    return token.lower()


_REF = re.compile(r"\$(\d{1,2})")


def _replace(word: str, rule) -> str:
    pattern, replacement = rule
    match = pattern.search(word)
    if match is None:
        return word
    groups = (match.group(0),) + match.groups()

    def reference(m: re.Match) -> str:
        index = int(m.group(1))
        return (groups[index] if index < len(groups) else "") or ""

    result = _REF.sub(reference, replacement)
    out = _restore_case(word[match.start() - 1], result) if match.group(0) == "" else _restore_case(match.group(0), result)
    return word[:match.start()] + out + word[match.end():]


def _sanitize(token: str, word: str, rules) -> str:
    if not token or token in _UNCOUNTABLE:
        return word
    for rule in reversed(rules):  # the last rule added is tried first
        if rule[0].search(word):
            return _replace(word, rule)
    return word


@lru_cache(maxsize=4096)
def plural(word: str) -> str:
    token = word.lower()
    if token in R.IRREGULAR_PLURALS:
        return _restore_case(word, token)
    if token in R.IRREGULAR_SINGLES:
        return _restore_case(word, R.IRREGULAR_SINGLES[token])
    return _sanitize(token, word, _PLURAL)


@lru_cache(maxsize=4096)
def singular(word: str) -> str:
    token = word.lower()
    if token in R.IRREGULAR_SINGLES:
        return _restore_case(word, token)
    if token in R.IRREGULAR_PLURALS:
        return _restore_case(word, R.IRREGULAR_PLURALS[token])
    return _sanitize(token, word, _SINGULAR)


def is_plural(word: str) -> bool:
    token = word.lower()
    if token in R.IRREGULAR_PLURALS:
        return True
    if token in R.IRREGULAR_SINGLES:
        return False
    return _sanitize(token, token, _PLURAL) == token


def is_singular(word: str) -> bool:
    token = word.lower()
    if token in R.IRREGULAR_SINGLES:
        return True
    if token in R.IRREGULAR_PLURALS:
        return False
    return _sanitize(token, token, _SINGULAR) == token
