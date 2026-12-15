"""The language of a user message, named in a note of the user turn.

The system prompt asks for the reply "in the user's language", and the model still answered German, French, Russian
and Ukrainian messages in English in most runs (the largest kind of failure in the suite, the real input and the
personas alike). A note that names the language ("the message is in German") is followed far more often. The guess
is rough and needs no library: the script, then the little words each language uses; a short message without any
("Hausärzte in Bonn") gets a softer note that names the words that look German. English needs no note, except after
earlier messages in another language.
"""

from __future__ import annotations

import re

NAMES = {"de": "German", "fr": "French", "es": "Spanish", "it": "Italian", "pt": "Portuguese", "nl": "Dutch",
         "ru": "Russian", "uk": "Ukrainian", "el": "Greek", "ar": "Arabic", "he": "Hebrew", "zh": "Chinese",
         "ja": "Japanese", "ko": "Korean", "hi": "Hindi", "en": "English"}

# Little words of each language. A word that two languages share counts for both; "in", "a" and "an" count for none.
_WORDS = {
    "en": "the and with near of for to are is me my where what show find only ones that those within around close "
          "next any some please can you there them it at on by from all just also keep have has which how i want "
          "looking need these am no yes".split(),
    "de": "der die das den dem des und ist sind nicht ich mir mich für mit ein eine einen einem einer auf wo wie gibt "
          "es vom von zum zur im am bei nur nach nähe suche zeig zeige bitte welche alle oder auch entfernt höchstens "
          "mindestens umkreis liegt vergiss neben hinter über ohne statt lieber kein keine gern möchte will brauche "
          "dort hier noch nicht".split(),
    "fr": "le la les et est je ne pas pour avec une un des que qui dans sur près à au aux du moins seulement cherche "
          "montre moi il où quels quelles ces ceux celles autour proche carte merci y d'une d'un l'".split(),
    "es": "el los las y es no yo para con una un que en por mi me hay dónde donde cerca del al muéstrame busco solo "
          "sólo también".split(),
    "it": "il lo gli le e è non io per con una un che di mi ci sono vicino dove del della al alla cerco mostrami "
          "solo anche".split(),
    "pt": "o os as e é não eu para com uma um que de em por meu me onde perto há do da no na".split(),
    "nl": "de het een en is niet ik voor met dat van op mijn waar bij buurt zijn".split(),
}
_SETS = {code: frozenset(words) for code, words in _WORDS.items()}
_SCRIPTS = (("el", "Ͱ", "Ͽ"), ("ar", "؀", "ۿ"), ("he", "֐", "׿"),
            ("zh", "一", "鿿"), ("ja", "぀", "ヿ"), ("ko", "가", "힯"),
            ("hi", "ऀ", "ॿ"), ("ru", "Ѐ", "ӿ"))
_WORD_RE = re.compile(r"¿?[^\W\d_]+(?:'[^\W\d_]+)?")
# German nouns that look like no English word: an umlaut or ß, or a capitalised word with a German plural ending
# ("Hausärzte", "Eisdielen"); English words with such an ending are left out, and so is SPOT's own vocabulary.
_UMLAUT_RE = re.compile(r"[äöüß]")
_GERMAN_END_RE = re.compile(r"(?:en|ien|eien|ungen|chen)$")
_ENGLISH_EN = frozenset("open even seven eleven often between golden wooden garden gardens kitchen chicken oven women "
                        "children linen heaven green screen queen ramen listen hidden taken given broken frozen citizen "
                        "dozen token sudden oxen aspen sweden dresden bremen essen".split())
# The words in front of a place ("in Köln", "near Düren"): a place name with an umlaut is no German cue.
_PLACE_SLOT = frozenset("in near around at to from of nach bei von aus um".split())


# Ukrainian words written without і, ї, є or ґ ("Де знаходяться аптеки"), and their Russian counterparts.
_UK_WORDS = frozenset("де знаходяться знаходиться тільки поруч біля мені покажи шукаю які яка де".split())
_RU_WORDS = frozenset("где находятся находится только рядом около мне покажи ищу какие какая".split())


def _cyrillic(text: str) -> str:
    """Ukrainian has і, ї, є, ґ and never ы, э, ъ, ё, and some words of its own; without either, Russian."""
    lower = text.lower()
    words = re.findall(r"[^\W\d_]+", lower)
    uk = sum(c in "іїєґ" for c in lower) + 2 * sum(w in _UK_WORDS for w in words)
    ru = sum(c in "ыэъё" for c in lower) + 2 * sum(w in _RU_WORDS for w in words)
    return "uk" if uk > ru else "ru"


def _script(text: str) -> str | None:
    """The language of a script other than Latin that has more letters in the message than the Latin script."""
    letters = [c for c in text if c.isalpha()]
    # ASCII and the accented Latin letters (up to U+024F) count as Latin.
    latin = sum(c.isascii() or "À" <= c <= "ɏ" for c in letters)
    for code, low, high in _SCRIPTS:
        count = sum(low <= c <= high for c in letters)
        if count > latin:
            return _cyrillic(text) if code == "ru" else code
    return None


def _scores(words: list[str]) -> dict[str, int]:
    return {code: sum(w in vocabulary for w in words) for code, vocabulary in _SETS.items()}


def message_language(message: str) -> tuple[str | None, bool]:
    """(language code, sure) of a message, or (None, False) when the code cannot tell. English is "en"."""
    text = re.sub(r"\"[^\"]*\"|“[^”]*”|«[^»]*»", " ", message or "")       # quoted names say nothing
    script = _script(text)
    if script:
        return script, True
    # One-letter words are dropped, except à, é, è (words in French, Italian, Portuguese).
    words = [w for w in (w.lower().lstrip("¿") for w in _WORD_RE.findall(text)) if len(w) > 1 or w in "àéè"]
    scores = _scores(words)
    best = max(scores.values())
    # one little word in a longer message may belong to a place ("in Estado de México"): not enough
    if best >= 2 or (best == 1 and (len(words) <= 4 or scores["en"] == 1)):
        top = [code for code, score in scores.items() if score == best]
        if len(top) > 1:
            if "en" in top:
                return "en", False
            if best == 1:
                # One little word that several languages share ("de" in "Farmacias de guardia") does not
                # tell which: no note rather than a reply in Portuguese
                return None, False
            # Several languages tie: the first little word that belongs to one of them decides.
            first = next((w for w in words if any(w in _SETS[code] for code in top)), None)
            top = [code for code in top if first in _SETS[code]][:1] or top[:1]
        return top[0], True
    return ("de", False) if german_looking(message) else (None, False)


def _spot_word(word: str) -> bool:
    from .descriptors import get_descriptors
    descriptors = get_descriptors()
    return bool(descriptors) and word in descriptors._vocab_set


def german_looking(message: str) -> list[str]:
    """Words of a message that look German and like no English word, outside a place slot ("in Köln")."""
    words = (message or "").split()
    found = []
    for i, raw in enumerate(words):
        word = raw.strip(".,;:!?\"'()")
        lower = word.lower()
        if len(word) < 4 or not word.isalpha() or (i and words[i - 1].lower() in _PLACE_SLOT):
            continue
        if lower in _ENGLISH_EN or _spot_word(lower):
            continue
        if _UMLAUT_RE.search(lower) or (word[0].isupper() and _GERMAN_END_RE.search(lower)):
            found.append(word)
    return found


# Spatial words of other languages and the term of SPOT's table they mean: "in der Nähe" and "рядом" were read as 50
# or 100 m instead of "near" (250 m), because the vocabulary note finds English terms only.
_SPATIAL_WORDS = (
    (r"in der n[äa]he|nahe (?:bei|an|dem|der)|unweit", "near"), (r"neben|direkt an", "next to"),
    (r"gegen[üu]ber", "opposite"), (r"près d[eu'’]|à proximité d[eu'’]|pas loin d[eu'’]", "near"),
    (r"à côté d[eu'’]", "next to"), (r"en face d[eu'’]", "across from"), (r"cerca de|próxim[oa]s? a", "near"),
    (r"al lado de|junto a", "next to"), (r"vicino a|nei pressi di", "near"), (r"accanto a", "next to"),
    (r"рядом с|возле|около|недалеко от|поблизости|поруч з|біля|неподалік від", "near"),
    (r"напротив|навпроти", "opposite"),
)


def spatial_words(message: str) -> list[tuple[str, str]]:
    """(the words as written, SPOT's term) for the spatial words of other languages in a message."""
    found = []
    for pattern, term in _SPATIAL_WORDS:
        # Patterns ending in d' may run into a letter ("près d'Aix"); others need a word end.
        match = re.search(rf"(?<!\w)(?:{pattern})(?:(?<=['’])|(?!\w))", message or "", re.IGNORECASE)
        if match:
            found.append((match.group(0), term))
    return found


def _spatial_note(message: str) -> str:
    from .schema import SPATIAL_TERMS, SPATIAL_TERM_ALIASES
    items = []
    for wrote, term in spatial_words(message):
        distance = SPATIAL_TERMS.get(SPATIAL_TERM_ALIASES.get(term, term))
        if distance:
            items.append(f"'{wrote}' is '{term}' ({distance})")
    return (" In SPOT's table of spatial terms, " + ", ".join(items) + ": use that term and distance, unless the "
            "user gives a number.") if items else ""


def language_hint(message: str, earlier: list[str] = ()) -> str:
    """The note of the user turn that names the reply's language, or "" when none is needed."""
    code, sure = message_language(message)
    if code is None:
        return ""
    if code == "en":
        before = [message_language(m)[0] for m in earlier[-3:]]
        if not sure or not any(c not in (None, "en") for c in before):
            return ""
        return "\n\nReply language: this message is in English, so write your reply in English."
    name = NAMES.get(code, code)
    rest = " (the query itself keeps SPOT's English words for objects, and names and places as written)."
    if sure:
        return (f"\n\nReply language: this message is in {name}, so write your reply to the user in {name}{rest}"
                + _spatial_note(message))
    words = ", ".join(f"'{w}'" for w in german_looking(message)[:3])
    return (f"\n\nReply language: the words {words} look {name}. If the message is {name}, write your reply to the "
            f"user in {name}{rest}")


def reply_reminder(message: str) -> str:
    """One line after the tools' results: the reply is written after them, in English unless told otherwise."""
    code, sure = message_language(message)
    if code in (None, "en"):
        return ""
    name = NAMES.get(code, code)
    if not sure:
        return f"\n\n(Once the query has everything the message asks for: if the message is {name}, reply in {name}.)"
    return f"\n\n(Once the query has everything the message asks for, reply to the user in {name}.)"
