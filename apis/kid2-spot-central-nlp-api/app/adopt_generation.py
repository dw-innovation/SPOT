import asyncio
import os
import re
import sys
import weakref
from collections.abc import Iterable

import httpx
import service_auth
import inflect
from dotenv import load_dotenv

try:
    from distances import clean_distance
    from opening_hours import opening_value
except ImportError:  # imported as app.adopt_generation (the tests)
    from app.distances import clean_distance
    from app.opening_hours import opening_value

load_dotenv()
PROJECT_PATH = os.getcwd()
sys.path.append(PROJECT_PATH)

SEARCH_ENDPOINT = os.getenv("SEARCH_ENDPOINT")
COLOR_BUNDLE_SEARCH = os.getenv("COLOR_BUNDLE_SEARCH")
PLURAL_ENGINE = inflect.engine()
# TLS certificates of the tag search are checked (they were not); "false" turns the check
# off for a tag search with a certificate of its own making.
TAG_SEARCH_VERIFY_TLS = os.getenv("TAG_SEARCH_VERIFY_TLS", "true").strip().lower() not in ("0", "false", "no", "off")

load_dotenv()


def flatten(xs):
    """
    Recursively flatten a nested iterable into a flat generator.

    Args:
        xs (Iterable): Possibly nested iterable (lists/tuples/sets, etc.).

    Yields:
        Any: Each non-iterable element from the nested structure, preserving order.

    Notes:
        - Strings and bytes are treated as scalars (not iterated character-by-character).
    """
    for x in xs:
        if isinstance(x, Iterable) and not isinstance(x, (str, bytes)):
            yield from flatten(x)
        else:
            yield x


def is_nested_list(l):
    """
    Check whether a list contains at least one nested list.

    Args:
        l (list): The list to inspect.

    Returns:
        bool: True if any element is a list, otherwise False.

    Raises:
        TypeError: If `l` is not iterable (rare in this usage).
    """
    try:
        next(x for x in l if isinstance(x, list))

    except StopIteration:
        return False

    return True


class AdoptFuncError(Exception):
    """
    Custom exception for errors raised during the adopt-generation pipeline.

    Attributes:
        message (str): Human-readable description of the error cause.
    """

    def __init__(self, message):
        self.message = message
        super().__init__(self.message)


class TagSearchError(Exception):
    """The tag search could not answer: an unset SEARCH_ENDPOINT, or an answer that is not JSON.
    A fault of the tag search (a 503 tagSearchUnavailable), not of the model's output."""


# The tag search answers in well under a second; a lookup that takes longer is a fault.
TAG_SEARCH_TIMEOUT_SECONDS = float(os.getenv("TAG_SEARCH_TIMEOUT_SECONDS", "10"))

_CLIENTS = weakref.WeakKeyDictionary()  # event loop -> its HTTP client for the tag search


def new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(verify=TAG_SEARCH_VERIFY_TLS, timeout=TAG_SEARCH_TIMEOUT_SECONDS)


def tag_search_client() -> httpx.AsyncClient:
    """One HTTP client per event loop for every tag search call, so its connections are reused
    (a new client per lookup opened a new connection, and TLS handshake, each time)."""
    loop = asyncio.get_running_loop()
    client = _CLIENTS.get(loop)
    if client is None or client.is_closed:
        client = _CLIENTS[loop] = new_client()
    return client


async def close_tag_search_client() -> None:
    """Close this event loop's client (at shutdown)."""
    client = _CLIENTS.pop(asyncio.get_running_loop(), None)
    if client is not None:
        await client.aclose()


def tag_search_json(response):
    """The tag search's answer as JSON; one that is not JSON is the tag search's fault."""
    try:
        return response.json()
    except ValueError:
        raise TagSearchError("the tag search's answer is not JSON") from None


async def search_osm_tag(entity):
    """
    Query the OSM tag search service for an entity name and return IMR hints.

    Args:
        entity (str): Tag or concept to look up (e.g., 'restaurant', 'door color').

    Returns:
        dict | list: Parsed JSON response from the search endpoint.
    """
    if not SEARCH_ENDPOINT:
        raise TagSearchError("SEARCH_ENDPOINT is not set")
    params = {"word": entity, "limit": 1, "detail": False}
    r = await tag_search_client().get(url=SEARCH_ENDPOINT, params=params, headers=service_auth.auth_header("nlp"))
    r.raise_for_status()
    return tag_search_json(r)


async def fetch_color_bundles(color: str):
    """
    Fetch a color bundle (synonyms/hex variants) for a given color name.

    Args:
        color (str): Base color string (e.g., 'brown', 'green').

    Returns:
        dict: Parsed JSON containing `color_values` and related metadata.
    """
    if not COLOR_BUNDLE_SEARCH:
        raise TagSearchError("COLOR_BUNDLE_SEARCH is not set")
    params = {"color": color, "limit": 1, "detail": False}
    r = await tag_search_client().get(url=COLOR_BUNDLE_SEARCH, params=params, headers=service_auth.auth_header("nlp"))
    r.raise_for_status()
    return tag_search_json(r)


async def gather_in_order(*calls):
    """Run the calls at the same time and return their results in order; when any fails, the
    first failure (in order) is raised once all have finished, so none is left running."""
    results = await asyncio.gather(*calls, return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return results


VALUE_PLACEHOLDERS = ("***example***", "***numeric***")
ANY_VALUE = "***any***"


def is_placeholder(item):
    """Whether a tag filter of a bundle waits for a value: ***example***, ***numeric*** or
    ***any*** (in any case); a fixed value such as internet_access=wlan does not."""
    return (
        isinstance(item, dict)
        and "key" in item
        and str(item.get("value", "")).lower() in VALUE_PLACEHOLDERS + (ANY_VALUE,)
    )


# Other spellings of an operator the model writes, mapped to the symbol the IMR knows.
OPERATOR_SYNONYMS = {"==": "=", "===": "=", "eq": "=", "≥": ">=", "=>": ">=", "≤": "<=", "=<": "<=",
                     "gt": ">", "lt": "<", "ge": ">=", "le": "<="}
# A number with an optional count word ("10 floors"): group 1 is the number, group 2 the word.
COUNT_WORDS = re.compile(
    r"^\s*(-?\d+(?:[.,]\d+)?)\s*(floors?|stor(?:e)?ys?|stories|levels?|lanes?|seats?|people|persons?|places?)?\s*$",
    re.IGNORECASE)


def as_whole(number: str):
    """'10' → 10, '2.0' → 2; None when the text is not a whole number."""
    try:
        value = float(number.replace(",", "."))
    except ValueError:
        return None
    return int(value) if value.is_integer() else None


COUNT_KEYS = ("levels", "lanes", "floors", "seats", "capacity")


def is_count(item, value):
    """Whether a value is a count (whole steps), not a measure: by the tag key, or a count word."""
    key = str(item.get("key", "")).lower()
    match = COUNT_WORDS.match(str(value))
    return any(word in key for word in COUNT_KEYS) or bool(match and match.group(2))


def comparison(item, operator, value):
    """The operator and value of a filled filter, in the four operators the IMR knows.

    "==" is "=", ">=" of a count N (floors, levels, lanes) is "> N-1" and "<=" is "< N+1"; of a
    measure (height, length) ">" and "<" with the same value; a number never compares with "~"
    (height ~ 3 matched 30 and 130), and a count keeps no unit word ("10 floors" is 10). Length
    units stay: the query API converts them. Any other operator is left for the final IMR check,
    which names it.
    """
    operator = OPERATOR_SYNONYMS.get(operator.strip().lower(), operator.strip()) if operator else operator
    numeric = str(item.get("value", "")).lower() == "***numeric***"
    if numeric:
        match = COUNT_WORDS.match(value)
        if match:
            value = match.group(1)
        if operator == "~":
            operator = "="
    if operator in (">=", "<="):
        whole = as_whole(value) if is_count(item, value) else None
        if whole is not None:
            value = str(whole - 1 if operator == ">=" else whole + 1)
        # The IMR knows only > and <: a count moves by one (>= 3 is > 2), a measure keeps its value.
        operator = operator[0]
    return operator, value


def filled(item, operator, value):
    """A copy of a placeholder filter with the model's value (and operator, when it gave one)."""
    operator, value = comparison(item, operator, value)
    new_item = {**item, "value": value}
    if operator:
        new_item["operator"] = operator
    elif str(item.get("value", "")).lower() == "***numeric***" and new_item.get("operator") == "~":
        new_item["operator"] = "="
    return new_item


def waits_for_value(item):
    """Whether a tag filter waits for the model's value (***example*** or ***numeric***)."""
    return isinstance(item, dict) and str(item.get("value", "")).lower() in VALUE_PLACEHOLDERS


def with_brand(block, brand):
    """A filter block whose ***example*** leaves hold the brand, at any depth of and/or."""
    if isinstance(block, list):
        return [with_brand(item, brand) for item in block]
    if not isinstance(block, dict):
        return block
    if "key" in block:
        return {**block, "value": brand} if str(block.get("value", "")).lower() == "***example***" else block
    return {logic: with_brand(items, brand) if isinstance(items, list) else items
            for logic, items in block.items()}


def display_name_of(name):
    """The plural shown for an object; a brand is shown as written ("brand:H&M" is "H&M", not
    "h&ms")."""
    if name.startswith("brand:"):
        return name.replace("brand:", "", 1).strip()
    if not PLURAL_ENGINE.singular_noun(name):
        return PLURAL_ENGINE.plural_noun(name)
    return name


async def colour_values(colour: str) -> list:
    """The OSM values of a colour's bundle in the colour index, or the colour itself.

    The colour index has no "grey", "golden" or "turquoise", and answers a colour it does not
    know with null; reading `color_values` of that raised a TypeError, and the request failed
    after all retries. A colour the index does not know is searched as it is written, in lower
    case, as the frontend's chat conversion does (`chatQuery.server.ts`).
    """
    word = " ".join(str(colour).split()).lower()
    bundle = await fetch_color_bundles(word)
    values = bundle.get("color_values") if isinstance(bundle, dict) else None
    if isinstance(values, list) and values:
        return values
    return [word]


async def build_filters(node, warnings=None):
    """
    Build IMR-compatible filter blocks for a single parsed node.

    Workflow:
        1) Look up base filters for the node's name via `search_osm_tag`.
        2) Special-case brand entities (name starts with 'brand:') to inject
           the actual brand value in place of placeholders.
        3) If node has `properties`, look up property IMR blocks and merge them:
           - Respect explicit operators and values from the node properties.
           - Expand color properties via `fetch_color_bundles`.
           - Normalize into {"and": [...]} and {"or": [...]} structures.

    Args:
        node (dict): Parsed node with fields like:
            {
              "id": int,
              "name": str,
              "type": "nwr" | "cluster",
              "properties": [
                {"name": str, "operator": str, "value": Any}, ...
              ]
            }

    Returns:
        list[dict] | None: A list of filter dicts (e.g., [{"and": [...]}, ...]).
                           Returns None if no OSM results found.

    Raises:
        ValueError: When the property IMR block does not contain 'or' or 'and'.
    """
    node_name = node["name"]
    properties = node.get("properties") or []
    # The object and its properties are looked up at the same time.
    osm_results, *property_results = await gather_in_order(
        search_osm_tag(node_name), *(search_osm_tag(prop["name"]) for prop in properties))
    if len(osm_results) == 0:
        return None
    ent_filters = osm_results[0]["imr"]

    if node_name.startswith("brand:"):
        # The brand fills the bundle's ***example*** leaves, in an OR or an AND block (an AND
        # block raised a KeyError).
        brand_name = node_name.replace("brand:", "", 1).strip()
        ent_filters = [with_brand(item, brand_name) for item in ent_filters]

    processed_filters = []
    if len(ent_filters) > 0:
        if is_nested_list(ent_filters):
            processed_filters.extend(ent_filters[0])
        else:
            processed_filters.extend(ent_filters)

    if node.get("properties"):  # "properties:" left empty is no property
        node_flts = []

        node_flts.append(processed_filters[0])

        for node_flt, ent_property_imr in zip(node["properties"], property_results):
            ent_property = node_flt["name"]
            if not ent_property_imr or not ent_property_imr[0].get("imr"):
                # No tags for the property: it is left out and the user is told, as for an
                # object; it raised an IndexError, retried 10 times.
                if warnings is not None:
                    warnings.append(property_dropped_warning(node_name, ent_property))
                continue
            imr_block = ent_property_imr[0]["imr"][0]
            # An AND bundle stays AND: all its tags must hold (it was rewrapped as OR).
            if "or" in imr_block:
                logic = "or"
                ent_property_imr = imr_block["or"]
            elif "and" in imr_block:
                logic = "and"
                ent_property_imr = imr_block["and"]
            else:
                raise ValueError(
                    f"Neither 'or' nor 'and' found in IMR block: {imr_block}"
                )

            # a value from the model (an operator alone is not one)
            if node_flt.get("value") is not None and str(node_flt["value"]).strip() != "":
                # An operator the model left out (or empty): each tag keeps the bundle's own,
                # "~" for names, "=" for most.
                new_ent_operator = node_flt.get("operator") or None

                new_ent_value = str(node_flt["value"])
                if len(ent_property_imr) == 1:
                    ent_property_imr = ent_property_imr[0]
                    # Only a placeholder takes the model's value: a bundle's fixed tag
                    # ("wi-fi zone" = internet_access=wlan) stays as it is.
                    if is_placeholder(ent_property_imr):
                        ent_property_imr = filled(ent_property_imr, new_ent_operator, new_ent_value)
                        if ent_property_imr.get("key") == "opening_hours":
                            # a need the query API reads, or the tag's 24/7; else it cannot be searched
                            readable = opening_value(new_ent_value)
                            if readable is None:
                                if warnings is not None:
                                    warnings.append(property_dropped_warning(node_name, ent_property))
                                continue
                            ent_property_imr = {**ent_property_imr, "operator": "=", "value": readable}
                elif any(is_placeholder(_ent_prop) for _ent_prop in ent_property_imr):
                    new_ent_property_imr = []

                    if (
                        "colour" in ent_property_imr[0]["key"]
                        or "color" in ent_property_imr[0]["key"]
                    ):
                        color_values = await colour_values(new_ent_value)
                    else:
                        color_values = [new_ent_value]
                    # When the bundle waits for a value (***example***, ***numeric***), a
                    # "tag present" leaf (***any***) next to it stays as it is.
                    takes_value = (waits_for_value if any(waits_for_value(item) for item in ent_property_imr)
                                   else is_placeholder)
                    for number, color_value in enumerate(color_values):
                        for item in ent_property_imr:
                            if takes_value(item):
                                new_ent_property_imr.append(
                                    filled(item, new_ent_operator, color_value)
                                )
                            elif number == 0:
                                # a fixed tag of the bundle, kept once as it is
                                new_ent_property_imr.append(item)

                    # several colour values are alternatives, whatever the bundle's logic
                    new_ent_property_imr = {"or" if len(color_values) > 1 else logic: new_ent_property_imr}
                    ent_property_imr = new_ent_property_imr
                else:
                    new_ent_property_imr = {logic: ent_property_imr}
                    ent_property_imr = new_ent_property_imr
            else:
                # No value: the property means "has this tag". A placeholder left in the
                # filter would be searched as the literal text "***example***" and match
                # nothing, so it becomes ***any***, the query API's "tag present".
                ent_property_imr = {logic: [{**item, "value": ANY_VALUE} if waits_for_value(item) else item
                                            for item in ent_property_imr]}

            node_flts.append(ent_property_imr)

        processed_filters = [{"and": node_flts}]

    and_or_in_filters = False
    for processed_filter in processed_filters:
        if "and" in processed_filter:
            and_or_in_filters = True
            continue
        if "or" in processed_filter:
            and_or_in_filters = True
            continue

    if not and_or_in_filters:
        processed_filters = [{"and": processed_filters}]
    return processed_filters


NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
    "a couple": 2, "couple": 2, "a pair": 2, "pair": 2, "a few": 3, "few": 3, "several": 3,
}
DEFAULT_MIN_POINTS = 2  # as the frontend's chat conversion (chatQuery.server.ts)
DEFAULT_CLUSTER_DISTANCE = "100 m"  # the prompt's rule when no spacing is given


def first_of(node, *keys):
    """The value of the first key the node has, else None (the model writes either spelling)."""
    for key in keys:
        if key in node and node[key] is not None:
            return node[key]
    return None


# "at least 3", "min. 3", ">= 3", "3+", "3 or more" are 3; "more than 3", "> 3" are 4.
_AT_LEAST = re.compile(r"^(?:at\s+least|min(?:imum)?\.?|>=|≥|no\s+fewer\s+than|not\s+less\s+than)\s*(.+)$"
                       r"|^(.+?)\s*(?:\+|or\s+more|and\s+more|or\s+above)$")
_MORE_THAN = re.compile(r"^(?:more\s+than|over|>)\s*(.+)$")


def as_min_points(value):
    """minPoints as the whole number the IMR schema asks for: 3, 3.0, "3" and "three" are 3.

    A count the model wrote in words is read too: "at least 3", "3+" and "3 or more" are 3,
    "more than 3" is 4 (minPoints is the least number of objects; "at least 3" reached the
    final check unchanged and failed the request with a 422). Anything else is returned
    unchanged, so the final IMR check names it.
    """
    # bool is a subclass of int: it is returned as it is, so the final IMR check refuses it.
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text.isdigit():
            return int(text)
        try:
            number = float(text)
        except ValueError:
            if text in NUMBER_WORDS:
                return NUMBER_WORDS[text]
            least, more = _AT_LEAST.match(text), _MORE_THAN.match(text)
            if least or more:
                count = as_min_points((least.group(1) or least.group(2)) if least else more.group(1))
                if isinstance(count, int) and not isinstance(count, bool):
                    return count if least else count + 1
            return value
        return int(number) if number.is_integer() else value
    return value


def as_distance(value):
    """maxDistance as "<number> <unit>": a bare number is metres, as the query API reads it."""
    return clean_distance(value)


def cluster_fields(node, relations=None):
    """minPoints and maxDistance of a cluster node, or None for a plain (nwr) node.

    The prompt writes `minPoints` and `maxDistance`; the code used to read only `minpoints`
    and `maxdistance`, so every cluster became a plain search. Both spellings are read, and
    `type: cluster` is honoured. Missing values follow the prompt's rules: the spacing is the
    distance of a relation of the cluster, else 100 m; the count is 2.
    """
    min_points = first_of(node, "minPoints", "minpoints", "min_points", "minPts")
    max_distance = first_of(node, "maxDistance", "maxdistance", "max_distance")
    if node.get("type") != "cluster" and min_points is None:
        return None
    if max_distance is None or (isinstance(max_distance, str) and not max_distance.strip()):
        max_distance = next(
            (
                rel["value"]
                for rel in relations or []
                if isinstance(rel, dict)
                and node.get("id") in (rel.get("source"), rel.get("target"))
                and rel.get("value") not in (None, "")
            ),
            DEFAULT_CLUSTER_DISTANCE,
        )
    if min_points is None:
        min_points = DEFAULT_MIN_POINTS
    return {"minPoints": as_min_points(min_points), "maxDistance": as_distance(max_distance)}


def unique_names(nodes):
    """Nodes with names the query API accepts: a second "bakery" is "bakery 2".

    The query API rejects two nodes of the same name (duplicateNodeNames), which the model writes
    for "a bakery next to another bakery" or "either a McDonald's or a Burger King"
    (restaurant, restaurant). The first keeps its name; display names stay as they are.
    """
    taken = {str(node["name"]).lower() for node in nodes}
    seen = set()
    for node in nodes:
        name = str(node["name"])
        if name.lower() in seen:
            number = 2
            while f"{name} {number}".lower() in taken:
                number += 1
            node["name"] = f"{name} {number}"
            taken.add(node["name"].lower())
        seen.add(node["name"].lower())
    return nodes


NOTHING_TO_SEARCH = {
    "type": "nothingToSearch",
    "message": "This request needs something map data does not hold (such as travel times, how late "
               "something is open, prices or statistics), so there is nothing to search. Try asking for places "
               "and how they lie to each other.",
}


def property_dropped_warning(object_name, name):
    """What the user is told about a property left out of the search."""
    return {"type": "propertyDropped", "object": object_name, "name": name,
            "message": f'No OpenStreetMap tags were found for "{name}", so the search for '
                       f'"{display_name_of(object_name)}" does not use it.'}


def dropped_warning(name, relations):
    """What the user is told about an object left out of the search."""
    what = f'"{name}"' if name else "an object without a name"
    message = f"No OpenStreetMap tags were found for {what}, so it was left out of the search"
    if relations == 1:
        message += ", with its relation to another object"
    elif relations > 1:
        message += f", with its {relations} relations to other objects"
    return {"type": "objectDropped", "name": name, "relationsDropped": relations,
            "message": message + "."}


async def adopt_generation(parsed_result):
    """
    Convert a parsed IMR-like structure into the final graph shape used downstream.

    Transformations:
        - Normalize `area` (drop 'value' for bbox).
        - Rename top-level 'entities' to 'nodes', and enrich each node with:
            * filters built by `build_filters`
            * pluralized `display_name` (unless already plural or brand-prefixed)
            * node type: 'cluster' when the node says `type: cluster` or gives
              `minPoints` (either spelling, see `cluster_fields`), else 'nwr'
        - Convert 'relations' to 'edges', normalizing type 'dist' -> 'distance'.

    Args:
        parsed_result (dict): Parsed YAML/JSON structure containing at least:
            {
              "area": {"type": "bbox" | "...", ...},
              "entities": [ { "id": int, "name": str, "type": "nwr", ... }, ... ],
              "relations": [ ... ]  # optional
            }

    Returns:
        dict: {"imr": the transformed result with 'nodes' and optional 'edges', "display": ...,
               "warnings": one {"type": "objectDropped", "name", "relationsDropped", "message"}
               per object left out because the tag search found nothing for it; its
               relations are left out too, so the query API can still run the rest}.

    Raises:
        AdoptFuncError: Wraps ValueError/IndexError/KeyError/TypeError with context.
    """
    if not parsed_result:
        raise AdoptFuncError("Parsed result is None or empty - YAML parsing likely failed. Check model output and YAML format.")
    display = []
    dropped = []  # (id, name) of the objects left out of the search
    property_warnings = []  # properties left out because no tags were found for them
    try:
        if "area" not in parsed_result:
            parsed_result["area"] = {"type": "bbox"}
        area = parsed_result["area"]
        if area["type"] == "bbox":
            if "value" in area:
                del area["value"]

        if "filter" in parsed_result:
            parsed_result["entities"] = parsed_result.pop("filter")

        # "entities:" left empty or out: nothing to search, as "entities: []"
        parsed_result["nodes"] = parsed_result.pop("entities", None) or []

        for position, node in enumerate(parsed_result["nodes"]):
            if "name" in node and not (isinstance(node["name"], str) and node["name"].strip()):
                # "name:" left empty (None) or not a text: the model's fault, a 502 like an
                # unreadable answer; it was an AttributeError, a 500.
                raise AdoptFuncError(f"object {node.get('id', position)} has an empty name")
            if "name" not in node and "type" in node:
                node["name"] = node["type"]
        searched = [node for node in parsed_result["nodes"] if "name" in node]
        # Every object's lookups at the same time; warnings and results stay in the
        # objects' order.
        node_warnings = [[] for _ in searched]
        all_filters = await gather_in_order(
            *(build_filters(node, warnings) for node, warnings in zip(searched, node_warnings)))
        for warnings in node_warnings:
            property_warnings.extend(warnings)
        # Keyed by object identity: a node may lack an `id`.
        filters_of = {id(node): node_filters for node, node_filters in zip(searched, all_filters)}

        # A node the model wrote without `id` is known to the relations by its position, as the
        # prompt numbers objects from 0, unless another node has that id; its relations were
        # kept when it was dropped, and the query API then rejected the whole query.
        given_ids = [node.get("id") for node in parsed_result["nodes"]]

        def id_of(position, node):
            if node.get("id") is not None:
                return node["id"]
            return position if position not in given_ids else None

        processed_nodes = []
        for position, node in enumerate(parsed_result["nodes"]):
            if id(node) not in filters_of:
                print("A node has not the required name field and no type to use as fallback!")  # no text: decision I
                dropped.append((id_of(position, node), None))
                continue
            node_filters = filters_of[id(node)]
            display_name = display_name_of(node["name"])

            if node_filters:
                # Only objects that are searched are listed (a dropped one was listed too).
                display.append({
                    "name": node["name"],
                    "display_name": display_name,
                    "display_props": node.get("properties") or [],
                })
                cluster = cluster_fields(node, parsed_result.get("relations"))
                if cluster is not None:
                    processed_nodes.append(
                        {
                            "id": node["id"],
                            "type": "cluster",
                            "maxDistance": cluster["maxDistance"],
                            "minPoints": cluster["minPoints"],
                            "filters": node_filters,
                            "name": node["name"],
                            "display_name": display_name,
                        }
                    )
                else:
                    processed_nodes.append(
                        {
                            "id": node["id"],
                            "type": "nwr",
                            "filters": node_filters,
                            "name": node["name"],
                            "display_name": display_name,
                        }
                    )
            else:
                dropped.append((id_of(position, node), node["name"]))

        parsed_result["nodes"] = unique_names(processed_nodes)

        rels = parsed_result.pop("relations", None)
        dropped_ids = {node_id for node_id, _ in dropped if node_id is not None}
        relations_dropped = {node_id: 0 for node_id in dropped_ids}
        if rels is not None:
            kept_rels = []
            for rel in rels:
                ends = [end for end in (rel.get("source"), rel.get("target")) if end in dropped_ids]
                if ends:
                    # A relation to an object that is left out cannot be searched; the query
                    # API would reject the whole query.
                    for end in set(ends):
                        relations_dropped[end] += 1
                    continue
                if rel.get("type") == "dist":
                    rel["type"] = "distance"
                if rel.get("type") == "distance" and "value" in rel:
                    # "1,100 m", "50 feet", "2 kilometres" as "1100 m", "50 ft", "2 km"
                    rel["value"] = clean_distance(rel["value"])
                kept_rels.append(rel)
            parsed_result["edges"] = kept_rels

    except (ValueError, IndexError, KeyError, TypeError) as e:
        raise AdoptFuncError(f"Error in Adopt Generation: {e}")

    warnings = [dropped_warning(name, relations_dropped.get(node_id, 0)) for node_id, name in dropped]
    warnings += property_warnings
    if not parsed_result.get("nodes") and not dropped:
        # The model found nothing to search: a request map data cannot answer.
        warnings.append(NOTHING_TO_SEARCH)
    all_result = {"imr": parsed_result, "display": display, "warnings": warnings}
    return all_result
