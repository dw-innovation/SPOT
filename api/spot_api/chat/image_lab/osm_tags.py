"""Match a real OSM element's tags against SPOT's bundle table (the opposite direction of
`image_lab.osm_check.overpass_filters`, which turns a bundle's tags into an Overpass filter):
given one element's tags, which bundle(s) does it belong to?

Each bundle's `tags` cell is a comma-separated list of alternatives, each one or more `key=value`
/ `key=***any***` / `key>N` / `key<N` conditions joined by `" AND "`, and a key or value may itself
be a `["a"|"b"|...]` list (five rows; the query's own OR). `key~value` is a substring match except
`key~***example***`, which marks a free-text property and matches nothing here. This covers every
condition in the sheet (checked against all 932 rows): no row's cell fails to parse.

An index from each condition's first key to the alternatives that start with it keeps element
matching fast (checked: about 3,500 elements against 865 core bundles' ~1,560 alternatives in well
under a second, against ~10s unindexed), since `image_lab.diagnose` matches tens of thousands of
ground-truth elements across 60 images.
"""

from __future__ import annotations

import csv
import os
import re
from functools import lru_cache
from pathlib import Path

_COND_RE = re.compile(r'^(?P<key>\[.+\]|[\w:\-]+)\s*(?P<op>=|~|>|<)\s*(?P<value>.+)$', re.S)
_LIST_RE = re.compile(r'^\[(?P<items>.+)\]$')

Cond = tuple[tuple[str, ...], str, str]          # (keys, operator, raw value)
Alt = tuple[int, tuple[Cond, ...]]               # (bundle index, its AND-conditions)


def value_parts(spec: str) -> list[str]:
    """A plain value as itself, a `["a"|"b"]` list as its items (quotes stripped)."""
    spec = spec.strip()
    match = _LIST_RE.match(spec)
    if not match:
        return [spec]
    return [p.strip().strip('"') for p in match.group("items").split("|")]


def parse_condition(cond: str) -> Cond | None:
    """One `key=value` / `key~value` / `key>N` / `key<N` condition (key or value may be a bracket
    list); `None` if it does not parse (none in the sheet today, kept defensive)."""
    cond = cond.strip()
    match = _COND_RE.match(cond)
    if not match:
        return None
    return tuple(value_parts(match.group("key"))), match.group("op"), match.group("value").strip()


def parse_alternative(alt: str) -> tuple[Cond, ...] | None:
    """One comma-separated alternative's `AND`-joined conditions; `None` if any fails to parse."""
    conds = []
    for part in alt.split(" AND "):
        part = part.strip()
        if not part:
            continue
        cond = parse_condition(part)
        if cond is None:
            return None
        conds.append(cond)
    return tuple(conds) if conds else None


def _condition_matches(cond: Cond, tags: dict) -> bool:
    keys, op, value = cond
    for key in keys:
        raw = tags.get(key)
        if raw is None:
            continue
        if op == "=":
            if value == "***any***" or any(str(raw) == v for v in value_parts(value)):
                return True
        elif op == "~":
            if value == "***example***":          # a free-text property placeholder, never matches
                continue
            if any(v.casefold() in str(raw).casefold() for v in value_parts(value)):
                return True
        elif op in ("<", ">"):
            try:
                number, threshold = float(raw), float(value)
            except ValueError:
                continue
            if (op == ">" and number > threshold) or (op == "<" and number < threshold):
                return True
    return False


class BundleTagIndex:
    """Every core bundle's tag alternatives, indexed by each alternative's first condition's
    key(s) so `bundles_for` only checks the alternatives an element's own tags could satisfy."""

    def __init__(self, rows: list[tuple[int, str]]):
        self.alts: dict[int, Alt] = {}
        self.by_key: dict[str, set[int]] = {}
        alt_id = 0
        for bundle, cell in rows:
            for alt_text in str(cell or "").split(","):
                conds = parse_alternative(alt_text)
                if not conds:
                    continue
                self.alts[alt_id] = (bundle, conds)
                for key in conds[0][0]:
                    self.by_key.setdefault(key, set()).add(alt_id)
                alt_id += 1

    def bundles_for(self, tags: dict) -> set[int]:
        """Every bundle index at least one of whose alternatives is fully satisfied by `tags`."""
        candidates: set[int] = set()
        for key in tags:
            candidates |= self.by_key.get(key, set())
        hits = set()
        for alt_id in candidates:
            bundle, conds = self.alts[alt_id]
            if all(_condition_matches(cond, tags) for cond in conds):
                hits.add(bundle)
        return hits


@lru_cache(maxsize=1)
def _sheet_rows() -> list[dict]:
    from spot_api.chat.descriptors import DATA_DIR

    path = Path(os.getenv("SPOT_BUNDLES_PATH", DATA_DIR / "SPOT_OSM-tag-bundles.csv"))
    with open(path, newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


@lru_cache(maxsize=1)
def get_index() -> BundleTagIndex:
    """The default sheet's core bundles, indexed once (cached; `SPOT_BUNDLES_PATH` changes it)."""
    rows = _sheet_rows()
    core = [(i, r["tags"]) for i, r in enumerate(rows) if "core" in str(r.get("core/prop") or "core")]
    return BundleTagIndex(core)


def display_name(bundle: int) -> str:
    """The bundle's first descriptor, for reporting."""
    names = str(_sheet_rows()[bundle].get("descriptors") or "").split("|")
    return names[0].strip() if names and names[0].strip() else f"bundle {bundle}"
