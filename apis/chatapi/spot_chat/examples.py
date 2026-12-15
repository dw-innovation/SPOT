"""Worked examples retrieved for each user turn.

The system prompt ends with six fixed examples of new_query and six edits, the same for every message. With
SPOT_EXAMPLES=both (the default, also for an empty or unknown value) the note of each user turn adds the 3 to 5
examples of `example_bank.yaml` (invented turns with the tool calls that are right for them) whose message is most
like the user's, by plain word overlap (BM25 over words, a few marks for numbers, distances, quotes, scripts and the
language, and whether a query exists); fixed is the chat as before, byte for byte.

both is the default since the same-hour A/B: official dev 69.5 -> 71.6, rows right in all 3 runs
121 -> 130 of 198, cost per run +7 %, median seconds per sentence 4.6 -> 5.2; the conversation suite's gate held.
"""

from __future__ import annotations

import math
import os
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from .language import message_language
from .query import is_empty

BANK_FILE = Path(__file__).with_name("example_bank.yaml")
MODES = ("fixed", "both")
DEFAULT_MODE = "both"
MIN_SHOWN, MAX_SHOWN = 3, 5


def examples_mode() -> str:
    mode = os.getenv("SPOT_EXAMPLES", "").strip().lower()
    return mode if mode in MODES else DEFAULT_MODE


@dataclass(frozen=True)
class Example:
    id: str
    user: str
    calls: tuple            # ((tool name, arguments), ...)
    query: dict | None = None   # the query before the turn; None = empty
    reply: str = ""


@lru_cache(maxsize=1)
def load_bank() -> tuple[Example, ...]:
    entries = yaml.safe_load(BANK_FILE.read_text(encoding="utf-8")) or []
    bank = []
    for entry in entries:
        calls = tuple((name, args) for call in entry.get("calls") or [] for name, args in call.items())
        bank.append(Example(entry["id"], str(entry["user"]), calls, entry.get("query"), str(entry.get("reply") or "")))
    return tuple(bank)


def bank_texts() -> list[tuple[str, str]]:
    """The words of each example that reach the model (for the copy test)."""
    return [(ex.id, f"{ex.user}\n{ex.reply}") for ex in load_bank()]


# --------------------------------------------------------------------------- #
# Retrieval: BM25 over words and a few marks
# --------------------------------------------------------------------------- #

# Little words that say nothing about the kind of turn; "now", "instead", "only", "also", "and", "or" and the like do,
# and stay
_STOP = frozenset((
    "a an the of in on at to for with from by is are be it its this that these there here me my i im we you your "
    "our some please can could would want need find show look looking search get so which where who do does der "
    "die das ein eine im mit von zu le la les de des du un une à el los las en con del").split())
# With no word in common, the first examples of the right kind
DEFAULTS_EMPTY = ("new-two-objects", "new-distance-number", "new-spatial-next-to")
DEFAULTS_QUERY = ("edit-distance", "edit-add-related", "switch-new-search")
_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
_NUMBER_RE = re.compile(r"\d")
_DISTANCE_RE = re.compile(r"\d[\d.,]*\s*(?:m|km|mi|yd|ft|meters?|metres?|kilomet\w*|miles?|yards?|feet)\b", re.I)
_COORD_RE = re.compile(r"-?\d{1,3}\.\d+\s*[,;]\s*-?\d{1,3}\.\d+")
_QUOTE_RE = re.compile(r"[\"“”«»„]")


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def tokens(message: str) -> list[str]:
    text = message or ""
    found = [_stem(w) for w in (m.group(0).lower() for m in _WORD_RE.finditer(text)) if w not in _STOP]
    if _NUMBER_RE.search(text):
        found.append("#number")
    if _DISTANCE_RE.search(text):
        found.append("#distance")
    if _COORD_RE.search(text):
        found.append("#coordinates")
    if _QUOTE_RE.search(text):
        found.append("#quote")
    # Beyond U+024F (the end of the Latin letters): a message in another script.
    if any(c.isalpha() and ord(c) > 0x24F for c in text):
        found.append("#script")
    language = message_language(text)[0]
    if language and language != "en":
        found.append(f"#lang-{language}")
    return found


@lru_cache(maxsize=1)
def _index():
    bank = load_bank()
    docs = [Counter(tokens(ex.user)) for ex in bank]
    frequency = Counter(t for doc in docs for t in doc)
    count = len(docs)
    idf = {t: math.log(1 + (count - n + 0.5) / (n + 0.5)) for t, n in frequency.items()}
    average = sum(sum(doc.values()) for doc in docs) / max(count, 1)
    return bank, docs, idf, average


def _bm25(words: list[str], doc: Counter, idf: dict, average: float, k1: float = 1.2, b: float = 0.75) -> float:
    length = sum(doc.values())
    score = 0.0
    for word in set(words):
        tf = doc.get(word, 0)
        if tf:
            score += idf.get(word, 0.0) * tf * (k1 + 1) / (tf + k1 * (1 - b + b * length / average))
    return score


def retrieve(message: str, query: dict | None) -> list[Example]:
    """The 3 to 5 examples most like the message. With no query yet only examples that start from none; with a
    query, the examples that start from one come first at equal wording."""
    bank, docs, idf, average = _index()
    words = tokens(message)
    empty = query is None or is_empty(query)
    scored = []
    for position, (example, doc) in enumerate(zip(bank, docs)):
        starts_empty = example.query is None
        if empty and not starts_empty:
            continue
        score = _bm25(words, doc, idf, average) * (1.3 if not empty and not starts_empty else 1.0)
        if score > 0:
            scored.append((score, -position, example))
    scored.sort(key=lambda item: item[:2], reverse=True)
    # Only examples scoring at least half the best; weaker ones fill up to MIN_SHOWN below.
    shown = [example for score, _, example in scored[:MAX_SHOWN] if score >= 0.5 * scored[0][0]]
    shown += [example for _, _, example in scored if example not in shown][:max(0, MIN_SHOWN - len(shown))]
    by_id = {example.id: example for example in bank}
    for ident in DEFAULTS_EMPTY if empty else DEFAULTS_QUERY:
        if len(shown) >= MIN_SHOWN:
            break
        if by_id[ident] not in shown:
            shown.append(by_id[ident])
    return shown


# --------------------------------------------------------------------------- #
# The note of the user turn
# --------------------------------------------------------------------------- #

def _flow(value) -> str:
    return yaml.safe_dump(value, default_flow_style=True, allow_unicode=True, sort_keys=False, width=10 ** 6).strip()


def _call(name: str, args: dict) -> str:
    inner = _flow(args or {})
    return f"{name}({inner[1:-1] if inner.startswith('{') else inner})"


def render(example: Example) -> str:
    state = "(empty)" if example.query is None else _flow(example.query)
    calls = "; ".join(_call(name, args) for name, args in example.calls) or "none (answer in text)"
    lines = [f"- Query: {state}", f"  User: \"{example.user}\"", f"  Calls: {calls}"]
    if example.reply:
        lines.append(f"  Reply: \"{example.reply}\"")
    return "\n".join(lines)


def examples_hint(message: str, query: dict | None) -> str:
    """The retrieved examples, unless SPOT_EXAMPLES=fixed."""
    if examples_mode() == "fixed":
        return ""
    shown = retrieve(message, query)
    if not shown:
        return ""
    return ("\n\nWorked examples (invented messages like this one, with the tool calls that were right for them; follow "
            "the method, but take every place, object, name and number from the user message above, never from an "
            "example):\n" + "\n".join(render(example) for example in shown))
