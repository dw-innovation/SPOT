"""The chat's query into the website's search (the IMR): `frontend/src/lib/chatQuery.server.ts` in Python.

The chat returns entities and properties by name only ("cafe", "cuisine = italian"); the OSM filters are looked up in SPOT's
tag search, as the NLP does in `adopt_generation`. The lookups are plain calls into `spot_api.tagsearch` (no HTTP), run in
threads at the same time, each ending at the tag search's own limit or at what is left of the request's budget, whichever is
first. A tag search that fails, is slow or does not answer is `TagSearchUnavailable` (the route's 503), a name it finds
nothing for is `ChatQueryConversionError` (the route's 400). The answer is the same dict as the website's, key by key.
"""

from __future__ import annotations

import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any, Callable

from . import pluralize
from .colour_bundles import COLOUR_BUNDLES

DEFAULT_UPSTREAM_TIMEOUT_MS = 50_000
DEFAULT_TAG_SEARCH_TIMEOUT_MS = 10_000
# One time budget for a route that calls the chat and then the tag search: they share it, so together they end before the
# platform's 60 s whatever each one's own limit is.
ROUTE_BUDGET_MS = 55_000
# The first lookup loads the sentence transformer (the old tag search did that at its start): it may take this long.
COLD_TIMEOUT_MS = 60_000
MAX_WORD_CHARS = 200  # the tag search's own limit (a longer word was its 422)


class ChatQueryConversionError(Exception):
    """A name the tag search knows no OSM tags for (the route's 400)."""


class TagSearchUnavailable(Exception):
    """The tag search could not answer (down, slow, a wrong answer): a 503, not a fault of the model."""


def positive_int(raw: str | None, fallback: int) -> int:
    """`positiveInt`: a whole number above zero as `Number()` reads it, else the fallback."""
    try:
        value = float((raw or "").strip()) if (raw or "").strip() else 0.0
    except ValueError:
        return fallback
    return int(value) if math.isfinite(value) and value == int(value) and value > 0 else fallback


def upstream_timeout_ms(env) -> int:
    return positive_int(env.get("UPSTREAM_TIMEOUT_MS"), DEFAULT_UPSTREAM_TIMEOUT_MS)


def tag_search_timeout_ms(env) -> int:
    return positive_int(env.get("TAG_SEARCH_TIMEOUT_MS"), DEFAULT_TAG_SEARCH_TIMEOUT_MS)


def ms_left(deadline: float, now: float | None = None) -> float:
    """The milliseconds until `deadline` (a `time.time() * 1000` value), at least 0."""
    return max(0.0, deadline - (time.time() * 1000 if now is None else now))


# --- the lookups -------------------------------------------------------------------------------------------------------

_pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="web-tags")       # the calls into the tag search
_lookups = ThreadPoolExecutor(max_workers=16, thread_name_prefix="web-lookup")  # one per word, each waits for a call
_warm = threading.Event()


def _in_process_search(word: str, limit: int) -> list[dict]:
    from .. import tagsearch
    return tagsearch.search(word, limit)


class TagSearcher:
    """One word at a time: `search(word)` is what `searchTag` was. `call` is the tag search (a test puts its own here)."""

    def __init__(self, env, call: Callable[[str, int], list] | None = None, clock: Callable[[], float] = time.time) -> None:
        self.env, self.call, self.clock = env, call or _in_process_search, clock
        self.warm = _warm if call is None else threading.Event()

    def search(self, word: str, deadline: float | None = None) -> list:
        own = tag_search_timeout_ms(self.env)
        wait = own if deadline is None else min(own, ms_left(deadline, self.clock() * 1000))
        if not self.warm.is_set() and deadline is not None:  # the model is loaded by this very call
            wait = max(wait, min(COLD_TIMEOUT_MS, ms_left(deadline, self.clock() * 1000)))
        elif not self.warm.is_set():
            wait = max(wait, COLD_TIMEOUT_MS)
        if wait <= 0:
            raise TagSearchUnavailable("The time for this request ran out before the tag search was asked")
        if len(" ".join(word.split())) > MAX_WORD_CHARS:
            raise TagSearchUnavailable("Tag search failed (422)")
        future = _pool.submit(self.call, word, 1)
        try:
            found = future.result(timeout=wait / 1000)
        except FutureTimeout:
            raise TagSearchUnavailable("Tag search did not answer: TimeoutError") from None
        except Exception as exc:  # noqa: BLE001 - the index down, the model missing, a search that failed
            from ..tagsearch.search_ops import SearchFailed
            raise TagSearchUnavailable("Tag search failed (%d)" % (503 if isinstance(exc, SearchFailed) else 500)) from None
        self.warm.set()
        if not isinstance(found, list):
            raise TagSearchUnavailable("Tag search answered something that is not JSON")
        return found


# --- colours -----------------------------------------------------------------------------------------------------------

COLOUR_SPELLINGS = {"grey": "gray", "greyish": "grayish", "colour": "color", "aluminium": "aluminum"}


def normalise_colour(colour: str) -> str:
    """A colour as the bundles write their descriptors: lower case, hyphens and underscores as spaces, single spaces,
    "grey" as "gray"."""
    words = [w for w in re.split(r"\s+", re.sub(r"[-_]", " ", colour.lower())) if w]
    return " ".join(COLOUR_SPELLINGS.get(w, w) for w in words)


def colour_values(colour: str) -> list[str]:
    """The OSM colour values of a colour: its bundle's, found by the normalised colour or else by its last word ("dark
    grey" finds gray); a colour no bundle knows is searched as written, in lower case."""
    key = colour.strip().lower()
    normalised = normalise_colour(colour)
    words = normalised.split(" ")
    candidates = [normalised, words[-1]] if len(words) > 1 else [normalised]
    for candidate in candidates:
        for bundle in COLOUR_BUNDLES:
            if candidate in bundle["descriptors"]:
                return list(bundle["values"])
    return [key]


# --- the conversion ----------------------------------------------------------------------------------------------------

def _is_filter(node: Any) -> bool:
    return isinstance(node, dict) and "key" in node


def _first(results: list) -> Any:
    return results[0] if results else None


class Converter:
    """One conversion: the lookups are made first, all at once, then the query is read with them."""

    def __init__(self, searcher: TagSearcher, deadline: float | None) -> None:
        self.searcher, self.deadline = searcher, deadline
        self.found: dict[str, Any] = {}

    def prefetch(self, query: dict) -> None:
        words: list[str] = []
        for entity in query.get("entities") or []:
            words.append(entity["name"])
            words.extend(entity.get("alternatives") or [])
            words.extend(p["name"] for p in entity.get("properties") or [])
        futures = {}
        for word in dict.fromkeys(words):
            futures[word] = _lookups.submit(self._lookup, word)
        for word, future in futures.items():
            self.found[word] = future.result()

    def _lookup(self, word: str):
        try:
            return ("ok", self.searcher.search(word, self.deadline))
        except Exception as exc:  # noqa: BLE001 - read when the conversion reaches the word
            return ("error", exc)

    def search(self, word: str) -> list:
        state, value = self.found[word]
        if state == "error":
            raise value
        return value

    def property_filter(self, prop: dict) -> dict:
        result = _first(self.search(prop["name"]))
        imr = result.get("imr") if isinstance(result, dict) else None
        block = _first(imr or [])
        if not block:
            raise ChatQueryConversionError("No OSM tags found for the property '%s'" % prop["name"])
        nodes = block["or"] if "or" in block else block["and"] if "and" in block else [block]
        tags = [node for node in nodes if _is_filter(node)]
        if "operator" not in prop:
            return {"or": tags}
        operator = prop["operator"] or "="
        value = prop["value"] if prop.get("value") is not None else ""
        if len(tags) == 1:
            return {**tags[0], "operator": operator, "value": value}
        is_colour = bool(tags) and "colour" in tags[0].get("key", "")
        values = colour_values(value) if is_colour else [value]
        return {"or": [{**tag, "operator": operator, "value": v} for v in values for tag in tags]}

    def filters_of_name(self, name: str) -> list:
        result = _first(self.search(name))
        imr = result.get("imr") if isinstance(result, dict) else None
        if not imr:
            raise ChatQueryConversionError("No OSM tags found for '%s'" % name)
        return imr

    @staticmethod
    def as_one_node(filters: list) -> Any:
        return filters[0] if len(filters) == 1 else {"and": filters}

    def build_filters(self, entity: dict) -> list:
        filters = self.filters_of_name(entity["name"])
        if entity.get("alternatives"):
            others = [self.filters_of_name(name) for name in entity["alternatives"]]
            filters = [{"or": [self.as_one_node(filters), *[self.as_one_node(o) for o in others]]}]
        if entity["name"].startswith("brand:"):
            brand = entity["name"].replace("brand:", "", 1)
            filters = [
                {"or": [{**sub, "value": brand} if _is_filter(sub) and sub.get("value") == "***example***" else sub
                        for sub in item["or"]]}
                if isinstance(item, dict) and item.get("or") else item
                for item in filters]
        if entity.get("properties"):
            property_filters = [self.property_filter(p) for p in entity["properties"]]
            return [{"and": [filters[0], *property_filters]}]
        has_logic = any(isinstance(f, dict) and ("and" in f or "or" in f) for f in filters)
        return filters if has_logic else [{"and": filters}]


def display_name(name: str) -> str:
    plural = pluralize.plural(name) if pluralize.is_singular(name) else name
    return re.sub(r"^brand:", "", plural)


def unique_node_names(nodes: list[dict]) -> list[dict]:
    """The query API rejects two nodes of the same name (`duplicateNodeNames`), which the chat writes for "a bakery next to
    another bakery" or alternatives: the second becomes "bakery 2", the next free number after that; case does not count."""
    taken = {node["name"].lower() for node in nodes}
    seen: set[str] = set()
    out = []
    for node in nodes:
        name = node["name"]
        if name.lower() in seen:
            number = 2
            while ("%s %d" % (node["name"], number)).lower() in taken:
                number += 1
            name = "%s %d" % (node["name"], number)
            taken.add(name.lower())
        seen.add(name.lower())
        out.append(node if name == node["name"] else {**node, "name": name})
    return out


def chat_area_to_spot_area(area: dict) -> dict:
    """The chat's area as an imr.v2 area by name, before it is looked up (a place, a circle, a band along a line, several
    places, or the map view, whose box comes later)."""
    kind = area.get("type")
    if kind == "area":
        return {"type": "area", "value": area["value"], **({"part": area["part"]} if area.get("part") else {})}
    if kind in ("circle", "along"):
        return {"type": kind, "value": area["value"], "radius": area["radius"]}
    if kind == "areas":
        return {"type": "areas", "areas": [{"type": "area", "value": value} for value in area["values"]]}
    return {"type": "bbox", "bbox": []}


def chat_query_to_spot_query(query: dict, searcher: TagSearcher, deadline: float | None = None) -> dict:
    """`chatQueryToSpotQuery`: raises `ChatQueryConversionError` or `TagSearchUnavailable`."""
    area = chat_area_to_spot_area(query["area"])
    converter = Converter(searcher, deadline)
    converter.prefetch(query)
    nodes = []
    for entity in query["entities"]:
        names = [entity["name"], *(entity.get("alternatives") or [])]
        common = {
            "id": entity["id"],
            "name": entity["name"],
            "display_name": " or ".join(display_name(n) for n in names),
            "filters": converter.build_filters(entity),
            **({"size": entity["size"]} if entity.get("size") else {}),
            **({"top": entity["top"]} if entity.get("top") is not None and entity["top"] not in (False, 0, "") else {}),
        }
        if entity.get("type") == "cluster":
            max_distance = entity.get("maxDistance")
            min_points = entity.get("minPoints")
            nodes.append({**common, "type": "cluster", "minPoints": 2 if min_points is None else min_points,
                          "maxDistance": "" if max_distance is None else max_distance})
        else:
            nodes.append({**common, "type": "nwr"})
    return {"area": area, "nodes": unique_node_names(nodes), "edges": list(query.get("relations") or [])}
