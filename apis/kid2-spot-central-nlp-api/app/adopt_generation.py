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


async def build_filters(node):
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
        brand_name = node_name.replace("brand:", "")
        ent_filters = [
            {
                "or": [
                    {
                        **sub_item,
                        "value": brand_name
                        if sub_item["value"] == "***example***"
                        else sub_item["value"],
                    }
                    for sub_item in item["or"]
                ]
            }
            for item in ent_filters
        ]

    processed_filters = []
    if len(ent_filters) > 0:
        if is_nested_list(ent_filters):
            processed_filters.extend(ent_filters[0])
        else:
            processed_filters.extend(ent_filters)

    if "properties" in node:
        node_flts = []

        node_flts.append(processed_filters[0])

        for node_flt, ent_property_imr in zip(node["properties"], property_results):
            ent_property = node_flt["name"]
            ent_property_imr = await search_osm_tag(ent_property)
            imr_block = ent_property_imr[0]["imr"][0]
            if "or" in imr_block:
                ent_property_imr = imr_block["or"]
            elif "and" in imr_block:
                ent_property_imr = imr_block["and"]
            else:
                raise ValueError(
                    f"Neither 'or' nor 'and' found in IMR block: {imr_block}"
                )

            if "operator" in node_flt:
                new_ent_operator = node_flt["operator"]
                if len(new_ent_operator) == 0:
                    new_ent_operator = "="

                new_ent_value = str(node_flt["value"])
                if len(ent_property_imr) == 1:
                    ent_property_imr = ent_property_imr[0]
                    ent_property_imr["operator"] = new_ent_operator
                    ent_property_imr["value"] = new_ent_value
                elif any(
                    _ent_prop["value"] in ["***example***"]
                    for _ent_prop in ent_property_imr
                ) or any(
                    _ent_prop["value"] in ["***numeric***"]
                    for _ent_prop in ent_property_imr
                ):
                    new_ent_property_imr = []

                    if (
                        "colour" in ent_property_imr[0]["key"]
                        or "color" in ent_property_imr[0]["key"]
                    ):
                        color_values = (await fetch_color_bundles(new_ent_value))[
                            "color_values"
                        ]
                        for color_value in color_values:
                            for item in ent_property_imr:
                                new_item = item.copy()
                                new_item["operator"] = new_ent_operator
                                new_item["value"] = color_value
                                new_ent_property_imr.append(new_item)
                    else:
                        for item in ent_property_imr:
                            item["operator"] = new_ent_operator
                            item["value"] = new_ent_value
                            new_ent_property_imr.append(item)

                    new_ent_property_imr = {"or": new_ent_property_imr}
                    ent_property_imr = new_ent_property_imr
                else:
                    new_ent_property_imr = {"or": ent_property_imr}
                    ent_property_imr = new_ent_property_imr
            else:
                if isinstance(ent_property_imr, list):
                    new_ent_property_imr = {"or": ent_property_imr}
                    ent_property_imr = new_ent_property_imr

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


async def adopt_generation(parsed_result):
    """
    Convert a parsed IMR-like structure into the final graph shape used downstream.

    Transformations:
        - Normalize `area` (drop 'value' for bbox).
        - Rename top-level 'entities' to 'nodes', and enrich each node with:
            * filters built by `build_filters`
            * pluralized `display_name` (unless already plural or brand-prefixed)
            * node type: 'nwr' or 'cluster' if `minpoints` is provided
        - Convert 'relations' to 'edges', normalizing type 'dist' -> 'distance'.

    Args:
        parsed_result (dict): Parsed YAML/JSON structure containing at least:
            {
              "area": {"type": "bbox" | "...", ...},
              "entities": [ { "id": int, "name": str, "type": "nwr", ... }, ... ],
              "relations": [ ... ]  # optional
            }

    Returns:
        dict: The transformed result with 'nodes' and optional 'edges'.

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
        for node in parsed_result["nodes"]:
            if "name" not in node:
                if "type" in node:
                    node["name"] = node["type"]
                else:
                    print(f"{node} has not the required name field and no type to use as fallback!")
                    continue
            if not PLURAL_ENGINE.singular_noun(node["name"]):
                display_name = PLURAL_ENGINE.plural_noun(node["name"])
            else:
                display_name = node["name"]

            if display_name.startswith("brand:"):
                display_name = display_name.replace("brand:", "")

            display_item = {
                "name": node["name"],
                "display_name": display_name,
                "display_props": node["properties"] if "properties" in node else [],
            }
            display.append(display_item)

            node_filters = await build_filters(node)

            if node_filters:
                if "minpoints" in node:
                    processed_nodes.append(
                        {
                            "id": node["id"],
                            "type": "cluster",
                            "maxDistance": node["maxdistance"],
                            "minPoints": node["minpoints"],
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

        parsed_result["nodes"] = processed_nodes

        if "relations" in parsed_result:
            rels = parsed_result.pop("relations")
            for rel in rels:
                if rel.get("type") == "dist":
                    rel["type"] = "distance"
            parsed_result["edges"] = rels

    except (ValueError, IndexError, KeyError, TypeError) as e:
        raise AdoptFuncError(f"Error in Adopt Generation: {e}")

    all_result = {"imr": parsed_result, "display": display}
    return all_result
