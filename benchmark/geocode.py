"""Area names to search areas, from recorded Nominatim answers.

The frontend looks an area name up in Nominatim (`fetchAreas` in src/lib/apiServices.ts: `q`,
`format=json`, `polygon_geojson=1`, `accept-language=en`), keeps the answers whose geometry is
a Polygon or MultiPolygon, and takes the first (`NamedArea.tsx`): its `display_name` becomes the
area's value and its outline the area's geometry. No areas left means the "noLocations" error.

Runs read the answers only from the cache, so they repeat exactly; a name that is not in the
cache is a harness error (`GeocodeCacheMiss`), never a silent lookup. `python -m e2e geocode`
records names once: at most one request per second, IPv4, a generic User-Agent.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import net

NOMINATIM = "https://nominatim.openstreetmap.org/search"
PARAMS = {"format": "json", "polygon_geojson": "1", "accept-language": "en"}
AREA_TYPES = ("Polygon", "MultiPolygon")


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
        """The area the frontend would pick, None for its "noLocations" case."""
        areas = [r for r in self.results(name) if (r.get("geojson") or {}).get("type") in AREA_TYPES]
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
        areas = [r for r in json.loads(path.read_text())["results"]
                 if (r.get("geojson") or {}).get("type") in AREA_TYPES]
        return areas[0]["geojson"] if areas else None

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
    for name in dict.fromkeys(n for n in names if n and n.strip()):
        if cache.has(name) and not refresh:
            outcome[name] = "cached"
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
            areas = sum((r.get("geojson") or {}).get("type") in AREA_TYPES for r in response.body)
            outcome[name] = "recorded"
            log(f"recorded '{name}': {len(response.body)} answers, {areas} areas ({response.seconds:.1f} s)")
        else:
            outcome[name] = f"error: {response.status} {response.error or ''}".strip()
            log(f"failed '{name}': {outcome[name]}")
    return outcome
