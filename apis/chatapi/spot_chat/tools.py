"""Tools the LLM can call to build and edit the query.

Each tool is a plain function `fn(query, **args) -> message` that edits a
*copy* of the query in place. `execute_tool` takes care of copying, argument
checking and error handling, so a failed call never leaves a half-edited
query behind.
"""

from __future__ import annotations

import copy
import inspect
import json
import re
from dataclasses import dataclass, field
from typing import Callable

from .query import (
    PARTS,
    QueryError,
    TOP_BY,
    build_query,
    check_tops,
    check_new_relation,
    fill_cluster_distances,
    find_relation,
    get_entity,
    merge_properties,
    describe_area,
    normalize_area,
    normalize_entity,
    normalize_property,
    normalize_relation,
    renumber,
    to_yaml,
    warnings_for,
)
from .descriptors import first_candidate_rename, get_descriptors, norm, notes_for
from .policy import LIMITS, model_limits, REFUSAL_CATEGORIES, Refusal, code_limits, limitation, refusal_for
from .schema import OPERATORS, UNITS, as_written

# --------------------------------------------------------------------------- #
# Shared JSON schemas
# --------------------------------------------------------------------------- #

AREA_SCHEMA = {
    "type": "object",
    "description": "Where to search.",
    "properties": {
        "type": {
            "type": "string", "enum": ["bbox", "area", "circle", "along", "areas"],
            "description": (
                "'area' if the user names a place, otherwise 'bbox' (the visible map). Only for these "
                "three, when the search area itself is drawn around something: 'circle' = everything within "
                "a distance of an address or coordinates, or around a town ('within 2 km of Hauptstr. 5, "
                "Bonn', 'within 500 m of 50.73, 7.10', 'within 10 km around Siegburg'); 'along' = "
                "everything within a distance along a named road, river or railway line that is the only "
                "place named ('within 300 m of the Ahr', 'along the A3, at most 1 km from it'); 'areas' = "
                "two or more places named for the same search ('in Bonn and Siegburg'). An object or a "
                "landmark the user relates objects to stays an entity with a distance relation ('cafes "
                "within 200 m of a pharmacy', 'bars 1 km from the cathedral in Cologne', 'within 300 m of "
                "each other'), and so does a river or road in a named place ('cafes by the Rhine in Bonn')."),
        },
        "value": {
            "type": "string",
            "description": "For 'area': the place name as the user wrote it, e.g. 'Trento, Italy'. For "
                           "'circle': the address, coordinates or town as written. For 'along': the "
                           "road, river or line as written. Keep non-Latin scripts as they are.",
        },
        "radius": {
            "type": "string",
            "description": "Only for 'circle' and 'along': the distance the user gave, with its unit, "
                           "e.g. '2 km'.",
        },
        "values": {
            "type": "array", "items": {"type": "string"},
            "description": "Only for 'areas': each place name as written, e.g. ['Bonn', 'Siegburg'].",
        },
    },
    "required": ["type"],
    "additionalProperties": False,
}

PROPERTY_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {
            "type": "string",
            "description": "Feature in the user's words, e.g. 'outdoor seating', 'name', 'brand', "
                           "'height', 'roof colour', 'cuisine'. Never an OpenStreetMap key.",
        },
        "operator": {
            "type": "string", "enum": list(OPERATORS),
            "description": "Only together with a value. '~' for name, brand, house number, street "
                           "name; '<' or '>' for less/more than; '=' for everything else.",
        },
        "value": {
            "type": "string",
            "description": "Only if the feature has a value, e.g. 'red', 'glass', '20 m', 'Aral'. "
                           "Leave out for plain features like 'outdoor seating'. For a name, brand or "
                           "street name that the user says starts with / ends with some letters, write "
                           "them with one '*' at that end ('Lo*' starts with Lo, '*bahnhof' ends with "
                           "bahnhof); otherwise only the letters, no '*'. A name is also read in the "
                           "object's other names and languages, and 'ae'/'ä', 'oe'/'ö', 'ue'/'ü', "
                           "'ss'/'ß' are the same: give it as the user wrote it.",
        },
    },
    "required": ["name"],
    "additionalProperties": False,
}


def _entity_schema(with_id: bool) -> dict:
    props = {
        "name": {
            "type": "string",
            "description": "The object in singular, in the user's words (typos fixed), e.g. 'bar', "
                           "'train station'. For a bare brand without object type: "
                           "'brand:<Brand>', e.g. 'brand:Lidl'.",
        },
        "alternatives": {
            "type": "array", "items": {"type": "string"},
            "description": "Other object kinds that count as the same entity ('a cafe or a bar': name "
                           "'cafe', alternatives ['bar']).",
        },
        "type": {
            "type": "string", "enum": ["nwr", "cluster"],
            "description": "'nwr' for one object; 'cluster' when the user asks for a number "
                           "(2 or more) of this object close together.",
        },
        "minPoints": {"type": "integer", "description": "Cluster only: how many (>= 2)."},
        "maxDistance": {
            "type": "string",
            "description": f"Cluster only: max distance between them, number + unit "
                           f"({', '.join(UNITS)}), e.g. '300 m'.",
        },
        "properties": {"type": "array", "items": PROPERTY_SCHEMA},
    }
    required = ["name", "type"]
    if with_id:
        props = {"id": {"type": "integer", "description": "0, 1, 2, ... in list order."}, **props}
        required = ["id", *required]
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


RELATION_SCHEMA = {
    "type": "object",
    "properties": {
        "source": {"type": "integer", "description": "Entity id. For 'contains': the container."},
        "target": {"type": "integer", "description": "Entity id. For 'contains': the contained object."},
        "type": {"type": "string", "enum": ["distance", "contains", "intersects"]},
        "value": {
            "type": "string",
            "description": f"Distance only: number + unit ({', '.join(UNITS)}), e.g. '400 m'. "
                           "Omit for 'contains' and 'intersects'.",
        },
        "spatial_term": {
            "type": "string",
            "description": "Distance only, and only if the user used a vague phrase instead of a "
                           "number: the phrase, e.g. 'next to', 'near', 'close to'.",
        },
    },
    "required": ["source", "target", "type"],
    "additionalProperties": False,
}

PAIR_SCHEMA = {
    "type": "object",
    "properties": {"source": {"type": "integer"}, "target": {"type": "integer"}},
    "required": ["source", "target"],
    "additionalProperties": False,
}


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #

@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    fn: Callable

    def spec(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": self.parameters,
        }}


TOOLS: dict[str, Tool] = {}


def tool(description: str, properties: dict, required: list[str] | None = None):
    def register(fn):
        TOOLS[fn.__name__] = Tool(
            name=fn.__name__,
            description=description,
            parameters={
                "type": "object",
                "properties": properties,
                "required": required if required is not None else list(properties),
                "additionalProperties": False,
            },
            fn=fn,
        )
        return fn
    return register


# The finer terms. Their fields are in the tools' schemas only for a message that has such
# wording (`prompts.terms_wanted`), so every other message sees exactly the tools it saw before (an earlier
# lesson: a longer schema in every call moves the model's other choices).
_RELATION_EXTRAS = {
    "direction": {"type": "string", "enum": ["north", "northeast", "east", "southeast", "south", "southwest",
                                             "west", "northwest"],
                  "description": "Distance only: the source lies in this compass direction of the target "
                                 "('a pharmacy north of a church'); a table term like 'north of' sets it."},
    "min_value": {"type": "string", "description": "Distance only: at least this far apart, e.g. '500 m'; "
                                                   "'value' is then the other end ('between 200 and 500 m')."},
    "negate": {"type": "boolean", "description": "No object of the target is in this relation to the source: "
                                                 "'a hotel with no nightclub nearby' (source = hotel, target = "
                                                 "nightclub)."},
    "min_count": {"type": "integer", "description": "The source needs at least this many objects of the target "
                                                    "in this relation."},
    "max_count": {"type": "integer", "description": "The source may have at most this many (0 = none)."},
}
_ENTITY_EXTRAS = {
    "size": {"type": "object", "description": "Size of the object itself: 'bigger than 1 ha' = min_area '1 ha' "
                                              "(polygons), 'longer than 2 km' = min_length '2 km' (lines).",
             "properties": {key: {"type": "string"} for key in ("min_area", "max_area", "min_length", "max_length")},
             "additionalProperties": False},
    "top": {"type": "object", "description": "Only the n biggest, longest or nearest of this kind: 'the 3 biggest "
                                             "parks', 'the nearest pharmacy to the station' (by distance, to = id "
                                             "of that entity; asc = smallest or nearest).",
            "properties": {"n": {"type": "integer"}, "by": {"type": "string", "enum": list(TOP_BY)},
                           "order": {"type": "string", "enum": ["asc", "desc"]}, "to": {"type": "integer"}},
            "required": ["n", "by"], "additionalProperties": False},
}
_AREA_EXTRAS = {
    "part": {"type": "string", "enum": list(PARTS),
             "description": "Only for 'area': a part of the named place ('hotels in the north of Hamburg': "
                            "value 'Hamburg', part 'north'; the middle: 'center')."},
}


def _extend(node):
    """Add the extras to each schema object recognised by its property names: a relation, an
    entity (a new one, or update_entity's arguments) and the area. Works in place.
    """
    if isinstance(node, dict):
        props = node.get("properties") if node.get("type") == "object" else None
        if isinstance(props, dict):
            if {"source", "target", "type", "spatial_term"} <= props.keys():
                props.update(copy.deepcopy(_RELATION_EXTRAS))
            if "alternatives" in props or ("entity_id" in props and "minPoints" in props):
                props.update(copy.deepcopy(_ENTITY_EXTRAS))
            if "areas" in ((props.get("type") or {}).get("enum") or []):
                props.update(copy.deepcopy(_AREA_EXTRAS))
        for value in node.values():
            _extend(value)
    elif isinstance(node, list):
        for value in node:
            _extend(value)


def tool_specs(extended: bool = False, alternatives: bool = False) -> list[dict]:
    """The tools' specs; `extended` adds the fields of the finer terms (a part of an area, a compass direction, none
    or so many within, a size, the biggest or nearest n); `alternatives` adds the other kinds of "A or B" to
    update_entity (a follow-up that changes an entity into "a cafe or a bar")."""
    specs = [t.spec() for t in TOOLS.values()]
    if extended or alternatives:
        specs = copy.deepcopy(specs)
    if extended:
        _extend(specs)
    if alternatives:
        for spec in specs:
            if spec["function"]["name"] == "update_entity":
                spec["function"]["parameters"]["properties"]["alternatives"] = {
                    "type": "array", "items": {"type": "string"},
                    "description": "Other object kinds that count as the same entity ('make it cafes or bars': name "
                                   "'cafe', alternatives ['bar']); [] takes them away."}
    return specs


# --------------------------------------------------------------------------- #
# Tools
# --------------------------------------------------------------------------- #

@tool(
    "Start a NEW search from one description. Replaces the whole current query. Pass the "
    "complete query at once: area, all entities, all relations.",
    {
        "area": AREA_SCHEMA,
        "entities": {"type": "array", "items": _entity_schema(with_id=True), "minItems": 1},
        "relations": {
            "type": "array", "items": RELATION_SCHEMA,
            "description": "Relations stated in the description. Empty list if none.",
        },
    },
    required=["area", "entities", "relations"],
)
def new_query(query, area, entities, relations=None):
    fresh = build_query(area, entities, relations)
    query.clear()
    query.update(fresh)
    # Say so when a cluster got its distance from the tool, or the model tries to "fix" it.
    defaulted = [f"cluster {e['id']} ({e['name']}) got maxDistance {e['maxDistance']}"
                 for raw, e in zip(entities, fresh["entities"])
                 if e["type"] == "cluster" and not (isinstance(raw, dict) and raw.get("maxDistance"))]
    note = (f" Note: {'; '.join(defaulted)}. That is the right value when the user gives none: "
            "leave it as it is." if defaulted else "")
    return (f"Started a new query with {len(fresh['entities'])} entities and "
            f"{len(fresh['relations'])} relations.{note}")


@tool(
    "Change where to search: a named place (type 'area' + value), the visible map ('bbox'), a circle "
    "around a point or a band along a line ('circle' / 'along' + value + radius), or several places "
    "('areas' + values).",
    {key: AREA_SCHEMA["properties"][key] for key in ("type", "value", "radius", "values")},
    required=["type"],
)
def set_area(query, type, value=None, radius=None, values=None, part=None):
    query["area"] = normalize_area({"type": type, "value": value, "radius": radius, "values": values, "part": part})
    return f"Area set to {describe_area(query['area']) or 'the visible map (bbox)'}."


@tool(
    "Add entities to the current query. They get the next free ids, in list order "
    "(if the query has entities 0 and 1, the first new one is 2).",
    {"entities": {"type": "array", "items": _entity_schema(with_id=False), "minItems": 1}},
)
def add_entities(query, entities):
    start = len(query["entities"])
    new = [normalize_entity(e, start + i) for i, e in enumerate(entities)]
    query["entities"].extend(new)
    check_tops(query)
    notes = fill_cluster_distances(query)
    added = ", ".join(f"{e['id']} ({e['name']})" for e in new)
    return f"Added entities {added}." + (f" Note: {'; '.join(notes)}." if notes else "")


@tool(
    "Change the name or type of an entity, or turn it into a cluster / back into a single object.",
    {
        "entity_id": {"type": "integer"},
        "name": {"type": "string", "description": "New name, singular."},
        "type": {"type": "string", "enum": ["nwr", "cluster"]},
        "minPoints": {"type": "integer", "description": "Cluster only: how many (>= 2)."},
        "maxDistance": {"type": "string", "description": "Cluster only, e.g. '300 m'."},
    },
    required=["entity_id"],
)
def update_entity(query, entity_id, name=None, type=None, minPoints=None, maxDistance=None, size=None, top=None,
                  alternatives=None):
    entity = get_entity(query, entity_id)
    raw = {**entity}
    kept = ""
    first = first_candidate_rename(entity["name"], name) if name is not None else None
    if first:
        # the user's word stays: SPOT searches for the first candidate already
        kept = (f" Kept the name '{entity['name']}': it is the user's word, and SPOT already searches for "
                f"'{first}' for it, so renaming it to '{first}' changes nothing.")
        name = None
    if name is not None:
        raw["name"] = name
    if type is not None:
        raw["type"] = type
    elif minPoints is not None:
        raw["type"] = "cluster"
    if minPoints is not None:
        raw["minPoints"] = minPoints
    if maxDistance is not None:
        raw["maxDistance"] = maxDistance
    if size is not None:
        raw["size"] = size
    if top is not None:
        raw["top"] = top
    if alternatives is not None:
        raw["alternatives"] = alternatives          # [] takes them away
    updated = normalize_entity(raw, entity_id)
    entity.clear()
    entity.update(updated)
    check_tops(query)
    fill_cluster_distances(query)
    if kept and type is None and minPoints is None and maxDistance is None and size is None and top is None \
            and alternatives is None:
        return kept.strip()
    return f"Updated entity {entity_id}." + kept


@tool(
    "Remove entities and all their relations. Remaining entities are renumbered 0..n-1.",
    {"entity_ids": {"type": "array", "items": {"type": "integer"}, "minItems": 1}},
)
def remove_entities(query, entity_ids):
    for eid in entity_ids:
        get_entity(query, eid)                      # raises if unknown
    doomed = set(entity_ids)
    query["entities"] = [e for e in query["entities"] if e["id"] not in doomed]
    query["relations"] = [
        r for r in query["relations"] if r["source"] not in doomed and r["target"] not in doomed
    ]
    for entity in query["entities"]:
        if entity.get("top", {}).get("to") in doomed:
            entity.pop("top")                  # the nearest to an entity that is gone
    mapping = renumber(query)
    msg = f"Removed entities {', '.join(map(str, sorted(doomed)))} and their relations."
    if mapping:
        msg += " Renumbered: " + ", ".join(f"{old} -> {new}" for old, new in mapping.items()) + "."
    return msg


@tool(
    "Add properties to an entity. A property with the same name is replaced.",
    {"entity_id": {"type": "integer"}, "properties": {"type": "array", "items": PROPERTY_SCHEMA, "minItems": 1}},
)
def add_properties(query, entity_id, properties):
    entity = get_entity(query, entity_id)
    new = [normalize_property(p) for p in properties]
    entity["properties"] = merge_properties(entity.get("properties", []), new)
    return f"Entity {entity_id} now has properties: {', '.join(p['name'] for p in entity['properties'])}."


@tool(
    "Change one property of an entity (its name, operator or value).",
    {
        "entity_id": {"type": "integer"},
        "property_name": {"type": "string", "description": "Current name of the property."},
        "new_name": {"type": "string"},
        "operator": PROPERTY_SCHEMA["properties"]["operator"],
        "value": {"type": "string", "description": "New value. Empty string removes the value."},
    },
    required=["entity_id", "property_name"],
)
def update_property(query, entity_id, property_name, new_name=None, operator=None, value=None):
    entity = get_entity(query, entity_id)
    props = entity.get("properties", [])
    matches = [p for p in props if p["name"].lower() == property_name.lower()]
    if len(matches) > 1:                  # a lower and an upper bound: the operator says which
        matches = [p for p in matches if p.get("operator") == operator] if operator else []
        if len(matches) != 1:
            raise QueryError(f"entity {entity_id} has two '{property_name}' conditions ("
                             + ", ".join(f"{p['operator']} {p['value']}" for p in props
                                         if p["name"].lower() == property_name.lower())
                             + "); give the operator of the one to change")
    match = matches[0] if matches else None
    if match is None:
        names = ", ".join(p["name"] for p in props) or "none"
        raise QueryError(f"entity {entity_id} has no property '{property_name}' (it has: {names})")
    raw = {**match}
    if new_name is not None:
        raw["name"] = new_name
    if value is not None:
        raw["value"] = value
        if value == "":
            raw.pop("operator", None)
    if operator is not None:
        raw["operator"] = operator
    updated = normalize_property(raw)
    entity["properties"] = merge_properties([], [updated if p is match else p for p in props])
    return f"Updated property '{property_name}' of entity {entity_id}."


@tool(
    "Remove properties from an entity by name.",
    {"entity_id": {"type": "integer"}, "property_names": {"type": "array", "items": {"type": "string"}, "minItems": 1}},
)
def remove_properties(query, entity_id, property_names):
    entity = get_entity(query, entity_id)
    doomed = {n.lower() for n in property_names}
    before = entity.get("properties", [])
    missing = doomed - {p["name"].lower() for p in before}
    if missing:
        raise QueryError(f"entity {entity_id} has no property {', '.join(sorted(missing))}")
    kept = [p for p in before if p["name"].lower() not in doomed]
    if kept:
        entity["properties"] = kept
    else:
        entity.pop("properties", None)
    return f"Removed {', '.join(property_names)} from entity {entity_id}."


@tool(
    "Add relations between existing entities. Only one relation per pair of entities.",
    {"relations": {"type": "array", "items": RELATION_SCHEMA, "minItems": 1}},
)
def add_relations(query, relations):
    ids = {e["id"] for e in query["entities"]}
    for raw in relations:
        relation = normalize_relation(raw, ids)
        check_new_relation(query, relation)
        query["relations"].append(relation)
    fill_cluster_distances(query)
    return f"Added {len(relations)} relation(s)."


@tool(
    "Change the relation between two entities (found in either direction). Giving a value "
    "without spatial_term removes the old spatial term; giving a spatial_term without value "
    "uses its default distance.",
    {
        "source": {"type": "integer"},
        "target": {"type": "integer"},
        "type": RELATION_SCHEMA["properties"]["type"],
        "value": RELATION_SCHEMA["properties"]["value"],
        "spatial_term": RELATION_SCHEMA["properties"]["spatial_term"],
        "reverse": {"type": "boolean", "description": "Swap source and target, e.g. to fix who contains whom."},
    },
    required=["source", "target"],
)
def update_relation(query, source, target, type=None, value=None, spatial_term=None, reverse=False,
                    direction=None, min_value=None, negate=None, min_count=None, max_count=None):
    index = find_relation(query, source, target)
    raw = dict(query["relations"][index])
    if type is not None:
        raw["type"] = type
    if value is not None or spatial_term is not None:
        raw.pop("value", None)
        raw.pop("spatial_term", None)
        if value:
            raw["value"] = value
        if spatial_term:
            raw["spatial_term"] = spatial_term
    for key, given in (("direction", direction), ("min_value", min_value), ("negate", negate),
                       ("min_count", min_count), ("max_count", max_count)):
        if given is not None:
            raw[key] = given
    if raw.get("type") == "distance" and not raw.get("value") and not raw.get("spatial_term"):
        raise QueryError("a distance relation needs a value or a spatial_term")
    if reverse:
        raw["source"], raw["target"] = raw["target"], raw["source"]
    query["relations"][index] = normalize_relation(raw, {e["id"] for e in query["entities"]})
    return f"Updated the relation between {source} and {target}."


@tool(
    "Remove relations, each given by the two entity ids it connects (either direction).",
    {"relations": {"type": "array", "items": PAIR_SCHEMA, "minItems": 1}},
)
def remove_relations(query, relations):
    indices = {find_relation(query, int(p["source"]), int(p["target"])) for p in relations}
    touched = {query["relations"][i][end] for i in indices for end in ("source", "target")}
    query["relations"] = [r for i, r in enumerate(query["relations"]) if i not in indices]
    return f"Removed {len(indices)} relation(s)." + _unlinked_note(query, touched)


def _unlinked_note(query, touched) -> str:
    """When no relation is left ("bars 100 m from a park" -> "drop
    the distance"), the objects stay and the model is told that each is now searched on its own. While other
    relations remain, the agent removes the object the removal left linked to nothing (`loose_entities`)."""
    linked = {r[end] for r in query["relations"] for end in ("source", "target")}
    loose = [e for e in query["entities"] if e["id"] in touched and e["id"] not in linked]
    if not loose or query["relations"] or len(query["entities"]) < 2:
        return ""
    names = ", ".join(f"{e['name']} (id {e['id']})" for e in loose)
    return (f" Note: {names} is now linked to no other object, so each is searched on its own anywhere in the area. "
            "If the user wanted the objects gone with the condition, remove them with remove_entities.")


def _signature(entity: dict) -> str:
    """An entity without its id: it is found again after the ids were renumbered."""
    return json.dumps({k: v for k, v in entity.items() if k != "id"}, sort_keys=True, ensure_ascii=False)


def loose_entities(before: dict, after: dict) -> list[int]:
    """The ids of objects that were linked before a round of tool calls that removed a relation and
    are linked to nothing after it, while the query still has relations. "Remove the second condition" removed the
    distance and left its object, which was then searched on its own anywhere in the area (the model, told so,
    still left it): a condition is the relation with its object."""
    if not after.get("relations"):
        return []
    was_linked = {_signature(e) for e in before.get("entities", [])
                  if any(e["id"] in (r["source"], r["target"]) for r in before.get("relations", []))}
    linked = {r[end] for r in after["relations"] for end in ("source", "target")}
    return [e["id"] for e in after.get("entities", []) if e["id"] not in linked and _signature(e) in was_linked]


# --------------------------------------------------------------------------- #
# Tools that do not edit the query: declining, and reporting what was left out
# --------------------------------------------------------------------------- #

@dataclass
class Outcome:
    """What a tool returns when it has more to say than a message."""
    message: str
    refusal: Refusal | None = None
    limitations: list[dict] = field(default_factory=list)


@tool(
    "Decline the user's message instead of building or editing the query. Call it alone, "
    "without any other tool. The chat ends the turn with a fixed reply.",
    {
        "category": {"type": "string", "enum": list(REFUSAL_CATEGORIES)},
        "reply": {
            "type": "string",
            "description": "Only for 'off_topic': one short sentence in the user's language saying "
                           "that you only build map searches. Ignored for all other categories.",
        },
    },
    required=["category"],
)
def decline(query, category, reply=None):
    try:
        refusal = refusal_for(category, reply)
    except ValueError as exc:
        raise QueryError(str(exc)) from None
    return Outcome(f"Declined ({refusal.category}).", refusal=refusal)


# Reports that are not limits: a plain adjective ("a big park", "tall bridges", "nice cafes")
# is simply left out, and "near me" / "around here" is the visible map. A ranking needs a word
# that ranks (nearest, biggest, most, top).
_RANKING_RE = re.compile(r"\b(?:\w+est|most|least|fewest|best|worst|top|first|rank\w*)\b", re.IGNORECASE)
_PLAIN_WORDS = {"tall", "high", "big", "large", "huge", "small", "little", "tiny", "low", "nice",
                "good", "great", "pretty", "lovely", "beautiful", "cool"}
_HERE_RE = re.compile(r"^(?:(?:near|around|close to|next to)\s+(?:me|here|us)|nearby|close by|"
                      r"around here|in (?:my|this) area)$")


def _not_a_limit(item: dict) -> bool:
    detail = " ".join(str(item.get("detail") or "").lower().replace("\u2019", "'").split())
    detail = re.sub(r"^(?:a|an|the|some|very|really|quite)\s+", "", detail.strip(" .,;:!?\"'()"))
    if not detail:
        return False
    if item["category"] == "superlative":
        return not _RANKING_RE.search(detail)
    if item["category"] == "area_position":
        return bool(_HERE_RE.match(detail))
    if item["category"] in ("appearance", "unsupported_attribute"):
        words = detail.split()
        return bool(_HERE_RE.match(detail)) or (len(words) <= 2 and all(w in _PLAIN_WORDS for w in words))
    return False


@tool(
    "Record the parts of the user's request that the query cannot express and that you left "
    "out or approximated. Call it in the same reply as the tools that build the rest.",
    {"items": {
        "type": "array", "minItems": 1,
        "items": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "enum": model_limits()},
                "detail": {
                    "type": "string",
                    "description": "The user's words for that part, e.g. 'at least 500 m from', "
                                   "'at least 500 m from', 'the nearest'.",
                },
            },
            "required": ["category", "detail"],
            "additionalProperties": False,
        },
    }},
)
def report_limitations(query, items):
    try:
        found = [limitation(item.get("category"), item.get("detail")) for item in items]
    except ValueError as exc:
        raise QueryError(str(exc)) from None
    plain = [item for item in found if _not_a_limit(item)]
    found = [item for item in found if item not in plain]
    if not found:
        words = ", ".join(f"\"{item['detail']}\"" for item in plain)
        return Outcome(f"Nothing recorded: {words} is not a limit (a plain adjective is left out, and "
                       "\"near me\" is the visible map). Do not mention a limit.")
    told = "; ".join(f"\"{item['detail']}\": {item['message']}" for item in found)
    return Outcome(f"Recorded. Tell the user in your reply: {told}", limitations=found)


# --------------------------------------------------------------------------- #
# Execution
# --------------------------------------------------------------------------- #

@dataclass
class ToolResult:
    name: str
    arguments: dict
    ok: bool
    message: str
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)    # unknown descriptors, with suggestions
    refusal: Refusal | None = None                    # set by a successful decline
    limitations: list[dict] = field(default_factory=list)   # parts the query cannot express

    def for_model(self, query: dict) -> str:
        """Tool message sent back to the LLM: outcome, warnings, notes and the current query."""
        lines = [("OK: " if self.ok else "ERROR (nothing was changed): ") + self.message]
        lines += [f"Warning: {w}" for w in self.warnings]
        lines += [f"Note: {n}" for n in self.notes]
        if self.name != "report_limitations":           # its message already says this
            lines += [f"Limit: \"{item['detail'] or item['category']}\": {item['message']} "
                      "Tell the user." for item in self.limitations]
        lines += ["", "Current query:", to_yaml(query).rstrip()]
        return "\n".join(lines)


def parse_arguments(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if raw is None or not str(raw).strip():
        return {}
    args = json.loads(raw)
    if not isinstance(args, dict):
        raise ValueError("tool arguments must be a JSON object")
    # Some models double-encode nested lists/objects as strings.
    for key, value in args.items():
        if isinstance(value, str) and value.strip()[:1] in "[{":
            try:
                args[key] = json.loads(value)
            except json.JSONDecodeError:
                pass
    return args


def execute_tool(query: dict, name: str, raw_arguments, message: str | None = None) -> tuple[dict, ToolResult]:
    """Run one tool call. Returns the (possibly) new query and a result for the model/UI.
    `message` is the user's message of this turn, used to check names against it."""
    try:
        arguments = parse_arguments(raw_arguments)
    except (ValueError, json.JSONDecodeError) as exc:
        return query, ToolResult(name, {}, False, f"arguments are not valid JSON ({exc}). Try again.")

    selected = TOOLS.get(name)
    if selected is None:
        return query, ToolResult(name, arguments, False, f"unknown tool '{name}'. Available: {', '.join(TOOLS)}.")

    try:
        inspect.signature(selected.fn).bind(None, **arguments)
    except TypeError:
        expected = ", ".join(selected.parameters["properties"])
        return query, ToolResult(
            name, arguments, False,
            f"wrong arguments {sorted(arguments)}; {name} takes: {expected} "
            f"(required: {', '.join(selected.parameters['required'])}).",
        )

    if name == "report_limitations" and message:
        mistake = not_a_limit(arguments.get("items"), message)
        if mistake:
            return query, ToolResult(name, arguments, False, mistake)

    working = copy.deepcopy(query)
    try:
        outcome = selected.fn(working, **arguments)
    except QueryError as exc:
        return query, ToolResult(name, arguments, False, str(exc))
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        return query, ToolResult(name, arguments, False, f"could not apply {name}: {exc!r}")
    painted = vehicle_colours(working)
    if painted:
        return query, ToolResult(name, arguments, False, (
            f"{painted} is a vehicle, and the colour of a vehicle is not map data. Leave the colour "
            "out (search where it runs, e.g. tram tracks or a tram stop) and call "
            "report_limitations with unsupported_attribute for the colour."))
    unknown = unknown_properties(query, working)
    if unknown:
        return query, ToolResult(name, arguments, False, unknown)
    vague = vague_entities(query, working)
    if vague:
        return query, ToolResult(name, arguments, False, vague)
    if not isinstance(outcome, Outcome):
        outcome = Outcome(outcome)
    if message:
        keep_user_units(working, message)
    return working, ToolResult(name, arguments, True, outcome.message, warnings_for(working),
                               new_notes(query, working, message), outcome.refusal,
                               outcome.limitations + code_limits(query, working))


_VEHICLE_RE = re.compile(r"^(?:old |historic |vintage )?(?:trams?|streetcars?|bus|buses|trains?|cars?|vans?|"
                         r"trucks?|lorr(?:y|ies)|taxis?|boats?|ships?)$", re.IGNORECASE)


def vehicle_colours(query: dict) -> str | None:
    """The name of an entity that is a vehicle and was given a colour ("a red tram")."""
    for entity in query.get("entities", []):
        if _VEHICLE_RE.match(str(entity.get("name", "")).strip()) and any(
                str(p.get("name", "")).lower() in ("colour", "color") for p in entity.get("properties", [])):
            return str(entity["name"])
    return None


# Words that name no object: an entity called so was looked up in the tag search, which answered "place"
# with its nearest bundle ("indian place": any amenity with cuisine=indian) and searched that.
_VAGUE_NAMES = frozenset({"place", "places", "spot", "spots", "location", "locations", "site", "sites", "point",
                          "points", "somewhere", "something", "anything", "thing", "things", "coordinate",
                          "coordinates", "address", "position", "area"})


def vague_entities(before: dict, after: dict) -> str | None:
    """Why a call is refused: it adds an entity whose name is a vague word ("place", "spot", "location"). Entities that
    were already there are left alone."""
    old = {(e["id"], str(e.get("name", "")).lower()) for e in before.get("entities", [])}
    for entity in after.get("entities", []):
        name = str(entity.get("name", "")).strip().lower()
        if name in _VAGUE_NAMES and (entity["id"], name) not in old:
            return (f"'{entity['name']}' (entity {entity['id']}) names no object, so SPOT cannot search for it. Use the "
                    "kind of object the user asked for. If the user only gave a location (coordinates, an address, a "
                    "place) with nothing to find there, build no query: the map shows the location by itself; ask "
                    "what to look for there.")
    return None


def unknown_properties(before: dict, after: dict) -> str | None:
    """Why a call is refused: it adds a property that is not in SPOT's property table. The
    frontend looks every property name up in SPOT's tag search, which answers such a name with
    the nearest object or nothing, so the search would filter by the wrong tags or fail after
    the chat has answered (RM pkg5). Properties that were already there are left alone."""
    descriptors = get_descriptors()
    if descriptors is None:
        return None
    old = {(e["id"], p["name"].lower()) for e in before.get("entities", []) for p in e.get("properties", [])}
    for entity in after.get("entities", []):
        for prop in entity.get("properties", []):
            name = prop["name"]
            if (entity["id"], name.lower()) in old or descriptors.property(name) is not None:
                continue
            close = descriptors.suggest_properties(name)
            hint = (f" SPOT's closest properties: {', '.join(close)}; use one of them if it means the same "
                    "thing." if close else "")
            obj = (f" '{name}' is an object SPOT knows: add it as an entity with a contains or distance "
                   "relation." if descriptors.knows_entity(name) else "")
            return (f"'{name}' (entity {entity['id']}) is not a property SPOT can search.{hint}{obj} "
                    "Otherwise leave it out and report it with report_limitations (unsupported_attribute).")
    return None


def not_a_limit(items, message: str) -> str | None:
    """Why a report is wrong: the "unsupported detail" is an object or a property that SPOT
    knows and that the user wrote. Such a part belongs in the query, not in the limits."""
    descriptors = get_descriptors()
    if descriptors is None or not isinstance(items, list):
        return None
    found = descriptors.scan(message)
    objects = {norm(word): name for name, wrote in found.objects for word in (name, wrote)}
    properties = {norm(word): name for name, wrote in found.properties for word in (name, wrote)}
    for item in items:
        if not isinstance(item, dict) or item.get("category") != "unsupported_attribute":
            continue
        detail = norm(item.get("detail") or "")
        for article in ("a ", "an ", "the ", "with a ", "with an ", "with "):
            if detail.startswith(article):
                detail = detail[len(article):]
        if detail in objects:
            return (f"'{objects[detail]}' is an object SPOT can search for, not a limit. Add it as an "
                    "entity (add_entities) and connect it with a contains or distance relation "
                    "(add_relations). Report only the other items, if any.")
        if detail in properties:
            return (f"'{properties[detail]}' is a SPOT property, not a limit. Add it with "
                    "add_properties. Report only the other items, if any.")
    return None


def keep_user_units(query: dict, message: str) -> None:
    """Distances stay in the unit the user wrote ("0.5 km", not "500 m")."""
    for relation in query["relations"]:
        if relation.get("value"):
            relation["value"] = as_written(relation["value"], message)
    for entity in query["entities"]:
        if entity.get("maxDistance"):
            entity["maxDistance"] = as_written(entity["maxDistance"], message)


def new_notes(before: dict, after: dict, message: str | None = None) -> list[str]:
    """Descriptor notes caused by this call (not ones the model has already seen)."""
    seen = set(notes_for(before, message))
    return [note for note in notes_for(after, message) if note not in seen]
