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


_DEGREES = r"([-+]?\d{1,3}(?:[.,]\d+)?)\s*°?\s*"
_COORDINATES = re.compile(rf"^\s*{_DEGREES}([NS])?\s*[,;\s]\s*{_DEGREES}([EW])?\s*$", re.I)
LINE_TYPES = ("LineString", "MultiLineString")


def parse_coordinates(text: str) -> list[float] | None:
    """[lon, lat] of coordinates written latitude first ("50.7374, 7.0982", "33.86 S, 151.2 E"),
    else None (`parseCoordinates` in the frontend)."""
    match = _COORDINATES.match(text or "")
    if not match:
        return None
    lat, lon = float(match.group(1).replace(",", ".")), float(match.group(3).replace(",", "."))
    if (match.group(2) or "").upper() == "S":
        lat = -abs(lat)
    if (match.group(4) or "").upper() == "W":
        lon = -abs(lon)
    if not (abs(lat) <= 90 and abs(lon) <= 180):
        return None
    return [lon, lat]


def first_point(results: list[dict]) -> list[float] | None:
    """[lon, lat] of Nominatim's first answer (`firstPoint`)."""
    for result in results:
        try:
            return [float(result["lon"]), float(result["lat"])]
        except (KeyError, TypeError, ValueError):
            continue
    return None


def first_line(results: list[dict]) -> dict | None:
    """The shape of the first answer that is a line, else of the first with a shape (`firstLine`)."""
    for wanted in (lambda g: g.get("type") in LINE_TYPES, lambda g: bool(g.get("type"))):
        for result in results:
            geometry = result.get("geojson") or {}
            if wanted(geometry):
                return geometry
    return None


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

    def resolve(self, area: dict) -> tuple[dict | None, dict]:
        """A circle, a band along a line or several areas (imr.v2, CAP-c3) as the frontend looks
        them up (`resolveFlexibleArea` in src/lib/areaResolve.ts): (the resolved area or None when
        a name has no answer, what was found). A name never recorded is a GeocodeCacheMiss."""
        kind = area.get("type")
        if kind == "circle":
            if area.get("center"):
                return area, {"name": area.get("value"), "center": area["center"], "source": "given"}
            center = parse_coordinates(area.get("value") or "")
            source = "coordinates"
            if center is None:
                center, source = first_point(self.results(area.get("value") or "")), "nominatim"
            if center is None:
                return None, {"name": area.get("value"), "found": 0}
            return {**area, "center": center}, {"name": area.get("value"), "center": center, "source": source}
        if kind == "along":
            if area.get("geometry"):
                return area, {"name": area.get("value"), "source": "given"}
            line = first_line(self.results(area.get("value") or ""))
            if line is None:
                return None, {"name": area.get("value"), "found": 0}
            return {**area, "geometry": line}, {"name": area.get("value"), "line": line.get("type"),
                                                "key": cache_key(area.get("value") or "")}
        if kind == "areas":
            parts, found = [], []
            for part in area.get("areas") or []:
                if part.get("type") == "area" and not part.get("geometry"):
                    hit = self.lookup(part.get("value") or "")
                    if hit is None:
                        return None, {"name": part.get("value"), "found": 0, "parts": found}
                    parts.append({**part, "value": hit.display_name, "geometry": hit.geometry})
                    found.append({"name": part.get("value"), "osm": hit.osm, "key": hit.key})
                else:
                    resolved, info = self.resolve(part)
                    if resolved is None:
                        return None, {**info, "parts": found}
                    parts.append(resolved)
                    found.append(info)
            return {**area, "areas": parts}, {"parts": found}
        raise ValueError(f"not a circle, a band or several areas: {kind!r}")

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
