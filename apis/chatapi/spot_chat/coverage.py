"""Does a new search keep what the user asked for?

When the model builds a new search, some parts of the message can get lost on the way: a
distance or a height, an object that another object "has", a second bound of a range. Others
appear that the user never wrote: a cuisine or an object read into a vague word such as
"place" or "spot". `missing_parts` compares the message with the query the turn built and
lists such parts as short notes. The chat loop shows them to the model once, which then fixes
the query or leaves it as it is; nothing is changed here.

The checks are deliberately narrow (English wording, SPOT's descriptor table): a note that is
wrong costs one more model call, a part that is lost costs the user the search.
"""

from __future__ import annotations

import re
import unicodedata

from .descriptors import get_descriptors, norm
from .policy import limitation
from .query import area_names
from .schema import MAX_ENTITIES, distances_in, in_metres, looks_like_distance, normalize_number


# Descriptors that are also everyday words for something other than a searchable object
# ("in this area", "on the map", "show me a place"), or for the search location itself.
_NOT_OBJECTS = frozenset("""
    area place spot location site map city town village country region district centre center
    city center city centre downtown neighbourhood neighborhood street side way point view
    stop end corner front top middle part one ones thing things option options time day night
    distance kind type sort range radius surroundings vicinity outskirts edge border nature
    building buildings wall walls roof floor entrance exit
""".split()) | {"city center", "city centre", "point of interest"}


# Words that name no object, into which a model tends to read one ("a nice spot" -> skate park).
_VAGUE_RE = re.compile(r"\b(?:place|places|spot|spots|somewhere|location|locations|site|sites)\b",
                       re.IGNORECASE)

# Numeric properties written as a number in front of a word, without a unit.
_COUNT_RE = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(?:-\s*)?(floors?|storeys?|stories|levels?|lanes?|tiers?|decks?)\b",
                       re.IGNORECASE)
# The lower bound of a range whose unit follows the upper one: "between 20 and 30 m".
_RANGE_RE = re.compile(r"\bbetween\s+(\d+(?:[.,]\d+)?)\s+(?:and|to)\s+\d+(?:[.,]\d+)?\s*([^\W\d_]+)",
                       re.IGNORECASE)

_TOGETHER_RE = re.compile(r"\b(?:each|all|apart|of each other|from each other|from one another)\b",
                          re.IGNORECASE)
_CORNER_RE = re.compile(r"\b(?:corner|intersection|junction|crossing)\s+of\b", re.IGNORECASE)
_AT_RE = re.compile(r"([^\W\d_][\w' -]{0,40}?)\s+at\s+(?:a|an|the)\s+([^\W\d_][\w' -]{0,40})", re.IGNORECASE)


def _plain(text) -> str:
    text = unicodedata.normalize("NFKD", norm(text))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^\w ]+", "", text.replace("'", "").replace("’", ""))


def _stem(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        word = word[:-3] + "y"
    elif word.endswith(("ches", "shes", "xes", "sses")):
        word = word[:-2]
    elif word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        word = word[:-1]
    # Also cut a final 'y', so that 'bakery' and 'bakeries' both give 'baker'.
    return word[:-1] if word.endswith("y") and len(word) > 3 else word


def _stems(text) -> set[str]:
    """Words of a text in a form that survives plurals ("bakeries" ~ "bakery", "benches" ~
    "bench")."""
    return {_stem(word) for word in _plain(text).split() if len(word) >= 2}


def _metres(text) -> float | None:
    try:
        return in_metres(text)
    except (ValueError, KeyError):
        return None


def _number(text) -> float | None:
    try:
        return float(normalize_number(str(text)))
    except ValueError:
        return None


def _lengths_in_query(query: dict) -> list[float]:
    found = [r.get("value") for r in query["relations"]]
    found += [e.get("maxDistance") for e in query["entities"]]
    found += [p.get("value") for e in query["entities"] for p in e.get("properties", [])
              if p.get("value") and looks_like_distance(p["value"])]
    return [m for m in (_metres(v) for v in found if v) if m is not None]


def _numbers_in_query(query: dict) -> list[float]:
    values = [p.get("value") for e in query["entities"] for p in e.get("properties", []) if p.get("value")]
    values += [e.get("minPoints") for e in query["entities"]]
    found = []
    for value in values:
        match = re.match(r"\s*(\d+(?:[.,]\d+)?)", str(value or ""))
        number = _number(match.group(1)) if match else None
        if number is not None:
            found.append(number)
    return found


def _texts_in_query(query: dict) -> str:
    parts = area_names(query.get("area")) or [""]
    for entity in query["entities"]:
        parts.append(str(entity["name"]).removeprefix("brand:"))
        parts += [f"{p.get('name', '')} {p.get('value') or ''}" for p in entity.get("properties", [])]
    return " | ".join(_plain(p) for p in parts)


def _reported(limitations, words: str) -> bool:
    """Whether a reported limit already names these words (one text inside the other), so
    a part left out on purpose is not asked for back.
    """
    words = _plain(words)
    return any(words and (words in _plain(item.get("detail", "")) or _plain(item.get("detail", "")) in words)
               and item.get("detail") for item in limitations or [])


def _same(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-6 * max(abs(a), abs(b), 1.0)


def lost_lengths(message: str, query: dict, limitations=()) -> list[str]:
    """Distances and heights the message gives that the query has nowhere."""
    have = _lengths_in_query(query)
    notes = []
    written = list(distances_in(message))
    for low, unit in _RANGE_RE.findall(message):
        try:
            written.append(f"{normalize_number(low)} {unit}")
        except ValueError:
            pass
    for distance in dict.fromkeys(written):
        metres = _metres(distance)
        if metres is None or any(_same(metres, h) for h in have) or _reported(limitations, distance):
            continue
        number = distance.split()[0]
        # Whole number only: '20' is not found inside '120' or '20.5' in a limit's detail.
        alone = re.compile(rf"(?<![\d.,]){re.escape(number)}(?![\d.,]*\d)")
        if any(alone.search(str(item.get("detail", ""))) for item in limitations or []):
            continue
        notes.append(f"'{distance}' is not in the query (a distance relation, a cluster's maxDistance "
                     "or a property such as height).")
    return notes


def lost_counts(message: str, query: dict, limitations=()) -> list[str]:
    """Numbers of floors, levels or lanes the message gives that no property has."""
    have = _numbers_in_query(query)
    notes = []
    for number, word in _COUNT_RE.findall(message):
        value = _number(number)
        if value is None or any(_same(value, h) for h in have) or _reported(limitations, f"{number} {word}"):
            continue
        notes.append(f"'{number} {word}' is not in the query (a property with that number).")
    return notes


def lost_objects(message: str, query: dict, limitations=()) -> list[str]:
    """Objects SPOT knows that the user wrote and the query has nowhere: an object another one
    "has", the object type next to a brand, the second of two objects."""
    descriptors = get_descriptors()
    if descriptors is None:
        return []
    in_query = _texts_in_query(query)
    query_stems = _stems(in_query)
    quoted = " ".join(m.group(0) for m in re.finditer(r"\"[^\"]*\"|“[^”]*”|'[^']{3,}'", message))
    notes = []
    for name, wrote in descriptors.scan(message).objects:
        key = norm(name)
        # A word read as a typo of an object ("contained" -> container, "tree hundred") is left
        # alone: only objects the user spelt as SPOT does (or as a plural) are checked.
        if _stems(wrote) != _stems(name) or re.search(rf"\b{re.escape(wrote)}\s+(?:hundred|thousand)\b",
                                                        message, re.IGNORECASE):
            continue
        if key in _NOT_OBJECTS or norm(wrote) in _NOT_OBJECTS or _plain(wrote) in _plain(quoted):
            continue
        # "on the bank of the canal", "the shore of the lake": the side of a line, not a bank or a shore to find
        if _SIDE_OF_RE.search(message) and norm(wrote) in _SIDE_WORDS:
            continue
        stems = _stems(name) | _stems(wrote)
        if not stems or stems & query_stems or _plain(name) in in_query or _reported(limitations, wrote):
            continue
        if _beside_line(wrote).search(message):
            notes.append(f"the user wrote '{wrote}' ('{name}', an object SPOT knows), which is not in the query. The "
                         "objects lie along, by or next to it: add it as an entity and relate each object to it with "
                         "a distance relation (the user's distance, else 200 m for 'along' or 'by', the table's for "
                         "'next to'), not contains.")
            continue
        notes.append(f"the user wrote '{wrote}' ('{name}', an object SPOT knows), which is not in the query. "
                     "If the user asked for it, add it as an entity with its relation (contains for an "
                     "object that another one has or contains), or as the object type next to a brand.")
    return notes


_SIDE_WORDS = frozenset({"bank", "banks", "shore", "shores", "edge", "side"})
_SIDE_OF_RE = re.compile(r"\b(?:banks?|shores?|edge|side)\s+of\b", re.IGNORECASE)
# a place named after "in" ("... along the Rhine in Cologne"), for a band along a line that lost it
_IN_PLACE_RE = re.compile(r"\bin\s+(?!the\b|a\b|an\b|this\b|my\b|general\b)([^\W\d_][\w'-]{2,})", re.IGNORECASE)

# A line the objects lie along ("bars along the Rhine river", "cafes by the river", "on the bank of the canal").
_LINE_NAME_RE = re.compile(r"^(?:river|stream|canal|creek|brook|coast|coastline|shore|seafront|waterfront|beach|road|"
                           r"street|avenue|motorway|highway|autobahn|railway|railway line|tram line|promenade|"
                           r"embankment|riverbank|lake|sea)$", re.IGNORECASE)


def _beside_line(wrote: str) -> re.Pattern:
    return re.compile(r"\b(?:along(?:side)?|by|beside|next to|on the (?:banks?|shores?|edge) of)\s+(?:the\s+|a\s+|an\s+)?"
                      r"(?:[\w'-]+\s+){0,2}" + re.escape(wrote) + r"\b", re.IGNORECASE)


_BY_ANY_LINE_RE = re.compile(r"\b(?:along(?:side)?|by the|on the (?:banks?|shores?|edge) of)\b", re.IGNORECASE)


def line_contains(message: str, query: dict) -> list[str]:
    """A river, road or coast that "contains" the objects: such a line contains nothing; the user meant a distance."""
    names = {e["id"]: str(e["name"]) for e in query["entities"]}
    notes = []
    area = query.get("area") or {}
    if area.get("type") == "along" and _BY_ANY_LINE_RE.search(message):
        value = _plain(area.get("value", ""))
        places = [p for p in _IN_PLACE_RE.findall(message) if _plain(p) not in value]
        if places:
            notes.append(f"the user also names the place '{places[0]}': the area is that place, and the line "
                         f"'{area.get('value')}' is an entity of its own (its name as a name property) with a distance "
                         "relation from each object to it (the user's distance, else 200 m).")
    for relation in query["relations"]:
        # A short distance (at most 50 m) to a line such as a river or a road.
        if relation.get("type") == "distance" and _LINE_NAME_RE.match(names.get(relation["target"], "").strip()) \
                and (str(relation.get("spatial_term", "")).lower() == "along" or _BY_ANY_LINE_RE.search(message)) \
                and (_metres(relation.get("value")) or 0) <= 50 and not distances_in(message) \
                and not re.search(r"\b(?:next to|beside|besides)\b", message, re.IGNORECASE):
            notes.append(f"entity {relation['source']} is 'along' entity {relation['target']} "
                         f"({names[relation['target']]}) at {relation.get('value')}: a river or road is measured from "
                         "its middle line, so that distance often finds nothing. Without a distance from the user, use "
                         "200 m and no spatial_term. The user did not see this check: in the reply, only say that the "
                         "objects are searched within 200 m of the line.")
        if relation.get("type") == "contains" and _LINE_NAME_RE.match(names.get(relation["source"], "").strip()):
            notes.append(f"entity {relation['source']} ({names[relation['source']]}) contains entity "
                         f"{relation['target']}: a river, road or coast contains nothing. Replace it with a distance "
                         "relation from the object to the line (the user's distance, else 200 m for 'along' or 'by'), "
                         "and keep the line.")
    return notes


def invented_parts(message: str, query: dict) -> list[str]:
    """Objects and values the user did not write, read into a vague word ("a place", "a spot")."""
    if not _VAGUE_RE.search(message):
        return []
    said = _stems(message)
    said_text = _plain(message)
    notes = []
    for entity in query["entities"]:
        name = str(entity["name"])
        if not name.lower().startswith("brand:") and not (_stems(name) & said):
            notes.append(f"entity '{name}' is not in the user's words. A vague word such as 'place' or "
                         "'spot' is no object: keep the entity only if the user's words clearly ask for "
                         "it (also in other words or another language), otherwise remove it and ask what "
                         "kind of place is meant.")
        for prop in entity.get("properties", []):
            value = str(prop.get("value") or "")
            if value and not looks_like_distance(value) and _number(value) is None \
                    and _plain(value) not in said_text and not (_stems(value) & said):
                notes.append(f"'{prop['name']} = {value}' of entity '{name}' is not in the user's words; "
                             "remove it unless the user asked for it.")
    return notes


def wrong_contains(message: str, query: dict) -> list[str]:
    """"X at Y" built as "Y contains X": 'at' is SPOT's spatial term (100 m), not containment."""
    names = {e["id"]: _stems(e["name"]) for e in query["entities"]}
    notes = []
    pairs = [(_stems(a), _stems(b)) for a, b in _AT_RE.findall(message)]
    for relation in query["relations"]:
        if relation.get("type") != "contains":
            continue
        inner, outer = names.get(relation["target"], set()), names.get(relation["source"], set())
        if any(inner & before and outer & after for before, after in pairs):
            notes.append(f"the user wrote that entity {relation['target']} is 'at' entity "
                         f"{relation['source']}: 'at' is a spatial term (a distance relation of 100 m "
                         "with spatial_term 'at'), not contains.")
    return notes


def unrelated_to_cluster(message: str, query: dict) -> list[str]:
    """"a water taxi and two war memorials, each 0.25 mi apart": the distance of a cluster that
    the user gives for all objects also relates the other objects to it."""
    if len(query["entities"]) < 2 or not _TOGETHER_RE.search(message):
        return []
    related = {r["source"] for r in query["relations"]} | {r["target"] for r in query["relations"]}
    written = [m for m in (_metres(d) for d in distances_in(message)) if m is not None]
    clusters = [e for e in query["entities"] if e["type"] == "cluster" and e.get("maxDistance")
                and any(_same(_metres(e["maxDistance"]) or -1, w) for w in written)]
    loose = [e for e in query["entities"] if e["id"] not in related and e not in clusters]
    if not clusters or not loose:
        return []
    cluster = clusters[0]
    return [f"entity {e['id']} ({e['name']}) is not related to anything. If '{cluster['maxDistance']}' "
            f"applies to all objects ('each', 'all ... apart'), also relate it to cluster {cluster['id']} "
            f"({cluster['name']}) with that distance." for e in loose]


def corner_distance(message: str, query: dict) -> list[str]:
    """"The corner of X and Y": the two streets meet, which is the relation 'intersects';
    it used to be two streets within 50 m (handover point 20), and a distance of any other length
    is as wrong now as it was then."""
    if not _CORNER_RE.search(message):
        return []
    if any(r.get("type") == "intersects" for r in query["relations"]):
        return []
    return [f"the user asks for a corner, a crossing or an intersection of two streets: relate the two "
            f"streets with type 'intersects' (they meet), not with a distance."
            for r in query["relations"] if r.get("type") == "distance" and r.get("value")][:1]


def objects_in(message: str) -> list[str]:
    """The different objects SPOT knows in a message, without words such as "area" or "place"."""
    descriptors = get_descriptors()
    if descriptors is None:
        return []
    found = []
    for name, wrote in descriptors.scan(message).objects:
        if norm(name) not in _NOT_OBJECTS and _stems(wrote) == _stems(name):
            found.append(name)
    return list(dict.fromkeys(found))


def too_many_objects(message: str, query: dict, limitations=()) -> list[dict]:
    """The too_many limit for a message with more objects than a search holds, when the model
    kept fewer without saying so (handover point 20: the tools only see what it passes on)."""
    if any(item.get("category") == "too_many" for item in limitations or []):
        return []
    objects = objects_in(message)
    if len(objects) <= MAX_ENTITIES or len(query.get("entities", [])) >= len(objects):
        return []
    in_query = _stems(_texts_in_query(query))
    left_out = [o for o in objects if not (_stems(o) & in_query)]
    # Name the objects the query lacks; if none is missing by name, the ones past the maximum.
    return [limitation("too_many", ", ".join(left_out or objects[MAX_ENTITIES:]))]


def missing_parts(message: str, query: dict, limitations=()) -> list[str]:
    """Everything above, for a query that a turn built from `message`."""
    if not query.get("entities"):
        return []
    return [*lost_lengths(message, query, limitations), *lost_counts(message, query, limitations),
            *lost_objects(message, query, limitations), *invented_parts(message, query),
            *wrong_contains(message, query), *line_contains(message, query), *unrelated_to_cluster(message, query),
            *corner_distance(message, query)]
