"""The value of an opening-hours test, checked before the search (the query API reads the same forms).

"open now", "open 14:30", "open sunday", "open sunday 14:30", "open at 10 pm" (written "open 22:00") are needs the
query API evaluates; "open 24/7" and "24 hours" are the tag's own `24/7`. Anything else ("open late", "open until
midnight", a date) cannot be searched: the property is left out and the user is told, not sent to the API to be
refused.
"""

import re

DAYS = {"monday": 0, "mon": 0, "mo": 0, "tuesday": 1, "tues": 1, "tue": 1, "tu": 1, "wednesday": 2, "wed": 2, "we": 2,
        "thursday": 3, "thurs": 3, "thur": 3, "thu": 3, "th": 3, "friday": 4, "fri": 4, "fr": 4,
        "saturday": 5, "sat": 5, "sa": 5, "sunday": 6, "sun": 6, "su": 6}
NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
ALWAYS = re.compile(r"^(open\s+)?(24\s*/\s*7|24\s*hours|around the clock|always)$")
# Hour, optional :minutes, optional am/pm; a bare number is refused below.
CLOCK = re.compile(r"^(\d{1,2})(?::(\d{2}))?(am|pm)?$")


def opening_value(value):
    """The value as the query API reads it ("open now", "open sunday 22:00", "24/7"), or None when it cannot be
    searched."""
    text = " ".join(str(value).lower().replace(",", " ").split())
    if ALWAYS.match(text):
        return "24/7"
    if text != "now" and not text.startswith("open "):
        return None
    words = [w for w in text.split() if w not in ("open", "on", "at", "is", "from")]
    tokens, index = [], 0
    while index < len(words):
        # Join "10 pm" into "10pm", so the clock pattern sees one token.
        if index + 1 < len(words) and words[index + 1] in ("am", "pm") and words[index].isdigit():
            tokens.append(words[index] + words[index + 1])
            index += 2
        else:
            tokens.append(words[index])
            index += 1
    day = clock = None
    is_now = False
    for token in tokens:
        match = CLOCK.match(token)
        if token == "now":
            is_now = True
        elif token in DAYS and day is None:
            day = DAYS[token]
        elif match and (match.group(2) or match.group(3)) and clock is None:
            hour, minute, suffix = int(match.group(1)), int(match.group(2) or 0), match.group(3)
            if suffix:
                # 12 am is 0, 12 pm is 12; 99 marks an hour outside 1-12, refused below.
                hour = hour % 12 + (12 if suffix == "pm" else 0) if 1 <= hour <= 12 else 99
            if hour > 24 or minute > 59:
                return None
            clock = f"{hour:02d}:{minute:02d}"
        else:
            return None
    if is_now:
        return "open now" if day is None and clock is None else None
    if day is None and clock is None:
        return None
    return " ".join(["open", *([NAMES[day]] if day is not None else []), *([clock] if clock else [])])
