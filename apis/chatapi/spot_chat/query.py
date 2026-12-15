"""The search query: a plain dict with `area`, `entities` and `relations`.

All functions here are pure: they take plain Python data and either return
normalised data or raise `QueryError` with a message the LLM can act on.
"""

from __future__ import annotations

import copy
import re

import yaml

from .descriptors import get_descriptors, norm
from .schema import (
    DEFAULT_CLUSTER_DISTANCE,
    INCLUDE_SPATIAL_TERM,
    MAX_ENTITIES,
    MAX_PROPERTIES,
    FORBIDDEN_PROPERTY_NAMES,
    LOCATION_PROPERTY_NAMES,
    OPERATOR_ALIASES,
    OPERATORS,
    TEXT_PROPERTIES,
    clean_text,
    looks_like_distance,
    normalize_distance,
    normalize_spatial_term,
)


class QueryError(ValueError):
    """Invalid tool input. The message is sent back to the model verbatim."""


def _distance(raw, what: str) -> str:
    try:
        return normalize_distance(raw)
    except ValueError as exc:
        raise QueryError(f"{what}: {exc}") from None


MAX_TEXT_CHARS = 120      # longest place name, object name or property value
_MARKUP_RE = re.compile(r"<\s*[A-Za-z/!?]|&#|[\x00-\x1f\x7f]")
_OSM_TAG_RE = re.compile(r"^[a-z][a-z_]*(?::[a-z_]+)*=[^\s=]+$")     # "amenity=bar", "addr:city=Bonn"


def _text(raw, what: str) -> str:
    """A name or value as plain text. The frontend renders these, and they come from the
    user's message or from a query the client sent, so markup is refused, not cleaned up."""
    text = clean_text(raw)
    if _MARKUP_RE.search(text):
        raise QueryError(f"{what} must be plain text without HTML or other markup; leave that part out")
    if len(text) > MAX_TEXT_CHARS:
        raise QueryError(f"{what} is too long (at most {MAX_TEXT_CHARS} characters)")
    return text


def empty_query() -> dict:
    return {"area": {"type": "bbox"}, "entities": [], "relations": []}


def is_empty(query: dict) -> bool:
    return not query["entities"] and query["area"].get("type") == "bbox"


# --------------------------------------------------------------------------- #
# Area
# --------------------------------------------------------------------------- #

AREA_KINDS = ("bbox", "area", "circle", "along", "areas")
MAX_AREAS = 10            # several areas at once (imr.v2 takes 2 to 10)

# A part of a named area ("the north of Hamburg"): a half or a quarter of its bounding box, or its middle third
PARTS = ("north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest", "center")
_PART_WORDS = {"centre": "center", "central": "center", "middle": "center", "downtown": "center",
               "northern": "north", "southern": "south", "eastern": "east", "western": "west"}


def normalize_part(raw) -> str:
    """The part of an area as one of `PARTS` ("north-east", "Northern", "centre" are read)."""
    word = " ".join(str(raw).lower().replace("-", " ").replace("_", " ").split())
    word = word.replace("north east", "northeast").replace("north west", "northwest")
    word = word.replace("south east", "southeast").replace("south west", "southwest")
    for old, new in (("northern", "north"), ("southern", "south"), ("eastern", "east"), ("western", "west")):
        word = word.replace(old, new)
    word = _PART_WORDS.get(word, word)
    if word not in PARTS:
        raise QueryError(f"the part of the area '{raw}' is none of {', '.join(PARTS)}")
    return word


def normalize_area(raw) -> dict:
    """The search area: the visible map (`bbox`), a named place (`area` + value), and, since
    imr.v2, a circle of `radius` around a point named by `value` (an address, coordinates,
    a place), a band of `radius` along a line named by `value` (a road, a river), or several named
    places at once (`areas` + `values`)."""
    if not isinstance(raw, dict):
        raise QueryError("area must be an object like {type: 'area', value: 'Cologne'}")
    area_type = str(raw.get("type") or "").strip().lower()
    if area_type and area_type not in AREA_KINDS:
        raise QueryError(f"unknown area type '{area_type}'; use one of {', '.join(AREA_KINDS)}")
    if area_type == "areas" or (not area_type and raw.get("values")):
        values = raw.get("values")
        if not isinstance(values, list):
            raise QueryError("an area of type 'areas' needs values: the list of place names")
        names = list(dict.fromkeys(v for v in (_text(v or "", "a place name") for v in values) if v))
        # A list with one place (or repeats of it) is the plain 'area', not 'areas'.
        if len(names) == 1:
            return {"type": "area", "value": names[0]}
        if not names:
            raise QueryError("an area of type 'areas' needs values: the list of place names")
        if len(names) > MAX_AREAS:
            raise QueryError(f"at most {MAX_AREAS} places can be searched at once")
        return {"type": "areas", "values": names}
    value = _text(raw.get("value") or "", "the area value")
    if area_type in ("circle", "along"):
        what = "the point the circle is around" if area_type == "circle" else "the road, river or line"
        if not value:
            raise QueryError(f"an area of type '{area_type}' needs a value: {what}, as the user wrote it")
        if raw.get("radius") in (None, ""):
            raise QueryError(f"an area of type '{area_type}' needs a radius, e.g. '500 m'")
        radius = _distance(raw["radius"], "the area radius")
        if float(radius.split()[0]) <= 0:
            raise QueryError("the area radius must be more than 0")
        return {"type": area_type, "value": value, "radius": radius}
    if value:                                   # a place name always wins over 'bbox'
        area = {"type": "area", "value": value}
        if raw.get("part") not in (None, ""):
            area["part"] = normalize_part(raw["part"])
        return area
    if area_type == "area":
        raise QueryError("area of type 'area' needs a value (the place name)")
    if raw.get("part") not in (None, ""):
        raise QueryError("a part ('north', 'center', ...) belongs to a named place: give the place as the value")
    return {"type": "bbox"}


def area_names(area: dict | None) -> list[str]:
    """The place names of an area: its value, or each of several areas."""
    area = area or {}
    if area.get("type") == "areas":
        return [str(v) for v in area.get("values") or [] if v]
    return [str(area["value"])] if area.get("value") else []


def describe_area(area: dict | None) -> str:
    """The area in a few words: "Bonn", "Bonn and Siegburg", "within 2 km of X", "within 200 m of
    the Rhine" ("" for the visible map)."""
    area = area or {}
    names = area_names(area)
    if area.get("type") in ("circle", "along"):
        return f"within {area.get('radius')} of {names[0]}"
    if len(names) > 1:
        return ", ".join(names[:-1]) + " and " + names[-1]
    if names and area.get("part"):
        return f"the {area['part']} of {names[0]}" if area["part"] != "center" else f"the center of {names[0]}"
    return names[0] if names else ""


# --------------------------------------------------------------------------- #
# Properties
# --------------------------------------------------------------------------- #

def normalize_property(raw) -> dict:
    if isinstance(raw, str):                      # tolerate "outdoor seating"
        raw = {"name": raw}
    if not isinstance(raw, dict) or not raw.get("name"):
        raise QueryError("every property needs a name, e.g. {name: 'outdoor seating'}")

    name = _text(raw["name"], "a property name")
    key = name.lower()
    if "=" in name or ":" in name or key in FORBIDDEN_PROPERTY_NAMES:
        raise QueryError(
            f"property '{name}' looks like an OpenStreetMap tag. Do not tag: describe the "
            "object in the entity name (e.g. name 'bar') and use SPOT property names."
        )
    if key in LOCATION_PROPERTY_NAMES or key.startswith("addr"):
        raise QueryError(
            f"property '{name}' is a location. Put place names in the area "
            "(set_area / new_query area), not on entities."
        )

    value = raw.get("value")
    value = None if value is None or str(value).strip() == "" else _text(value, f"the value of '{name}'")
    if value is not None and _OSM_TAG_RE.match(value):
        raise QueryError(
            f"the value '{value}' of '{name}' looks like an OpenStreetMap tag. Do not tag: describe "
            "the object in the entity name (e.g. name 'bar') and leave the tag out."
        )
    operator = raw.get("operator")
    operator = None if operator in (None, "") else str(operator).strip().lower()
    operator = OPERATOR_ALIASES.get(operator, operator)

    descriptors = get_descriptors()
    spec = descriptors.property(name) if descriptors else None
    if spec is not None:
        return _apply_property_spec(spec, name, operator, value)

    # Property not in SPOT's table (or no table loaded): generic rules.
    if value is None:
        if operator:
            raise QueryError(f"property '{name}' has operator '{operator}' but no value")
        return {"name": name}
    if key in TEXT_PROPERTIES:
        operator = "~"
        value = text_value(value)                 # "Zren*" starts with, "*Zren" ends with, "*Zren*" -> "Zren"
    elif operator is None:
        operator = "="
    if operator not in OPERATORS:
        raise QueryError(f"operator '{operator}' is not allowed; use one of {', '.join(OPERATORS)}")
    if operator in ("<", ">") and not any(ch.isdigit() for ch in value):
        raise QueryError(f"operator '{operator}' needs a numeric value, got '{value}'")
    if key not in TEXT_PROPERTIES and looks_like_distance(value):
        value = normalize_distance(value)         # "20 meters" -> "20 m"
    return {"name": name, "operator": operator, "value": value}


def text_value(value: str) -> str:
    """A text value as SPOT's query API reads it: one "*" at the end means "starts with", one at the
    start "ends with"; a "*" on both sides, or in the middle, is just "contains" the letters, so "*Zren*" is
    "Zren". Only the letters stay otherwise."""
    text = value.strip()
    core = text.strip("*").strip()
    if not core:
        return text
    starts, ends = text.endswith("*"), text.startswith("*")
    if starts and not ends:
        return core + "*"
    if ends and not starts:
        return "*" + core
    return core


def plain_text_values(query: dict) -> dict:
    """A copy of the query with every text value as the letters alone ("Zren*" -> "Zren"): the official
    benchmark's gold writes "starts with" and "ends with" as the plain value, so its scorer reads this form."""
    out = copy.deepcopy(query)
    for entity in out.get("entities", []):
        for prop in entity.get("properties", []):
            if prop.get("operator") == "~" and isinstance(prop.get("value"), str):
                prop["value"] = prop["value"].strip("*").strip() or prop["value"]
    return out


_DAY_NAMES = {0: ("monday", "mon", "mo"), 1: ("tuesday", "tues", "tue", "tu"), 2: ("wednesday", "wed", "we"),
              3: ("thursday", "thurs", "thur", "thu", "th"), 4: ("friday", "fri", "fr"),
              5: ("saturday", "sat", "sa"), 6: ("sunday", "sun", "su")}
_DAY_OF = {word: number for number, words in _DAY_NAMES.items() for word in words}
_CLOCK_RE = re.compile(r"^(\d{1,2})(?::(\d{2}))?(am|pm)?$")


def opening_need(value: str) -> str:
    """The opening-hours need of a value, in the form the query API reads: "open now", "open sunday",
    "open 14:30", "open sunday 14:30" (a day name, English, and a 24-hour time; "3 pm" is read). Raises QueryError
    for anything else, with the forms that work."""
    words = [w for w in " ".join(str(value).lower().replace(",", " ").split()).split()
             if w not in ("open", "on", "at", "is", "from")]
    tokens, index = [], 0
    while index < len(words):
        if index + 1 < len(words) and words[index + 1] in ("am", "pm") and words[index].isdigit():
            tokens.append(words[index] + words[index + 1])
            index += 2
        else:
            tokens.append(words[index])
            index += 1
    day = clock = None
    is_now = False
    for token in tokens:
        match = _CLOCK_RE.match(token)
        if token == "now":
            is_now = True
        elif token in _DAY_OF and day is None:
            day = _DAY_OF[token]
        elif match and (match.group(2) or match.group(3)) and clock is None:
            hour, minute, suffix = int(match.group(1)), int(match.group(2) or 0), match.group(3)
            if suffix:
                # 12 am is 00:00, 12 pm is 12:00; an am/pm hour outside 1-12 becomes 99, which fails the
                # range check below.
                hour = hour % 12 + (12 if suffix == "pm" else 0) if 1 <= hour <= 12 else 99
            if hour > 24 or minute > 59:
                # False: a time out of range (None: no time given); it raises after the loop.
                clock = False
            else:
                clock = f"{hour:02d}:{minute:02d}"
        else:
            raise QueryError(f"'{value}' is not an opening-hours need: use 'open now', 'open 14:30', "
                             "'open sunday' or 'open sunday 14:30' (a weekday name and a time; other dates cannot "
                             "be searched, report them as a limit)")
    if clock is False or (not is_now and day is None and clock is None) or (is_now and (day is not None or clock)):
        raise QueryError(f"'{value}' is not an opening-hours need: use 'open now', 'open 14:30', "
                         "'open sunday' or 'open sunday 14:30'")
    if is_now:
        return "open now"
    return " ".join(["open", *([_DAY_NAMES[day][0]] if day is not None else []), *([clock] if clock else [])])


def _is_opening_hours(spec) -> bool:
    return any(norm(n) == "opening hours" for n in spec.names)


def _apply_property_spec(spec, name: str, operator, value) -> dict:
    """Enforce the value type SPOT's tag table defines for this property."""
    if spec.kind == "flag":                       # fixed value, e.g. "outdoor seating"
        if value is not None and _is_opening_hours(spec):      # "open now", "open sunday 14:30" (CAP-c4)
            if re.search(r"24\s*/\s*7|24 hours|around the clock|always", str(value).lower()):
                return {"name": "open 24/7"}
            return {"name": name, "operator": "=", "value": opening_need(value)}
        return {"name": name}
    if value is None:
        example = "'20 m' or '3'" if spec.kind == "numeric" else "'red'" if spec.is_colour else "'italian'"
        raise QueryError(f"property '{name}' needs a value, e.g. {example}")
    if spec.kind == "numeric":
        operator = "=" if operator in (None, "~") else operator
        if operator not in ("=", "<", ">"):
            raise QueryError(f"'{name}' takes the operators =, < or >, not '{operator}'")
        if not any(ch.isdigit() for ch in value):
            raise QueryError(f"'{name}' needs a number, got '{value}'")
        if looks_like_distance(value):
            value = normalize_distance(value)     # "20 meters" -> "20 m"
        return {"name": name, "operator": operator, "value": value}
    if spec.operator == "~":
        value = text_value(value)                 # "Zren*" starts with, "*Zren" ends with, "*Zren*" -> "Zren"
    if spec.is_colour:
        value = value.lower()
    return {"name": name, "operator": spec.operator, "value": value}


def _property_key(prop: dict) -> tuple:
    """Properties with the same key replace each other. A lower and an upper bound of one number
    ("between 20 and 30 m": height > 20 m, height < 30 m) are two conditions, so "<" and ">"
    are part of the key."""
    operator = prop.get("operator")
    return (prop["name"].lower(), operator if operator in ("<", ">") else "")


def merge_properties(existing: list[dict], new: list[dict]) -> list[dict]:
    """Add properties, replacing any existing property with the same name (and, for "<" and
    ">", the same operator)."""
    merged = {_property_key(p): p for p in existing}
    for prop in new:
        key = _property_key(prop)
        if key[1] == "":                  # a plain value replaces every bound of that name
            merged = {k: v for k, v in merged.items() if k[0] != key[0]}
        else:                             # a bound replaces a plain value of that name
            merged.pop((key[0], ""), None)
        merged[key] = prop
    return list(merged.values())


# --------------------------------------------------------------------------- #
# Entities
# --------------------------------------------------------------------------- #

NOT_AN_OBJECT = frozenset({"something", "anything", "thing", "object", "stuff", "item"})


MAX_ALTERNATIVES = 4      # "a cafe, a bar, a pub or a club": one name and up to four others


def _alternatives(raw, name: str) -> list[str]:
    """The other object kinds of "A or B": one entity that is any of them. Names as for
    an entity name, without repeats and without the entity's own."""
    if raw in (None, "", []):
        return []
    if not isinstance(raw, list):
        raise QueryError(f"alternatives of '{name}' must be a list of object names")
    found = []
    for item in raw:
        other = _text(item or "", "an alternative name")
        if not other or other.lower() == name.lower() or other.lower() in (f.lower() for f in found):
            continue
        if "=" in other or ":" in other:
            raise QueryError(f"alternative '{other}' looks like an OpenStreetMap tag; use the user's words in singular")
        found.append(other)
    if len(found) > MAX_ALTERNATIVES:
        raise QueryError(f"at most {MAX_ALTERNATIVES} alternatives of one object")
    return found


SIZE_KEYS = ("min_area", "max_area", "min_length", "max_length")
_AREA_RE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*(m2|m²|sqm|sq m|ha|hectares?|km2|km²|sq km|acres?)?\s*$", re.IGNORECASE)
TOP_BY = ("area", "length", "distance")
MAX_TOP = 100


def _size(raw, name: str) -> dict:
    """The size limits of an entity: areas as '1 ha', '5000 m2', '2 km2', lengths as a distance."""
    if not isinstance(raw, dict):
        raise QueryError(f"size of '{name}' must be an object with min_area, max_area, min_length or max_length")
    size = {}
    for key, value in raw.items():
        if key not in SIZE_KEYS:
            raise QueryError(f"size of '{name}' has no '{key}'; use {', '.join(SIZE_KEYS)}")
        if value in (None, ""):
            continue
        if "area" in key:
            found = _AREA_RE.match(str(value))
            if not found:
                raise QueryError(f"{key} of '{name}' must be an area like '1 ha', '5000 m2' or '2 km2', got '{value}'")
            number = found.group(1).replace(",", ".")
            unit = (found.group(2) or "m2").lower().replace("m²", "m2").replace("km²", "km2").replace("sqm", "m2")
            unit = {"sq m": "m2", "sq km": "km2", "hectare": "ha", "hectares": "ha", "acres": "acre"}.get(unit, unit)
            size[key] = f"{number} {unit}"
        else:
            size[key] = _distance(value, f"{key} of '{name}'")
    return size


def _top(raw, name: str) -> dict:
    """"The 3 biggest", "the longest", "the nearest to X": n, by area / length / distance, order, and for
    a distance the id of the entity it is measured to."""
    if not isinstance(raw, dict):
        raise QueryError(f"top of '{name}' must be an object like {{n: 3, by: 'area'}}")
    try:
        count = int(raw.get("n", 1))
    except (TypeError, ValueError):
        raise QueryError(f"top.n of '{name}' must be a whole number") from None
    if not 1 <= count <= MAX_TOP:
        raise QueryError(f"top.n of '{name}' must be from 1 to {MAX_TOP}")
    by = str(raw.get("by") or "").strip().lower()
    by = {"size": "area", "biggest": "area", "nearest": "distance", "closest": "distance"}.get(by, by)
    if by not in TOP_BY:
        raise QueryError(f"top.by of '{name}' must be one of {', '.join(TOP_BY)}")
    top = {"n": count, "by": by}
    order = str(raw.get("order") or "").strip().lower()
    if order:
        if order not in ("asc", "desc"):
            raise QueryError(f"top.order of '{name}' must be asc or desc")
        top["order"] = order
    if by == "distance":
        try:
            top["to"] = int(raw["to"])
        except (KeyError, TypeError, ValueError):
            raise QueryError(f"top.by 'distance' of '{name}' needs 'to': the id of the entity it is nearest to") from None
    return top


def check_tops(query: dict) -> None:
    """A 'nearest to' needs another entity of the query (raises QueryError)."""
    ids = {e["id"] for e in query["entities"]}
    for entity in query["entities"]:
        top = entity.get("top")
        if top and top["by"] == "distance" and (top["to"] not in ids or top["to"] == entity["id"]):
            raise QueryError(f"'{entity['name']}' is the nearest to entity {top['to']}, which must be another entity "
                             f"of the query (ids: {', '.join(map(str, sorted(ids)))})")


def normalize_entity(raw, entity_id: int) -> dict:
    if not isinstance(raw, dict):
        raise QueryError("each entity must be an object with at least a name")
    name = _text(raw.get("name") or "", "an entity name")
    if not name:
        raise QueryError("every entity needs a name, e.g. 'restaurant'")
    if "=" in name or (":" in name and not name.lower().startswith("brand:")):
        raise QueryError(
            f"entity name '{name}' looks like an OpenStreetMap tag. Use the user's words "
            "in singular, e.g. 'bar' or 'train station' (or 'brand:<Brand>' for a bare brand)."
        )

    if name.lower() in NOT_AN_OBJECT or name.lower().endswith((" object", " thing")):
        raise QueryError(
            f"'{name}' does not say what kind of object is meant. If the user named no object, "
            "build nothing for it, ask what kind of object it is, and report a shape or look "
            "the user described with report_limitations (appearance)."
        )

    min_points = raw.get("minPoints")
    entity_type = str(raw.get("type") or "").strip().lower()
    if not entity_type:
        entity_type = "cluster" if min_points else "nwr"
    if entity_type not in ("nwr", "cluster"):
        raise QueryError(f"entity type '{entity_type}' is not allowed; use 'nwr' or 'cluster'")

    entity = {"id": entity_id, "name": name, "type": entity_type}
    if entity_type == "cluster":
        try:
            min_points = int(min_points)
        except (TypeError, ValueError):
            raise QueryError(f"cluster '{name}' needs minPoints (how many), e.g. 3") from None
        if min_points < 2:
            raise QueryError(f"cluster '{name}' needs minPoints >= 2; use type 'nwr' for one object")
        entity["minPoints"] = min_points
        if raw.get("maxDistance"):
            entity["maxDistance"] = _cluster_distance(raw["maxDistance"], name)

    alternatives = _alternatives(raw.get("alternatives"), name)
    if alternatives:
        entity["alternatives"] = alternatives
    if raw.get("size"):
        if entity_type == "cluster":
            raise QueryError(f"a size belongs to a single object, not to the cluster '{name}'")
        size = _size(raw["size"], name)
        if size:
            entity["size"] = size
    if raw.get("top"):
        entity["top"] = _top(raw["top"], name)

    props = raw.get("properties") or []
    if not isinstance(props, list):
        raise QueryError(f"properties of '{name}' must be a list")
    if props:
        entity["properties"] = merge_properties([], [normalize_property(p) for p in props])
    return entity


def _cluster_distance(raw, name: str) -> str:
    """A distance, or a relative spatial term ("three benches next to each other" -> 50 m)."""
    try:
        return normalize_distance(raw)
    except ValueError:
        term, default = normalize_spatial_term(raw)
        if default:
            return default
        raise QueryError(
            f"maxDistance of '{name}' must be a distance like '100 m' or a spatial term like "
            f"'next to', got '{raw}'"
        ) from None


def get_entity(query: dict, entity_id) -> dict:
    for entity in query["entities"]:
        if entity["id"] == entity_id:
            return entity
    ids = ", ".join(str(e["id"]) for e in query["entities"]) or "none"
    raise QueryError(f"there is no entity with id {entity_id} (existing ids: {ids})")


# --------------------------------------------------------------------------- #
# Relations
# --------------------------------------------------------------------------- #

def normalize_relation(raw, entity_ids: set[int]) -> dict:
    if not isinstance(raw, dict):
        raise QueryError("each relation must be an object with source, target and type")
    try:
        source, target = int(raw["source"]), int(raw["target"])
    except (KeyError, TypeError, ValueError):
        raise QueryError("a relation needs integer 'source' and 'target' entity ids") from None
    for eid in (source, target):
        if eid not in entity_ids:
            raise QueryError(f"relation refers to entity {eid}, which does not exist")
    if source == target:
        raise QueryError("a relation must connect two different entities")

    rel_type = str(raw.get("type") or "").strip().lower()
    if not rel_type:
        rel_type = "distance" if raw.get("value") or raw.get("spatial_term") else ""
    if rel_type == "contains":
        return _relation_options(raw, {"source": source, "target": target, "type": "contains"})
    if rel_type == "intersects":                   # CAP-c6: they meet or cross; no distance, no direction
        return _relation_options(raw, {"source": source, "target": target, "type": "intersects"})
    if rel_type != "distance":
        raise QueryError(f"relation type '{rel_type}' is not allowed; use 'distance', 'contains' or 'intersects'")

    relation = {"source": source, "target": target, "type": "distance"}
    term, default = (None, None)
    if raw.get("spatial_term"):
        term, default = normalize_spatial_term(raw["spatial_term"])
    if default:                                   # a table term always has its table distance
        relation["value"] = default
    elif raw.get("value"):
        relation["value"] = _distance(raw["value"], "relation value")
    elif term:
        raise QueryError(
            f"'{term}' is not a known spatial term, so give a value (e.g. '100 m') as well"
        )
    else:
        raise QueryError("a distance relation needs a value like '400 m' or a spatial_term like 'next to'")
    if term:
        relation["spatial_term"] = term
        if raw.get("direction") in (None, "") and term in COMPASS_TERMS:
            raw = {**raw, "direction": COMPASS_TERMS[term]}      # "a pharmacy north of a church": source lies north
    return _relation_options(raw, relation)


# The compass terms of the table are a direction now, not only a distance
COMPASS_TERMS = {"north of": "north", "south of": "south", "east of": "east", "west of": "west",
                 "north-east of": "northeast", "north-west of": "northwest",
                 "south-east of": "southeast", "south-west of": "southwest"}
COMPASS = tuple(COMPASS_TERMS.values())


def _count(raw, what: str) -> int:
    try:
        if isinstance(raw, bool) or (isinstance(raw, str) and not raw.strip().isdigit()) or int(raw) < 0:
            raise ValueError(raw)
        return int(raw)
    except (TypeError, ValueError):
        raise QueryError(f"{what} must be a whole number, 0 or more") from None


def _relation_options(raw: dict, relation: dict) -> dict:
    """The finer terms of a relation: `direction` (the source lies in that compass
    direction of the target), `min_value` (at least this far apart), `negate` (no object of the target in that
    relation), `min_count` / `max_count` (at least / at most so many of the target)."""
    direction = raw.get("direction")
    if direction not in (None, ""):
        word = " ".join(str(direction).lower().replace("_", " ").replace("-", " ").split())
        word = {"north east": "northeast", "north west": "northwest", "south east": "southeast",
                "south west": "southwest"}.get(word, word)
        if relation["type"] != "distance":
            raise QueryError("a direction belongs on a distance relation")
        if word not in COMPASS:
            raise QueryError(f"direction '{direction}' is none of {', '.join(COMPASS)}")
        relation["direction"] = word
    if raw.get("min_value") not in (None, ""):
        if relation["type"] != "distance":
            raise QueryError("a minimum distance belongs on a distance relation")
        relation["min_value"] = _distance(raw["min_value"], "relation min_value")
    negate = raw.get("negate")
    if isinstance(negate, str):
        negate = negate.strip().lower() in ("true", "yes", "1")
    if negate:
        relation["negate"] = True
    for key in ("min_count", "max_count"):
        if raw.get(key) not in (None, ""):
            relation[key] = _count(raw[key], key)
    low, high = relation.get("min_count"), relation.get("max_count")
    if relation.get("negate") and (low or 0) > 0:
        raise QueryError("'negate' means none: do not give a min_count above 0 with it")
    if low is not None and high is not None and low > high:
        raise QueryError(f"min_count {low} is above max_count {high}")
    if relation.get("negate") and relation.get("direction"):
        raise QueryError("a direction cannot be given for objects that are to be absent")
    return relation


def find_relation(query: dict, a: int, b: int) -> int:
    """Index of the relation between a and b (either direction)."""
    for i, rel in enumerate(query["relations"]):
        if {rel["source"], rel["target"]} == {a, b}:
            return i
    raise QueryError(f"there is no relation between entity {a} and entity {b}")


def check_new_relation(query: dict, relation: dict) -> None:
    pair = {relation["source"], relation["target"]}
    for rel in query["relations"]:
        if {rel["source"], rel["target"]} == pair:
            raise QueryError(
                f"entities {relation['source']} and {relation['target']} are already related; "
                "use update_relation to change that relation"
            )


# --------------------------------------------------------------------------- #
# Whole-query helpers
# --------------------------------------------------------------------------- #

def fill_cluster_distances(query: dict) -> list[str]:
    """Give clusters without maxDistance the distance of their relation, else 50 m."""
    notes = []
    for entity in query["entities"]:
        if entity["type"] != "cluster" or entity.get("maxDistance"):
            continue
        distance = next(
            (r["value"] for r in query["relations"]
             if r["type"] == "distance" and entity["id"] in (r["source"], r["target"])),
            DEFAULT_CLUSTER_DISTANCE,
        )
        entity["maxDistance"] = distance
        notes.append(f"cluster {entity['id']} ({entity['name']}) got maxDistance {distance}")
    return notes


def renumber(query: dict) -> dict[int, int]:
    """Make entity ids 0..n-1 again and update relations. Returns {old: new} for changed ids."""
    mapping = {e["id"]: i for i, e in enumerate(query["entities"])}
    for entity in query["entities"]:
        entity["id"] = mapping[entity["id"]]
    for rel in query["relations"]:
        rel["source"], rel["target"] = mapping[rel["source"]], mapping[rel["target"]]
    for entity in query["entities"]:
        # top.to is an entity id like the ends of a relation, so it follows the new numbers.
        if entity.get("top", {}).get("to") in mapping:
            entity["top"]["to"] = mapping[entity["top"]["to"]]
    return {old: new for old, new in mapping.items() if old != new}


def warnings_for(query: dict) -> list[str]:
    """Problems that are allowed mid-edit but should be fixed before the turn ends."""
    warnings = []
    if len(query["entities"]) > MAX_ENTITIES:
        warnings.append(
            f"the query has {len(query['entities'])} entities, but SPOT supports at most "
            f"{MAX_ENTITIES}. Tell the user and ask which objects to keep."
        )
    for entity in query["entities"]:
        count = len(entity.get("properties", []))
        if count > MAX_PROPERTIES:
            warnings.append(
                f"entity {entity['id']} ({entity['name']}) has {count} properties, but SPOT supports "
                f"at most {MAX_PROPERTIES} per object. Tell the user and ask which to keep."
            )
    if query["relations"]:
        linked = {r["source"] for r in query["relations"]} | {r["target"] for r in query["relations"]}
        loose = [f"{e['id']} ({e['name']})" for e in query["entities"] if e["id"] not in linked]
        if loose:
            warnings.append(
                "entities " + ", ".join(loose) + " are not part of any relation. If the user "
                "related them to something, add that relation."
            )
    return warnings


def build_query(area, entities, relations) -> dict:
    """Validate a complete query given as plain data (used by new_query and manual edits).

    Entities may carry their own ids (any numbering); they are renumbered to
    0..n-1 in list order and relations are remapped accordingly.
    """
    if not isinstance(entities, list) or not entities:
        raise QueryError("a query needs at least one entity")
    relations = relations or []
    if not isinstance(relations, list):
        raise QueryError("relations must be a list")

    given_ids = [e.get("id") if isinstance(e, dict) else None for e in entities]
    use_given = all(isinstance(i, int) for i in given_ids) and len(set(given_ids)) == len(given_ids)
    id_map = {gid: pos for pos, gid in enumerate(given_ids)} if use_given else {}

    query = {
        "area": normalize_area(area if area is not None else {"type": "bbox"}),
        "entities": [normalize_entity(e, i) for i, e in enumerate(entities)],
        "relations": [],
    }
    ids = set(range(len(entities)))
    for raw in relations:
        if isinstance(raw, dict) and id_map:
            raw = dict(raw)
            for key in ("source", "target"):
                if raw.get(key) in id_map:
                    raw[key] = id_map[raw[key]]
                elif raw.get(key) is not None:
                    raise QueryError(f"relation {key} {raw[key]} does not match any entity id")
        relation = normalize_relation(raw, ids)
        check_new_relation(query, relation)
        query["relations"].append(relation)
    fill_cluster_distances(query)
    check_tops(query)
    return query


# --------------------------------------------------------------------------- #
# YAML
# --------------------------------------------------------------------------- #

_ENTITY_KEY_ORDER = ("id", "name", "alternatives", "type", "minPoints", "maxDistance", "size", "top", "properties")
_RELATION_KEY_ORDER = ("source", "target", "type", "value", "direction", "min_value", "negate", "min_count",
                       "max_count") + (
    ("spatial_term",) if INCLUDE_SPATIAL_TERM else ())


def to_export(query: dict) -> dict:
    """Ordered copy in the gold-standard layout (no empty relations list). The spatial term
    stays internal unless SPOT_INCLUDE_SPATIAL_TERM is set; the distance is always exported."""
    out = {"area": dict(query["area"]), "entities": []}
    for entity in query["entities"]:
        out["entities"].append({k: copy.deepcopy(entity[k]) for k in _ENTITY_KEY_ORDER if k in entity})
    if query["relations"]:
        out["relations"] = [
            {k: rel[k] for k in _RELATION_KEY_ORDER if k in rel} for rel in query["relations"]
        ]
    return out


def to_yaml(query: dict) -> str:
    if not query["entities"] and query["area"]["type"] == "bbox":
        return "# No query yet. Describe what you are looking for in the chat.\n"
    return yaml.safe_dump(
        to_export(query), sort_keys=False, allow_unicode=True, default_flow_style=False, width=1000
    )


def from_yaml(text: str) -> dict:
    """Parse and validate YAML typed by the user (or taken from the gold standard)."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise QueryError(f"this is not valid YAML: {exc}") from None
    if data is None:
        return empty_query()
    if not isinstance(data, dict):
        raise QueryError("the YAML must be a mapping with area, entities and relations")
    if not data.get("entities"):
        if data.get("relations"):
            raise QueryError("relations need entities")
        return {"area": normalize_area(data.get("area") or {}), "entities": [], "relations": []}
    relations = [
        {k: v for k, v in r.items() if k != "id"} for r in (data.get("relations") or [])
        if isinstance(r, dict)
    ]
    return build_query(data.get("area"), data.get("entities") or [], relations)
