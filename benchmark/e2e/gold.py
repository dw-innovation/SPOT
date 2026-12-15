"""The gold set: invented cases with a gold query, a gold IMR and gold OSM ids.

The source is `e2e/gold/cases.jsonl`, written by hand, one case per line:

    {"id": "g001", "category": "basic", "sentence": "pharmacies in Bonn",
     "query": {"area": {"type": "area", "value": "Bonn"},
               "entities": [{"id": 0, "type": "nwr", "name": "pharmacy"}]}}

- `query` is what the language model should produce, in the chat API's format (entities and
  properties by name, relations as edges; the NLP's YAML has the same fields). An entity may
  name its bundle with `"bundle": "<descriptor>"` when its name is not a descriptor of the
  bundle sheet itself.
- `expect: "limit"` (and no query) marks a request SPOT cannot answer today: the right answer
  is a clear statement of the limit and no search. `limit` says which.
- A dialogue has `turns` instead of `sentence`; its query is the state after the last turn.
- `bbox` stands in for the map view of a case whose area is the view.

`python -m e2e gold build` turns the source into:

- the gold IMR of every case: the query with each name replaced by the filters of its bundle
  in the tag index the stack serves (`LODESTAR_TAG_INDEX`), and colours by the values of the
  tag search's colour bundles, built the way the frontend's chatQueryToSpotQuery builds it;
- the reference SQL of every case (`e2e/gold/sql/<id>.sql`), written from the gold IMR by this
  module, not by the query API, with its own reading of each part (see `reference_sql`): so a
  query API bug shows as a difference instead of being copied into the gold;
- the gold ids per node and database (`e2e/gold/ids.<db>.jsonl`), each query run twice;
- the sets `e2e/cases/{dev,heldout,quick,dialogues}.jsonl` (70/30 per category, fixed seed;
  `quick` = 40 dev cases spread over the categories), from the split frozen per case id in
  `e2e/gold/split.jsonl`: a new case gets its split there without moving the others, and does
  not enter the quick set.

`python -m e2e gold check` validates every gold IMR at the query API, re-checks 3 sampled ids
per case against their tags and geometry, and runs the gold IMRs through the query API to list
where it disagrees with the reference.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import json
import math
import os
import random
import re
import subprocess
from collections import defaultdict
from pathlib import Path

from . import lengths, net
from .cases import CASES_DIR
from .config import E2E_DIR, Settings
from .geocode import GeocodeCache, parse_coordinates

GOLD_DIR = E2E_DIR / "gold"
SOURCE = GOLD_DIR / "cases.jsonl"
SQL_DIR = GOLD_DIR / "sql"
SPLIT_FILE = GOLD_DIR / "split.jsonl"   # the frozen dev/held-out split and quick set, per case id
DATABASES = ("osm_prod", "osm_full")
SEED = 4
DEV_SHARE = 0.7
CUT = 500          # the query API's MAX_NODES_PER_SET
QUICK_SIZE = 40
PG_CONTAINER = "spot-lodestar-db"
PG_PORT = "55433"

# Keys whose values are lengths: compared in metres, whatever unit the tag or the query uses.
LENGTH_KEYS = {"height", "width", "length", "min_height", "roof:height", "est_height", "ele"}
# Keys whose values are plain counts.
COUNT_KEYS = {"building:levels", "lanes", "lanes:forward", "lanes:backward", "capacity", "seats",
              "roof:levels", "levels"}
PLACEHOLDERS = ("***example***", "***numeric***")

# "open now" (CAP-c4) is this moment in the stack (compose.lodestar.yml: OPENING_HOURS_NOW), a Monday morning
OPENING_NOW = os.getenv("LODESTAR_OPENING_NOW", "2026-11-30T10:30:00")
DAY_NUMBER = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}
# the SQL function the query API reads the tag with; the reference SQL calls it too, and it is checked against
# the plain reading `open_at` below (and the API's own tests against another)
OPENING_SQL = Path(os.getenv("LODESTAR_ROOT", E2E_DIR.parent.parent)) / "kid2-spot-osm-query-api" / "app" / "sql" / "opening_hours.sql"



class GoldError(Exception):
    pass


# ---------------------------------------------------------------------------------------------
# Inputs: the tag index and the colour bundles


def load_index(path: Path) -> dict[str, list]:
    """Descriptor (lower case) -> the bundle's IMR filters, from the index file the stack serves."""
    index = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            index.setdefault(row["key"].strip().lower(), row["imr"])
    return index


def load_colours(path: Path) -> list[tuple[list[str], list[str]]]:
    """(descriptors, values) per colour bundle of the tag search's colour_bundles.csv."""
    bundles = []
    with path.open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            descriptors = [d.strip().lower() for d in row["Colour Descriptors"].split(",") if d.strip()]
            values = [v.strip() for v in row["Colour Values"].split(",") if v.strip()]
            bundles.append((descriptors, values))
    return bundles


def colour_values(colours, colour: str) -> list[str]:
    word = colour.strip().lower()
    for descriptors, values in colours:
        if word in descriptors:
            return values
    return [word]


# ---------------------------------------------------------------------------------------------
# Distances and numbers in the gold (clean forms only: "1.5 km", "1100 m", "500 ft")


def to_metres(text) -> float:
    """A gold distance or length in metres, by the query API's rules (e2e/lengths.py). The gold
    is written clean ("1.5 km"; the sentence may say "1,5 km"), so a comma is refused."""
    found = None if "," in str(text) else lengths.parse_length(text, allow_negative=True)
    if found is None:
        raise GoldError(f"not a clean distance: {text!r}")
    return found


def to_number(text) -> float:
    found = None if "," in str(text) else lengths.parse_number(text)
    if found is None:
        raise GoldError(f"not a clean number: {text!r}")
    return found


# ---------------------------------------------------------------------------------------------
# The gold IMR


def _leaves(block) -> list[dict]:
    if "key" in block:
        return [block]
    return [leaf for part in block.get("or") or block.get("and") or [] for leaf in _leaves(part)]


def bundle_filters(index, name: str) -> list:
    filters = index.get(name.strip().lower())
    if not filters:
        raise GoldError(f"no bundle with the descriptor '{name}' in the tag index")
    return copy.deepcopy(filters)


def property_filter(index, colours, prop: dict) -> dict:
    """One property as a filter, as the frontend's buildPropertyFilter does."""
    block = bundle_filters(index, prop.get("bundle") or prop["name"])[0]
    tags = [leaf for leaf in ("or" in block and block["or"] or "and" in block and block["and"] or [block])
            if "key" in leaf]
    if "operator" not in prop:
        return {"or": tags}
    operator, value = prop["operator"], str(prop.get("value", ""))
    if len(tags) == 1:
        return {**tags[0], "operator": operator, "value": value}
    values = colour_values(colours, value) if "colour" in tags[0]["key"] else [value]
    seen, leaves = set(), []
    for v in values:
        for tag in tags:
            if (tag["key"], v) not in seen:
                seen.add((tag["key"], v))
                leaves.append({**tag, "operator": operator, "value": v})
    return {"or": leaves}


def gold_imr(query: dict, index, colours) -> dict:
    nodes = []
    for entity in query["entities"]:
        filters = bundle_filters(index, entity.get("bundle") or entity["name"])
        if entity.get("alternatives"):
            # CAP-c12: "a cafe or a bar" is one node whose filters are one "or" of each name's filters
            def one(found):
                return found[0] if len(found) == 1 else {"and": found}
            filters = [{"or": [one(filters)] + [one(bundle_filters(index, name)) for name in entity["alternatives"]]}]
        if entity.get("properties"):
            filters = [{"and": [filters[0]] + [property_filter(index, colours, p) for p in entity["properties"]]}]
        elif not any("and" in f or "or" in f for f in filters):
            filters = [{"and": filters}]
        node = {"id": entity["id"], "type": entity.get("type", "nwr"), "name": entity.get("node_name") or entity["name"],
                "filters": filters}
        for key in ("size", "top"):             # CAP-c10, CAP-c13
            if entity.get(key):
                node[key] = entity[key]
        if node["type"] == "cluster":
            node["minPoints"] = entity["minPoints"]
            node["maxDistance"] = entity["maxDistance"]
        nodes.append(node)
    edges = []
    for relation in query.get("relations") or []:
        edge = {"source": relation["source"], "target": relation["target"], "type": relation["type"]}
        if relation["type"] == "distance":
            edge["value"] = relation["value"]
        for key in ("direction", "min_value", "negate", "min_count", "max_count"):    # CAP-c9, CAP-c11, CAP-c14
            if relation.get(key) not in (None, False):
                edge[key] = relation[key]
        edges.append(edge)
    return {"area": imr_area_of(query["area"]), "nodes": nodes, "edges": edges}


def imr_area_of(area: dict) -> dict:
    """The chat-format area as an imr.v2 area by name, as the frontend's chatAreaToSpotArea makes it:
    a place, a circle around a point, a band along a line, several places (CAP-c3), the map view."""
    if area["type"] == "area":
        return {"type": "area", "value": area["value"], **({"part": area["part"]} if area.get("part") else {})}
    if area["type"] in ("circle", "along"):
        return {"type": area["type"], "value": area["value"], "radius": area["radius"]}
    if area["type"] == "areas":
        return {"type": "areas", "areas": [{"type": "area", "value": v} for v in area["values"]]}
    return {"type": "bbox"}


# ---------------------------------------------------------------------------------------------
# The reference SQL


def _lit(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


# CAP-c5, read here on its own (not copied from the query API): a "~" value with a "*" at its end is
# "starts with", at its start "ends with"; the German spellings are one name; and a test on "name" reads the
# other name keys and every name:<language> of the object as well. Compared on the lower-case value as it is
# written (no marks removed), so the cases hold values where that agrees with the query API's cleaned test.
NAME_KEYS = ("name", "alt_name", "official_name", "short_name", "old_name", "int_name", "loc_name")
NAME_LANGUAGE_KEY = r"^name:[a-z]{2,3}([-_][A-Za-z0-9]+)?$"
# A name test with a digit in its value also reads the road and line numbers, as a whole item of a ";" list
# with spaces, hyphens and case ignored ("L124" is "L 124", "106" is not "1067"); the gold's own reading of it
REF_KEYS = ("ref", "int_ref", "nat_ref", "reg_ref", "official_ref")


def ref_token(value: str) -> str:
    """The text of a number as the name test compares it: lower case, letters and digits only."""
    return "".join(c for c in str(value).lower() if c.isalnum())


def ref_matches(mode: str, value: str, tags: dict) -> bool:
    token = ref_token(value.strip("*") if mode == "contains" else "")
    if mode != "contains" or not token or not any(c.isdigit() for c in token):
        return False
    return any(ref_token(item) == token for key in REF_KEYS if key in tags for item in str(tags[key]).split(";"))


def text_test(value: str) -> tuple[str, list[str]]:
    """(mode, the lower-case spellings) of a "~" value: contains, starts or ends."""
    text = str(value).strip()
    core = text.strip("*").strip()
    mode = "contains"
    if core and text != core:
        mode = {(True, False): "starts", (False, True): "ends"}.get((text.endswith("*"), text.startswith("*")), "contains")
    if not core:
        core = text
    core = core.lower()
    umlauts = core
    digraphs = core
    for umlaut, pair in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        umlauts = umlauts.replace(pair, umlaut)
        digraphs = digraphs.replace(umlaut, pair)
    return mode, list(dict.fromkeys([core, umlauts, digraphs]))


def text_matches(mode: str, spellings: list[str], tag: str) -> bool:
    tag = tag.lower()
    return any(
        (mode == "contains" and spelling in tag) or (mode == "starts" and tag.startswith(spelling))
        or (mode == "ends" and tag.endswith(spelling))
        for spelling in spellings)


def _text_sql(subject: str, mode: str, spellings: list[str]) -> str:
    parts = []
    for spelling in spellings:
        lit = _lit(spelling)
        parts.append({"contains": f"strpos({subject}, {lit}) > 0", "starts": f"starts_with({subject}, {lit})",
                      "ends": f"right({subject}, char_length({lit})) = {lit}"}[mode])
    return "(" + " OR ".join(parts) + ")"


def opening_need(value) -> tuple[int, int | None] | None:
    """(day 0-6, minute or None) of a need written as the chat writes it ("open now", "open sunday 14:30",
    "open 22:00"), else None (the value is a plain "=")."""
    text = str(value).strip().lower()
    if not (text == "now" or text.startswith("open ")) or text == "open 24/7":
        return None
    when = __import__("datetime").datetime.fromisoformat(OPENING_NOW)
    if text in ("now", "open now"):
        return when.weekday(), when.hour * 60 + when.minute
    day, minute = None, None
    for word in text.split()[1:]:
        if word in DAY_NUMBER:
            day = DAY_NUMBER[word]
        elif re.fullmatch(r"\d{1,2}:\d{2}", word):
            minute = int(word.split(":")[0]) * 60 + int(word.split(":")[1])
        else:
            raise GoldError(f"opening-hours need not understood: {value}")
    return (when.weekday() if day is None else day), minute


def open_at(text: str, day: int, minute: int | None) -> bool:
    """The usual subset of opening_hours, read in plain Python (a second reading, to check the SQL function):
    24/7; rules split at ';'; days (Mo-Fr, Sa,Su, PH skipped), times (08:00-12:00,14:00-18:00, past midnight),
    off; a later rule replaces an earlier one for its days; anything else is never open."""
    names = ["mo", "tu", "we", "th", "fr", "sa", "su"]
    text = text.strip().lower()
    if text == "24/7":
        return True
    today = yesterday = ""
    clock = r"[0-2]?\d:[0-5]\d"
    span = rf"{clock}\s*-\s*{clock}"
    d = r"(?:mo|tu|we|th|fr|sa|su|ph)"
    rule_re = re.compile(rf"^\s*({d}(?:\s*-\s*{d})?(?:\s*,\s*{d}(?:\s*-\s*{d})?)*)?\s*(off|closed|24/7|{span}(?:\s*,\s*{span})*)?\s*$")
    for rule in text.split(";"):
        if not rule.strip():
            continue
        m = rule_re.match(rule)
        if not m or not (m.group(1) or m.group(2)):
            return False
        days, times = set(), (m.group(2) or "").strip()
        if m.group(1):
            for item in m.group(1).replace(" ", "").split(","):
                if item == "ph":
                    continue
                first, _, last = item.partition("-")
                a = names.index(first)
                b = names.index(last) if last else a
                days |= set(range(a, b + 1)) if a <= b else set(range(a, 7)) | set(range(b + 1))
            if not days:
                continue
        else:
            days = set(range(7))
        times = "00:00-24:00" if times in ("", "24/7") else "" if times in ("off", "closed") else times
        if day in days:
            today = times
        if (day + 6) % 7 in days:
            yesterday = times
    def spans(value):
        for part in value.split(",") if value else []:
            (h1, m1), (h2, m2) = (tuple(int(x) for x in t.split(":")) for t in part.replace(" ", "").split("-"))
            yield h1 * 60 + m1, h2 * 60 + m2
    for start, end in spans(today):
        if start != end and (minute is None or (start < end and start <= minute < end) or (start > end and minute >= start)):
            return True
    return any(start > end and (minute is None or minute < end) for start, end in spans(yesterday))


def _leaf_sql(leaf: dict) -> str:
    key, operator, value = leaf["key"], leaf["operator"], leaf["value"]
    tag = f"(tags->>{_lit(key)})"
    if str(value).lower() == "***any***":           # any value of the key, in any case (QA20)
        return f"(tags ? {_lit(key)})"
    if value in PLACEHOLDERS:
        raise GoldError(f"placeholder left in a filter: {leaf}")
    if key == "opening_hours" and operator in ("=", "~") and opening_need(value) is not None:
        day, minute = opening_need(value)
        return f"({tag} IS NOT NULL AND spot_open_at({tag}, {day}, {'NULL' if minute is None else minute}) IS TRUE)"
    if key in LENGTH_KEYS and operator in ("<", ">", "="):
        number = to_metres(value)
        return f"(pg_temp.metres({tag}) {operator} {number!r})"
    if key in COUNT_KEYS and operator in ("<", ">", "="):
        return f"(pg_temp.num({tag}) {operator} {to_number(value)!r})"
    if operator in ("<", ">"):
        return f"(pg_temp.num({tag}) {operator} {to_number(value)!r})"
    if operator == "~":                              # part of the value, any case, any script
        mode, spellings = text_test(value)
        if key == "name":
            names = ", ".join(_lit(k) for k in NAME_KEYS)
            test = (f"EXISTS (SELECT 1 FROM jsonb_each_text(tags) AS e(k, v) WHERE (e.k IN ({names}) OR e.k ~ "
                    f"{_lit(NAME_LANGUAGE_KEY)}) AND {_text_sql('lower(e.v)', mode, spellings)})")
            token = ref_token(str(value).strip("*"))
            if mode == "contains" and token and any(c.isdigit() for c in token):
                refs = ", ".join(_lit(k) for k in REF_KEYS)
                test = (f"({test} OR EXISTS (SELECT 1 FROM jsonb_each_text(tags) AS r(k, v), "
                        f"regexp_split_to_table(r.v, ';') AS item(t) WHERE r.k IN ({refs}) AND "
                        f"lower(regexp_replace(item.t, '[^[:alnum:]]', '', 'g')) = {_lit(token)}))")
            return test
        return f"COALESCE({_text_sql(f'lower({tag})', mode, spellings)}, FALSE)"
    # "=": the value, or one of the values of a ";" list (QA20+NLP30), in any case
    return (f"(lower({tag}) = lower({_lit(value)}) OR lower({_lit(value)}) = ANY("
            f"regexp_split_to_array(lower({tag}), '\\s*;\\s*')))")


def filter_sql(block) -> str:
    if "and" in block:
        return "(" + " AND ".join(filter_sql(b) for b in block["and"]) + ")"
    if "or" in block:
        return "(" + " OR ".join(filter_sql(b) for b in block["or"]) + ")"
    return _leaf_sql(block)


FUNCTIONS = r"""
CREATE OR REPLACE FUNCTION pg_temp.numtext(t text) RETURNS float LANGUAGE sql IMMUTABLE AS $f$
  SELECT CASE WHEN t ~ '^[-−]' THEN -1 ELSE 1 END * CASE
    WHEN u ~ '^[0-9]+$' THEN u::float
    WHEN u ~ '^[0-9]{1,3}(\.[0-9]{3})+,[0-9]+$' THEN replace(replace(u, '.', ''), ',', '.')::float
    WHEN u ~ '^[0-9]{1,3}(,[0-9]{3})+\.[0-9]+$' THEN replace(u, ',', '')::float
    WHEN u ~ '^[0-9]{1,3}(,[0-9]{3})+$' AND u !~ '^0,' THEN replace(u, ',', '')::float
    WHEN u ~ '^[0-9]*,[0-9]+$' THEN replace(u, ',', '.')::float
    WHEN u ~ '^[0-9]*\.[0-9]+$' THEN u::float
    WHEN u ~ '^[0-9]{1,3}(\.[0-9]{3}){2,}$' AND u !~ '^0\.' THEN replace(u, '.', '')::float
  END FROM (SELECT regexp_replace(t, '^[-+−]\s*', '') AS u) AS unsigned $f$;
CREATE OR REPLACE FUNCTION pg_temp.num(t text) RETURNS float LANGUAGE sql IMMUTABLE AS $f$
  SELECT CASE WHEN t ~ '^\s*[-+−]?\s*([0-9]+([.,][0-9]+)*|[.,][0-9]+)\s*$' THEN pg_temp.numtext(trim(t)) END $f$;
CREATE OR REPLACE FUNCTION pg_temp.metres(t text) RETURNS float LANGUAGE sql IMMUTABLE AS $f$
  SELECT CASE
    WHEN t ~ '^\s*[0-9]+''\s*[0-9]+(\.[0-9]+)?"\s*$'
      THEN substring(t from '^\s*([0-9]+)')::float * 0.3048
         + substring(t from '''\s*([0-9]+(?:\.[0-9]+)?)"')::float * 0.0254
    ELSE pg_temp.numtext(substring(t from '^\s*([-+−]?\s*(?:[0-9]+(?:[.,][0-9]+)*|[.,][0-9]+))')) * CASE
      WHEN t ~* '^\s*[-+−]?\s*([0-9]+([.,][0-9]+)*|[.,][0-9]+)\s*(m|meters?|metres?)?\s*$' THEN 1
      WHEN t ~* '^\s*[-+−]?\s*([0-9]+([.,][0-9]+)*|[.,][0-9]+)\s*(km|kilometers?|kilometres?)\s*$' THEN 1000
      WHEN t ~* '^\s*[-+−]?\s*([0-9]+([.,][0-9]+)*|[.,][0-9]+)\s*(ft|feet|foot|'')\s*$' THEN 0.3048
    END
  END $f$;
"""


def utm_epsg(geometry: dict) -> int:
    """The UTM zone of the area's centre (the mean of its outline's points)."""
    points = []

    def walk(coords):
        if coords and isinstance(coords[0], (int, float)):
            points.append(coords)
        else:
            for c in coords:
                walk(c)
    walk(geometry["coordinates"])
    lon = sum(p[0] for p in points) / len(points)
    lat = sum(p[1] for p in points) / len(points)
    return (32600 if lat >= 0 else 32700) + int((lon + 180) / 6) + 1


BEARING = {"north": 0, "northeast": 45, "east": 90, "southeast": 135, "south": 180, "southwest": 225,
           "west": 270, "northwest": 315}
AREA_UNIT = {"": 1.0, "m2": 1.0, "ha": 10_000.0, "km2": 1_000_000.0, "acre": 4046.8564}


def to_m2(text) -> float:
    """An area in m2 from '1 ha', '5000 m2', '2 km2' (the chat's own forms)."""
    number, _, unit = str(text).strip().partition(" ")
    return float(number) * AREA_UNIT[unit.strip().lower()]


def count_range(edge: dict) -> tuple[int, int | None]:
    """(at least, at most or None) objects of the target the source needs (CAP-c11, CAP-c14): none for 'negate'."""
    if edge.get("negate"):
        return 0, 0
    return int(edge.get("min_count") or 0), (int(edge["max_count"]) if edge.get("max_count") is not None else None)


def is_join(edge: dict) -> bool:
    """The target's objects are part of the answer: at least one is needed ('negate' and 'at most' need none)."""
    low, _ = count_range(edge)
    return low >= 1 or (not edge.get("negate") and edge.get("max_count") is None)


def edge_sql(edge: dict, s: str, t: str) -> str:
    """The condition of one relation between the source's alias `s` and the target's `t`."""
    if edge["type"] == "distance":
        d = to_metres(edge["value"])
        # bounding boxes first (degrees; 1/50000 per metre is more than enough below 60 deg N),
        # then the exact distance on the sphere
        text = (f"{s}.geom && ST_Expand({t}.geom, {d / 50000.0!r}) AND "
                f"ST_DWithin({s}.geom::geography, {t}.geom::geography, {d!r})")
        if edge.get("min_value"):
            text += f" AND NOT ST_DWithin({s}.geom::geography, {t}.geom::geography, {to_metres(edge['min_value'])!r})"
        if edge.get("direction"):
            # the source lies within 45 degrees of that compass direction of the target (centroids on the sphere)
            az = f"ST_Azimuth(ST_Centroid({t}.geom)::geography, ST_Centroid({s}.geom)::geography)"
            text += f" AND {az} IS NOT NULL AND cos({az} - radians({BEARING[edge['direction']]})) >= 0.70710678"
        return text
    if edge["type"] == "contains":
        return f"ST_Covers({s}.geom, {t}.geom)"
    if edge["type"] == "intersects":
        return f"ST_Intersects({s}.geom, {t}.geom)"
    raise GoldError(f"unknown relation type {edge['type']}")


def count_sql(edge: dict) -> str | None:
    """The condition on the source of an edge that asks for none or for so many of the target, else None."""
    low, high = count_range(edge)
    if not edge.get("negate") and low <= 1 and high is None:
        return None
    inner = f"FROM u{edge['target']} AS ut WHERE {edge_sql(edge, 'u' + str(edge['source']), 'ut')}"
    if (low, high) == (0, 0):
        return f"NOT EXISTS (SELECT 1 {inner})"
    parts = [f"(SELECT count(*) {inner}) >= {low}"]
    if high is not None:
        parts.append(f"(SELECT count(*) {inner}) <= {high}")
    return " AND ".join(parts)


def size_sql(node: dict) -> str:
    """The conditions of a node's own size (CAP-c10) on the sphere: areas of polygons, lengths of lines."""
    parts = []
    for key, value in (node.get("size") or {}).items():
        if "area" in key:
            parts.append(f"GeometryType(p.geom) IN ('POLYGON', 'MULTIPOLYGON') AND "
                         f"ST_Area(p.geom::geography) {'>=' if key.startswith('min') else '<='} {to_m2(value)!r}")
        else:
            parts.append(f"GeometryType(p.geom) IN ('LINESTRING', 'MULTILINESTRING') AND "
                         f"ST_Length(p.geom::geography) {'>=' if key.startswith('min') else '<='} {to_metres(value)!r}")
    return "".join(f" AND ({part})" for part in parts)


def top_sql(node: dict) -> str:
    """` ORDER BY ... LIMIT n` of a node's rows (CAP-c13): the biggest and longest first, the nearest first."""
    top = node["top"]
    i = node["id"]
    if top["by"] == "distance":
        key = f"(SELECT min(ST_Distance(u{i}.geom::geography, ut.geom::geography)) FROM u{top['to']} AS ut)"
        order = top.get("order") or "asc"
    else:
        key = f"{'ST_Area' if top['by'] == 'area' else 'ST_Length'}(u{i}.geom::geography)"
        order = top.get("order") or "desc"
    return f" ORDER BY {key} {order.upper()} NULLS LAST, uid LIMIT {int(top['n'])}"


def reference_sql(imr: dict) -> str:
    """The reference query for a gold IMR, with `{area}` and `{utm}` left to fill in.

    How each part is read (written for the gold, not taken from the query API):
    - area: objects whose geometry intersects the area's outline as recorded, not simplified;
    - filters: `***any***` in any case is "has the key"; `=` compares in any case and matches
      one value of a `;` list; `~` is "contains", in any case and any script; length keys
      (height, width, ...) compare in metres after reading the tag's unit (m, km, ft, 1'2");
      count keys and `<`/`>` compare as numbers; a value that is not a number never matches;
    - distance: the shortest distance on the sphere (geography), at most the value;
    - contains: the source covers the target (direction kept: source = the container);
    - intersects: the two share a point (they cross, touch or overlap; no direction);
    - cluster: DBSCAN in the area's UTM zone (eps = maxDistance, minpoints = minPoints) over the
      node's objects; a cluster takes part in a relation through the centroid of its members,
      and stands for all its members in the result;
    - a node's objects are in the result when there is one object (or cluster) of every node
      it is connected to that satisfies all relations, with different objects for different
      nodes ("a bench near another bench" needs two benches); a node without relations gives
      all its objects.
    """
    nodes = imr["nodes"]
    edges = imr.get("edges") or []
    parts = ["area AS MATERIALIZED (SELECT {area} AS g)"]
    for node in nodes:
        i = node["id"]
        where = " AND ".join(filter_sql(f) for f in node["filters"])
        parts.append(f"n{i} AS MATERIALIZED (SELECT p.primitive_type || '/' || p.node_id AS osm_id, p.geom "
                     f"FROM planet p, area WHERE ST_Intersects(p.geom, area.g) AND {where}{size_sql(node)})")
        if node["type"] == "cluster":
            eps = to_metres(node["maxDistance"])
            parts.append(f"c{i} AS MATERIALIZED (SELECT osm_id, geom, ST_ClusterDBSCAN(ST_Transform(geom, {{utm}}), "
                         f"eps := {eps!r}, minpoints := {int(node['minPoints'])}) OVER () AS cid FROM n{i})")
            # the cluster's id carries its node: two cluster nodes' clusters 0 are two objects
            parts.append(f"u{i} AS MATERIALIZED (SELECT 'cluster/{i}/' || cid AS uid, ST_Centroid(ST_Collect(geom)) AS geom, "
                         f"array_agg(osm_id) AS members FROM c{i} WHERE cid IS NOT NULL GROUP BY cid)")
        else:
            parts.append(f"u{i} AS MATERIALIZED (SELECT osm_id AS uid, geom, ARRAY[osm_id] AS members FROM n{i})")

    # connected groups of nodes
    neighbours = defaultdict(set)
    for edge in edges:
        if is_join(edge):
            neighbours[edge["source"]].add(edge["target"])
            neighbours[edge["target"]].add(edge["source"])
    groups, placed = [], set()
    for node in nodes:
        start = node["id"]
        if start in placed or start not in neighbours:
            continue
        group, todo = [], [start]
        while todo:
            current = todo.pop()
            if current in placed:
                continue
            placed.add(current)
            group.append(current)
            todo += sorted(neighbours[current] - placed)
        groups.append(sorted(group))

    by_id = {node["id"]: node for node in nodes}

    def pick(i: int, where: str) -> str:
        """The rows of node i that pass `where`, cut to its top n when it has one (CAP-c13)."""
        text = f"SELECT {i} AS node, uid, members FROM u{i}{where}"
        return f"(SELECT * FROM ({text}{top_sql(by_id[i])}) t{i})" if by_id[i].get("top") else text

    selects = []
    counted = defaultdict(list)       # source -> the conditions of its edges that ask for none or so many
    for edge in edges:
        if count_sql(edge):
            counted[edge["source"]].append(count_sql(edge))
    for g, group in enumerate(groups):
        conditions = []
        for edge in edges:
            if edge["source"] not in group or not is_join(edge):
                continue
            conditions.append(edge_sql(edge, f"u{edge['source']}", f"u{edge['target']}"))
        conditions += [c for i in group for c in counted.get(i, [])]
        for a in range(len(group)):
            for b in range(a + 1, len(group)):
                conditions.append(f"u{group[a]}.uid <> u{group[b]}.uid")
        columns = ", ".join(f"u{i}.uid AS k{i}" for i in group)
        tables = ", ".join(f"u{i}" for i in group)
        parts.append(f"g{g} AS MATERIALIZED (SELECT DISTINCT {columns} FROM {tables} WHERE "
                     + " AND ".join(conditions) + ")")
        for i in group:
            selects.append(pick(i, f" WHERE uid IN (SELECT k{i} FROM g{g})"))
    asked_about = {edge["target"] for edge in edges if not is_join(edge)} - placed
    for node in nodes:
        if node["id"] in placed or node["id"] in asked_about:
            continue        # an object that must be absent is no result of its own
        where = f" WHERE {' AND '.join(counted[node['id']])}" if counted.get(node["id"]) else ""
        selects.append(pick(node["id"], where.replace(f"u{node['id']}.", f"u{node['id']}.")))
    parts.append("result AS (" + " UNION ALL ".join(selects) + ")")
    return ("WITH " + ",\n".join(parts) + "\n"
            "SELECT json_build_object('ids', coalesce((SELECT json_object_agg(node, ids) FROM ("
            "SELECT node, json_agg(DISTINCT m ORDER BY m) AS ids FROM result, unnest(members) m GROUP BY node) a), '{}'), "
            "'units', coalesce((SELECT json_object_agg(node, n) FROM (SELECT node, count(DISTINCT uid) AS n "
            "FROM result GROUP BY node) b), '{}'));")


def area_sql(case: dict, geocoder: GeocodeCache) -> tuple[str, int]:
    """The area of a case as SQL, and its UTM zone.

    A circle (CAP-c3) is everything within its radius of the centre on the sphere: a buffer of the
    point as geography with 4 x 64 corners (they cut at most 0.01% of the radius); a band along a
    line the buffer of the line as geography, not simplified; several areas the union of their
    recorded outlines."""
    area = case["query"]["area"]
    if area["type"] in ("circle", "along", "areas"):
        resolved, info = geocoder.resolve(imr_area_of(area))
        if resolved is None:
            raise GoldError(f"no place for '{info.get('name')}' in the geocode cache")
        return flexible_area_sql(resolved)
    if area["type"] == "bbox":
        x1, y1, x2, y2 = case["bbox"]
        geometry = {"type": "Polygon", "coordinates": [[[x1, y1], [x2, y1], [x2, y2], [x1, y2], [x1, y1]]]}
        return f"ST_MakeEnvelope({x1}, {y1}, {x2}, {y2}, 4326)", utm_epsg(geometry)
    found = geocoder.lookup(area["value"])
    if found is None:
        raise GoldError(f"no area for '{area['value']}' in the geocode cache")
    geojson = json.dumps(found.geometry, separators=(",", ":"))
    outline = f"ST_SetSRID(ST_GeomFromGeoJSON({_lit(geojson)}), 4326)"
    if area.get("part"):
        # CAP-c8: the part of the outline inside a half, a quarter or the middle third of its bounding box
        outline = f"ST_Intersection(ST_MakeValid({outline}), {part_window(outline, area['part'])})"
    return outline, utm_epsg(found.geometry)


def part_window(outline: str, part: str) -> str:
    """The box of a part of an area's bounding box, as SQL on the outline's own bounds."""
    x0, x1 = f"ST_XMin({outline})", f"ST_XMax({outline})"
    y0, y1 = f"ST_YMin({outline})", f"ST_YMax({outline})"
    mx, my = f"(({x0} + {x1}) / 2)", f"(({y0} + {y1}) / 2)"
    if part == "center":
        w, h = f"({x1} - {x0})", f"({y1} - {y0})"
        return (f"ST_MakeEnvelope({x0} + {w} / 3, {y0} + {h} / 3, {x0} + 2 * {w} / 3, {y0} + 2 * {h} / 3, 4326)")
    lo_x, hi_x = (mx, x1) if "east" in part else (x0, mx) if "west" in part else (x0, x1)
    lo_y, hi_y = (my, y1) if "north" in part else (y0, my) if "south" in part else (y0, y1)
    return f"ST_MakeEnvelope({lo_x}, {lo_y}, {hi_x}, {hi_y}, 4326)"


def flexible_area_sql(area: dict) -> tuple[str, int]:
    """SQL and UTM zone of a resolved circle, band or several areas (see `area_sql`)."""
    def part(p: dict) -> tuple[str, dict]:
        if p["type"] == "circle":
            lon, lat = p["center"]
            metres = to_metres(p["radius"])
            return (f"ST_Buffer(ST_SetSRID(ST_MakePoint({lon!r}, {lat!r}), 4326)::geography, {metres!r}, "
                    f"'quad_segs=64')::geometry", {"type": "Point", "coordinates": [lon, lat]})
        geojson = _lit(json.dumps(p["geometry"], separators=(",", ":")))
        if p["type"] == "along":
            return (f"ST_Buffer(ST_SetSRID(ST_GeomFromGeoJSON({geojson}), 4326)::geography, "
                    f"{to_metres(p['radius'])!r})::geometry", p["geometry"])
        return f"ST_SetSRID(ST_GeomFromGeoJSON({geojson}), 4326)", p["geometry"]
    parts = [part(p) for p in (area["areas"] if area["type"] == "areas" else [area])]
    geometry = {"coordinates": [g["coordinates"] for _, g in parts]}   # for the UTM zone of all their points
    sql_text = parts[0][0] if len(parts) == 1 else "ST_Union(ARRAY[" + ", ".join(s for s, _ in parts) + "])"
    return sql_text, utm_epsg(geometry)


def psql(db: str, text: str, timeout: float = 600) -> str:
    out = subprocess.run(
        ["docker", "exec", "-i", PG_CONTAINER, "psql", "-h", "127.0.0.1", "-p", PG_PORT, "-U", "postgres",
         "-d", db, "-v", "ON_ERROR_STOP=1", "-tAq"],
        input=text, capture_output=True, text=True, timeout=timeout)
    if out.returncode != 0:
        raise GoldError(f"psql on {db}: {out.stderr.strip()[:2000]}")
    return out.stdout


def run_reference(db: str, sql_text: str, area: str, utm: int) -> dict:
    filled = sql_text.replace("{area}", area).replace("{utm}", str(utm))
    opening = OPENING_SQL.read_text(encoding="utf-8") if "spot_open_at" in sql_text and OPENING_SQL.exists() else ""
    output = psql(db, "SET statement_timeout = '300s';\n" + opening + "\n" + FUNCTIONS + filled)
    return json.loads(output.strip().splitlines()[-1])


# ---------------------------------------------------------------------------------------------
# Source, sets


def load_source(path: Path = SOURCE) -> list[dict]:
    cases, seen = [], set()
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("//"):
            continue
        case = json.loads(line)
        if case["id"] in seen:
            raise GoldError(f"{path}:{number}: duplicate id {case['id']}")
        seen.add(case["id"])
        if ("sentence" in case) == ("turns" in case):
            raise GoldError(f"{case['id']}: needs a sentence or turns")
        if case.get("expect") == "limit":
            if "query" in case:
                raise GoldError(f"{case['id']}: a limit case has no query")
        elif "query" not in case:
            raise GoldError(f"{case['id']}: needs a query or expect: limit")
        cases.append(case)
    return cases


def read_frozen(path: Path | None = None) -> dict[str, dict]:
    """Case id -> {"split", "quick"} as frozen in e2e/gold/split.jsonl ({} when there is none)."""
    path = path or SPLIT_FILE
    if not path.exists():
        return {}
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {row["id"]: row for row in rows}


def write_frozen(cases: list[dict], assignment: dict[str, str], quick_ids, path: Path | None = None) -> None:
    quick_ids = set(quick_ids)
    write_jsonl(path or SPLIT_FILE, [{"id": c["id"], "split": assignment[c["id"]], "quick": c["id"] in quick_ids}
                                     for c in cases])


def split(cases: list[dict], seed: int = SEED, frozen: dict[str, dict] | None = None) -> dict[str, str]:
    """Case id -> "dev" / "heldout", 70/30 within each category (dialogues apart, same rule).

    With a frozen split (e2e/gold/split.jsonl) every case keeps its split, and a new case gets
    one without moving the others: in id order within its category, dev while the category's
    dev share is below 70 %, else held-out. Without one, the seeded shuffle of the first build.
    """
    if frozen:
        assignment = {c["id"]: frozen[c["id"]]["split"] for c in cases if c["id"] in frozen}
        by_category = defaultdict(list)
        for case in cases:
            by_category[case["category"]].append(case["id"])
        for category in sorted(by_category):
            ids = by_category[category]
            dev = sum(1 for i in ids if assignment.get(i) == "dev")
            total = sum(1 for i in ids if i in assignment)
            for case_id in sorted(i for i in ids if i not in assignment):
                assignment[case_id] = "dev" if dev < DEV_SHARE * total or total == 0 else "heldout"
                dev += assignment[case_id] == "dev"
                total += 1
        return assignment
    by_category = defaultdict(list)
    for case in cases:
        by_category[case["category"]].append(case["id"])
    rng = random.Random(seed)
    assignment = {}
    for category in sorted(by_category):
        ids = sorted(by_category[category])
        rng.shuffle(ids)
        dev = max(1, round(len(ids) * DEV_SHARE)) if len(ids) > 1 else 1
        for n, case_id in enumerate(ids):
            assignment[case_id] = "dev" if n < dev else "heldout"
    return assignment


def quick(cases: list[dict], assignment: dict[str, str], size: int = QUICK_SIZE, seed: int = SEED,
          frozen: dict[str, dict] | None = None) -> list[str]:
    """Dev single-turn cases, taken round-robin over the categories in a fixed shuffled order.

    With a frozen split the quick set is the frozen one: a new case does not enter it (so quick
    runs before and after stay comparable); a case that left dev or the source leaves it."""
    if frozen:
        known = {c["id"] for c in cases if "sentence" in c and assignment.get(c["id"]) == "dev"}
        return sorted(i for i, row in frozen.items() if row.get("quick") and i in known)
    rng = random.Random(seed + 1)
    by_category = defaultdict(list)
    for case in cases:
        if assignment[case["id"]] == "dev" and "sentence" in case:
            by_category[case["category"]].append(case["id"])
    for ids in by_category.values():
        ids.sort()
        rng.shuffle(ids)
    picked = []
    while len(picked) < size and any(by_category.values()):
        for category in sorted(by_category):
            if by_category[category] and len(picked) < size:
                picked.append(by_category[category].pop(0))
    return sorted(picked)


def case_line(case: dict, imr: dict | None, split_name: str, counts: dict | None = None) -> dict:
    line = {"id": case["id"]}
    if "sentence" in case:
        line["sentence"] = case["sentence"]
    else:
        line["turns"] = case["turns"]
    for field in ("paths", "bbox"):
        if field in case:
            line[field] = case[field]
    areas = list(case.get("areas") or [])
    area = case.get("query", {}).get("area", {})
    if area.get("type") in ("area", "along") or (area.get("type") == "circle" and not parse_coordinates(area["value"])):
        areas.append(area["value"])
    elif area.get("type") == "areas":
        areas += area["values"]
    if areas:
        line["areas"] = list(dict.fromkeys(areas))
    line["category"] = case["category"]
    line["split"] = split_name
    gold = {}
    if case.get("expect") == "limit":
        gold = {"expect": "limit", "limit": case.get("limit")}
    else:
        gold = {"expect": "query", "query": case["query"], "imr": imr}
        if counts:
            # gold ids per node and database (the ids are in e2e/gold/ids.<db>.jsonl); a node over
            # the query API's cut (MAX_NODES_PER_SET, 500) cannot be returned whole
            gold["counts"] = counts
            gold["empty_on"] = sorted(db for db, c in counts.items() if not any(c.values()))
            gold["over_cut_on"] = sorted(db for db, c in counts.items() if any(n > CUT for n in c.values()))
    for field in ("note", "accept", "limits"):
        if field in case:
            gold[field] = case[field]
    line["gold"] = gold
    return line


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


def digest(ids: dict) -> str:
    return hashlib.sha256(json.dumps(ids, sort_keys=True).encode()).hexdigest()[:16]


def build(settings: Settings, index_path: Path, colours_path: Path, only: list[str] | None = None,
          databases=DATABASES, log=print) -> int:
    cases = load_source()
    index = load_index(index_path)
    colours = load_colours(colours_path)
    geocoder = GeocodeCache(settings.geocode_dir)
    SQL_DIR.mkdir(parents=True, exist_ok=True)

    imrs, problems = {}, []
    for case in cases:
        if "query" not in case:
            continue
        try:
            imrs[case["id"]] = gold_imr(case["query"], index, colours)
        except GoldError as error:
            problems.append(f"{case['id']}: {error}")
    if problems:
        for p in problems:
            log("error: " + p)
        return 1

    # ids per database, each query twice
    old = {db: {r["id"]: r for r in read_ids(db)} for db in databases}
    for db in databases:
        rows = dict(old[db])
        for case in cases:
            if case["id"] not in imrs or (only and case["id"] not in only):
                continue
            sql_text = reference_sql(imrs[case["id"]])
            (SQL_DIR / f"{case['id']}.sql").write_text(
                f"-- {case['id']}: {case.get('sentence') or ' / '.join(case['turns'])}\n"
                f"-- {{area}} = the recorded outline of the area, {{utm}} = its UTM zone\n" + sql_text + "\n",
                encoding="utf-8")
            area, utm = area_sql(case, geocoder)
            first = run_reference(db, sql_text, area, utm)
            second = run_reference(db, sql_text, area, utm)
            stable = first == second
            counts = {node: len(ids) for node, ids in first["ids"].items()}
            rows[case["id"]] = {"id": case["id"], "db": db, "stable": stable, "counts": counts,
                                "units": first["units"], "sha": digest(first["ids"]), "ids": first["ids"]}
            log(f"{db} {case['id']}: {counts} {'stable' if stable else 'NOT STABLE'}")
        ordered = [rows[c["id"]] for c in cases if c["id"] in rows and c["id"] in imrs]
        write_jsonl(GOLD_DIR / f"ids.{db}.jsonl", ordered)

    counts = defaultdict(dict)
    # every database's ids file, not only the ones rebuilt now: `--db osm_full` keeps osm_prod's counts
    for db in DATABASES:
        for row in read_ids(db):
            counts[row["id"]][db] = row["counts"]
    frozen = read_frozen()
    assignment = split(cases, frozen=frozen)
    quick_ids = set(quick(cases, assignment, frozen=frozen))
    write_frozen(cases, assignment, quick_ids)
    sets = {"dev": [], "heldout": [], "quick": [], "dialogues": []}
    for case in cases:
        line = case_line(case, imrs.get(case["id"]), assignment[case["id"]], counts.get(case["id"]))
        if "turns" in case:
            sets["dialogues"].append(line)
            continue
        sets[assignment[case["id"]]].append(line)
        if case["id"] in quick_ids:
            sets["quick"].append(line)
    for name, rows in sets.items():
        write_jsonl(CASES_DIR / f"{name}.jsonl", rows)
        log(f"set {name}: {len(rows)} cases")
    return 0


def read_ids(db: str) -> list[dict]:
    path = GOLD_DIR / f"ids.{db}.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ---------------------------------------------------------------------------------------------
# Checks


def evaluate(block, tags: dict) -> bool:
    """The filter on one object's tags, in Python (a second reading, to check the SQL)."""
    if "and" in block:
        return all(evaluate(b, tags) for b in block["and"])
    if "or" in block:
        return any(evaluate(b, tags) for b in block["or"])
    key, operator, value = block["key"], block["operator"], str(block["value"])
    if value.lower() == "***any***":
        return key in tags
    if operator == "~" and key == "name":
        mode, spellings = text_test(value)
        return any(text_matches(mode, spellings, str(v)) for k, v in tags.items()
                   if k in NAME_KEYS or re.match(NAME_LANGUAGE_KEY, k)) or ref_matches(mode, value, tags)
    if key not in tags:
        return False
    tag = str(tags[key])
    if key == "opening_hours" and operator in ("=", "~") and opening_need(value) is not None:
        return open_at(tag, *opening_need(value))
    if (key in LENGTH_KEYS or key in COUNT_KEYS or operator in "<>") and operator in ("<", ">", "="):
        number = _py_metres(tag) if key in LENGTH_KEYS else _py_number(tag)
        if number is None:
            return False
        target = to_metres(value) if key in LENGTH_KEYS else to_number(value)
        return {"<": number < target, ">": number > target, "=": number == target}[operator]
    if operator == "~":
        return text_matches(*text_test(value), tag)
    return tag.lower() == value.lower() or value.lower() in [p.strip() for p in tag.lower().split(";")]


# The units a length tag may carry, as the query API reads tags (its LENGTH_TAG_UNITS).
TAG_UNITS = {"": 1, "m": 1, "meter": 1, "meters": 1, "metre": 1, "metres": 1, "km": 1000,
             "kilometer": 1000, "kilometers": 1000, "kilometre": 1000, "kilometres": 1000,
             "ft": 0.3048, "feet": 0.3048, "foot": 0.3048, "'": 0.3048}


def _py_number(text: str):
    """A tag that is a plain number ("1,000" is 1000), by the query API's rules."""
    return lengths.parse_number(text)


def _py_metres(text: str):
    """A length tag in metres: a number by the query API's rules with a unit of TAG_UNITS, or
    feet and inches (8'6")."""
    match = re.fullmatch(r"\s*(\d+)'\s*(\d+(?:\.\d+)?)\"\s*", text)
    if match:
        return int(match.group(1)) * 0.3048 + float(match.group(2)) * 0.0254
    match = lengths.QUANTITY.fullmatch(text)
    unit = (match.group("unit") or "").lower() if match else None
    if unit is None or unit not in TAG_UNITS:
        return None
    number = lengths.read_number(match.group("number"))
    if number is None:
        return None
    sign = -1 if match.group("sign") in ("-", "\u2212") else 1
    return sign * number * TAG_UNITS[unit]


def sample_check(case: dict, imr: dict, gold: dict, db: str, geocoder: GeocodeCache, rng: random.Random) -> list[dict]:
    """3 sampled ids of the gold: their tags against the node's filter (in Python), inside the
    area, and for each relation the measured distance or containment to the nearest partner."""
    pool = [(node, osm_id) for node, ids in gold["ids"].items() for osm_id in ids]
    if not pool:
        return []
    picks = rng.sample(pool, min(3, len(pool)))
    area, utm = area_sql(case, geocoder)
    nodes = {str(n["id"]): n for n in imr["nodes"]}
    results = []
    for node_id, osm_id in picks:
        kind, number = osm_id.split("/")
        row = psql(db, f"SELECT json_build_object('tags', tags, 'type', GeometryType(geom), 'inside', "
                       f"ST_Intersects(geom, {area})) FROM planet WHERE primitive_type = {_lit(kind)} "
                       f"AND node_id = {int(number)} LIMIT 1;").strip()
        info = json.loads(row) if row else {"tags": {}, "type": None, "inside": False}
        node = nodes[node_id]
        check = {"node": node_id, "osm_id": osm_id, "type": info["type"], "inside": info["inside"],
                 "filter_ok": all(evaluate(f, info["tags"]) for f in node["filters"]),
                 "name": info["tags"].get("name"), "relations": []}
        if node["type"] != "cluster":
            for edge in imr.get("edges") or []:
                if node_id not in (str(edge["source"]), str(edge["target"])):
                    continue
                other = str(edge["target"] if str(edge["source"]) == node_id else edge["source"])
                partner_ids = gold["ids"].get(other, [])
                if nodes[other]["type"] == "cluster" or not partner_ids:
                    check["relations"].append({"edge": edge, "skipped": "cluster or no partner"})
                    continue
                values = ", ".join(f"({_lit(p.split('/')[0])}, {int(p.split('/')[1])})" for p in partner_ids[:5000])
                me = f"(SELECT geom FROM planet WHERE primitive_type = {_lit(kind)} AND node_id = {int(number)} LIMIT 1)"
                partners = (f"(SELECT p.geom FROM planet p JOIN (VALUES {values}) v(t, i) "
                            f"ON p.primitive_type = v.t AND p.node_id = v.i "
                            f"WHERE NOT (v.t = {_lit(kind)} AND v.i = {int(number)}))")
                if edge["type"] == "distance":
                    measured = psql(db, f"SELECT min(ST_Distance({me}::geography, x.geom::geography)) "
                                        f"FROM {partners} x;").strip()
                    metres = float(measured) if measured else None
                    check["relations"].append({"type": "distance", "limit_m": to_metres(edge["value"]),
                                               "nearest_m": metres,
                                               "ok": metres is not None and metres <= to_metres(edge["value"]) + 0.01})
                elif edge["type"] == "intersects":
                    shared = psql(db, f"SELECT bool_or(ST_Intersects({me}, x.geom)) FROM {partners} x;").strip() == "t"
                    check["relations"].append({"type": "intersects", "ok": shared})
                else:
                    if str(edge["source"]) == node_id:
                        test = f"ST_Covers({me}, x.geom)"
                    else:
                        test = f"ST_Covers(x.geom, {me})"
                    covered = psql(db, f"SELECT bool_or({test}) FROM {partners} x;").strip() == "t"
                    check["relations"].append({"type": "contains", "role": "source" if str(edge["source"]) == node_id
                                               else "target", "ok": covered})
        results.append(check)
    return results


def validate_at_api(settings: Settings, imr: dict, case: dict, geocoder: GeocodeCache) -> tuple[bool, str]:
    body = with_geometry(imr, case, geocoder)
    response = net.call("POST", f"{settings.query}/validate-spot-query", body,
                        headers={"Authorization": f"Bearer {net.jwt_token(settings.jwt_secret)}"}, timeout=60)
    return response.ok, json.dumps(response.body)[:300]


def with_geometry(imr: dict, case: dict, geocoder: GeocodeCache) -> dict:
    body = copy.deepcopy(imr)
    if imr["area"]["type"] == "area":
        found = geocoder.lookup(imr["area"]["value"])
        body["area"] = {"type": "area", "value": found.display_name, "geometry": found.geometry,
                        **({"part": imr["area"]["part"]} if imr["area"].get("part") else {})}
    elif imr["area"]["type"] in ("circle", "along", "areas"):
        body["area"], _ = geocoder.resolve(imr["area"])
    else:
        body["area"] = {"type": "bbox", "bbox": case["bbox"]}
    return body


def api_ids(settings: Settings, imr: dict, case: dict, geocoder: GeocodeCache) -> tuple[dict | None, str]:
    """The query API's answer to the gold IMR: ids per node (by set name), or None and the error."""
    body = with_geometry(imr, case, geocoder)
    response = net.call("POST", f"{settings.query}/run-spot-query", body,
                        headers={"Authorization": f"Bearer {net.jwt_token(settings.jwt_secret)}"}, timeout=120)
    if not response.ok:
        return None, f"{response.status} {json.dumps(response.body)[:200]}"
    names = {n["name"]: str(n["id"]) for n in imr["nodes"]}
    ids = defaultdict(set)
    for feature in (response.body.get("results") or {}).get("features") or []:
        props = feature.get("properties") or {}
        for osm_id in props.get("osm_ids") or []:
            ids[names.get(props.get("set_name"), "?")].add(osm_id)
    truncated = any(w.get("type") == "maxNodesExceeded" for w in response.body.get("warnings") or [])
    return {k: sorted(v) for k, v in ids.items()}, "truncated" if truncated else ""


def check(settings: Settings, index_path: Path, colours_path: Path, db: str, out: Path, log=print) -> int:
    cases = {c["id"]: c for c in load_source()}
    index, colours = load_index(index_path), load_colours(colours_path)
    geocoder = GeocodeCache(settings.geocode_dir)
    gold_rows = {r["id"]: r for r in read_ids(db)}
    rng = random.Random(SEED)
    report, failures = [], 0
    totals = defaultdict(int)
    for case_id, case in cases.items():
        if "query" not in case:
            continue
        imr = gold_imr(case["query"], index, colours)
        gold = gold_rows.get(case_id)
        entry = {"id": case_id, "category": case["category"]}
        ok, answer = validate_at_api(settings, imr, case, geocoder)
        entry["validates"] = ok
        totals["validates"] += ok
        if not ok:
            entry["validate_answer"] = answer
            failures += 1
        if gold is None:
            entry["missing_gold"] = True
            failures += 1
            report.append(entry)
            continue
        entry["stable"] = gold["stable"]
        entry["counts"] = gold["counts"]
        entry["empty"] = not any(gold["counts"].values())
        totals["empty"] += entry["empty"]
        samples = sample_check(case, imr, gold, db, geocoder, rng)
        entry["samples"] = samples
        bad = [s for s in samples if not (s["inside"] and s["filter_ok"] and all(r.get("ok", True) for r in s["relations"]))]
        entry["samples_ok"] = not bad
        totals["sampled"] += len(samples)
        totals["sample_bad"] += len(bad)
        if bad:
            failures += 1
        api, note = api_ids(settings, imr, case, geocoder) if ok else (None, "not valid")
        if api is None:
            entry["api"] = {"error": note}
            totals["api_error"] += 1
        else:
            same = {node: set(api.get(node, [])) == set(ids) for node, ids in gold["ids"].items()}
            entry["api"] = {"same": all(same.values()) and set(api) <= set(gold["ids"]) | {"?"},
                            "truncated": note == "truncated",
                            "counts": {k: len(v) for k, v in api.items()}}
            totals["api_same"] += entry["api"]["same"]
            totals["api_truncated"] += entry["api"]["truncated"]
        totals["cases"] += 1
        report.append(entry)
        log(f"{case_id} {case['category']}: valid={ok} gold={gold['counts']} samples_ok={entry['samples_ok']} "
            f"api={entry['api']}")
    out.parent.mkdir(parents=True, exist_ok=True)
    write_jsonl(out, report)
    log(json.dumps(dict(totals)))
    return 1 if failures else 0
