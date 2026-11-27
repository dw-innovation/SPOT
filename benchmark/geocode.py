"""Area names to search areas, from recorded Nominatim answers.

The frontend looks an area name up in Nominatim (`fetchAreas` in src/lib/apiServices.ts: `q`,
`format=json`, `polygon_geojson=1`, `accept-language=en`, `addressdetails=1`), turns the answers
into candidates (`areaCandidates` in src/lib/geocoding.ts, mirrored here) and takes the first
(`NamedArea.tsx`): its `display_name` becomes the area's value and its outline the area's
geometry. No candidates means the "noLocations" error. The candidates are the answers whose
geometry is a Polygon or MultiPolygon, in Nominatim's order, with two additions: a settlement
that Nominatim ranks above every outline but knows only as a point (Athens in Greece) is looked
up once more by the next part of its address and its country, and that outline goes first when
it contains the point; a name that ends in a country keeps only the candidates there.

Runs read the answers only from the cache, so they repeat exactly; a name that is not in the
cache is a harness error (`GeocodeCacheMiss`), never a silent lookup. `python -m e2e geocode`
records names once: at most one request per second, IPv4, a generic User-Agent.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import unicodedata
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import net

NOMINATIM = "https://nominatim.openstreetmap.org/search"
PARAMS = {"format": "json", "polygon_geojson": "1", "accept-language": "en", "addressdetails": "1"}
AREA_TYPES = ("Polygon", "MultiPolygon")
SETTLEMENT_CLASSES = ("place", "boundary")
MAX_FOLLOW_UPS = 2


class GeocodeCacheMiss(Exception):
    """An area name that was never recorded: run `python -m e2e geocode <name>`."""


def normalise(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip()).casefold()


def cache_key(name: str) -> str:
    return hashlib.sha1(normalise(name).encode()).hexdigest()


@dataclass
class Area:
    key: str                  # cache file stem; rows refer to the geometry by it
    display_name: str
    geometry: dict
    osm: str                  # e.g. "relation/62508"
    candidates: int           # areas Nominatim offered (the frontend shows them in a list)


def is_area(result: dict) -> bool:
    return (result.get("geojson") or {}).get("type") in AREA_TYPES


def _fold(text) -> str:
    return unicodedata.normalize("NFC", str(text or "")).strip().casefold()


def _parts(result: dict) -> list[str]:
    return [p.strip() for p in str(result.get("display_name") or "").split(",") if p.strip()]


def follow_up_query(result: dict) -> str | None:
    """The second lookup of a settlement point (`followUpQuery` in the frontend)."""
    if is_area(result) or result.get("class") not in SETTLEMENT_CLASSES:
        return None
    parts = _parts(result)
    if len(parts) < 3:
        return None
    name = _fold(result.get("name") or parts[0])
    nxt = next((p for p in parts[1:-1] if not re.search(r"\d", p) and _fold(p) != name), None)
    return f"{nxt}, {parts[-1]}" if nxt else None


def _in_ring(x: float, y: float, ring: list) -> bool:
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def contains_point(area: dict, result: dict) -> bool:
    try:
        x, y = float(result["lon"]), float(result["lat"])
    except (KeyError, TypeError, ValueError):
        return False
    geometry = area["geojson"]
    polygons = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
    return any(_in_ring(x, y, [tuple(p[:2]) for p in rings[0]])
               and not any(_in_ring(x, y, [tuple(p[:2]) for p in hole]) for hole in rings[1:])
               for rings in polygons if rings)


def _countries(result: dict) -> list[str]:
    address = result.get("address")
    values = [address.get("country"), address.get("country_code")] if address else _parts(result)[-1:]
    return [_fold(v) for v in values if v]


def in_country(query: str, candidates: list[dict]) -> list[dict]:
    """Only the candidates in the country a name ends with, if any is there (`inCountry`)."""
    parts = [_fold(p) for p in query.split(",") if _fold(p)]
    if len(parts) < 2:
        return candidates
    kept = [c for c in candidates if parts[-1] in _countries(c)]
    return kept or candidates


def area_candidates(query: str, results: list[dict], search) -> list[dict]:
    """The search areas for a name, most likely first (`areaCandidates` in the frontend).
    `search(q)` gives the answers of the second lookup."""
    first = next((i for i, r in enumerate(results) if is_area(r)), len(results))
    resolved, follow_ups = [], 0
    for result in results[:first]:
        q = follow_up_query(result)
        if not q or follow_ups >= MAX_FOLLOW_UPS:
            continue
        follow_ups += 1
        outline = next((a for a in search(q) if is_area(a) and contains_point(a, result)), None)
        if outline:
            resolved.append(outline)
    seen, candidates = set(), []
    for c in resolved + [r for r in results if is_area(r)]:
        key = (c.get("osm_type"), c.get("osm_id"))
        if key not in seen:
            seen.add(key)
            candidates.append(c)
    return in_country(query, candidates)


class GeocodeCache:
    def __init__(self, folder: Path):
        self.folder = folder

    def path(self, name: str) -> Path:
        return self.folder / f"{cache_key(name)}.json"

    def has(self, name: str) -> bool:
        return self.path(name).exists()

    def results(self, name: str) -> list[dict]:
        path = self.path(name)
        if not path.exists():
            raise GeocodeCacheMiss(f"area '{name}' is not in the geocode cache {self.folder}; "
                                   f"record it with: python -m e2e geocode \"{name}\"")
        return json.loads(path.read_text())["results"]

    def lookup(self, name: str) -> Area | None:
        """The area the frontend would pick, None for its "noLocations" case. A second lookup
        that was never recorded is a GeocodeCacheMiss too."""
        areas = area_candidates(name, self.results(name), self.results)
        if not areas:
            return None
        first = areas[0]
        return Area(key=cache_key(name), display_name=first.get("display_name", ""),
                    geometry=first["geojson"], osm=f"{first.get('osm_type')}/{first.get('osm_id')}",
                    candidates=len(areas))

    def geometry(self, key: str) -> dict | None:
        """The geometry behind a `{"$geocode": key}` reference in a row."""
        path = self.folder / f"{key}.json"
        if not path.exists():
            return None
        try:
            area = self.lookup(json.loads(path.read_text())["query"])
        except GeocodeCacheMiss:
            return None
        return area.geometry if area else None

    def store(self, name: str, results: list[dict]) -> Path:
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.path(name)
        path.write_text(json.dumps({
            "query": name, "endpoint": NOMINATIM, "params": PARAMS,
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "results": results}, ensure_ascii=False))
        return path


def record(cache: GeocodeCache, names: list[str], refresh: bool = False, pause: float = 1.0,
           timeout: float = 20.0, log=print) -> dict[str, str]:
    """Looks up the names not yet cached; returns name -> "cached" / "recorded" / error."""
    outcome: dict[str, str] = {}
    last = 0.0
    queue = list(dict.fromkeys(n for n in names if n and n.strip()))
    for name in queue:
        if cache.has(name) and not refresh:
            outcome[name] = "cached"
            queue.extend(q for q in _follow_ups(cache.results(name)) if q not in queue)
            continue
        wait = pause - (time.monotonic() - last)
        if wait > 0:
            time.sleep(wait)  # Nominatim's usage policy: at most one request per second
        query = urllib.parse.urlencode({"q": name, **PARAMS})
        with net.ipv4_only():
            response = net.call("GET", f"{NOMINATIM}?{query}", timeout=timeout)
        last = time.monotonic()
        if response.ok and isinstance(response.body, list):
            cache.store(name, response.body)
            queue.extend(q for q in _follow_ups(response.body) if q not in queue)
            areas = sum((r.get("geojson") or {}).get("type") in AREA_TYPES for r in response.body)
            outcome[name] = "recorded"
            log(f"recorded '{name}': {len(response.body)} answers, {areas} areas ({response.seconds:.1f} s)")
        else:
            outcome[name] = f"error: {response.status} {response.error or ''}".strip()
            log(f"failed '{name}': {outcome[name]}")
    return outcome


def _follow_ups(results: list[dict]) -> list[str]:
    """The second lookups the frontend would make for these answers."""
    first = next((i for i, r in enumerate(results) if is_area(r)), len(results))
    queries = [q for q in (follow_up_query(r) for r in results[:first]) if q]
    return queries[:MAX_FOLLOW_UPS]
