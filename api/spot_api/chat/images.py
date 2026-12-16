"""A photo as a search: the chat's image path (behind SPOT_IMAGE_UPLOAD, off by default).

One turn with a photo (`image` in the request, base64 JPEG, PNG or WebP):

1. The limits (per user and day / month, and a global cap per day in images and euros) and
   `image_gate`, the one place where the team's access rules will go (today it always allows).
2. The photo is decoded in memory, turned upright, stripped of every metadata block (EXIF with
   GPS included: only the pixels are re-encoded) and downscaled to 1,024 px. It is never written
   to disk, a log or a database, and never sent back.
3. One GPT-5-nano call with the image lab's plain scene schema (`image_lab.run.call_scene`).
4. The scene's objects are mapped to SPOT descriptors (`image_lab.variants.map_to_candidates`:
   exact descriptors, else the tag search's first candidate).
5. The search area: a place in the message, else the chat's current named area, else the map's
   current view (`map_view`); with none, the chat asks for a rough area and searches nothing
   (the objects are returned, so the answer needs no second image call).
6. The provisional search: the image lab's fair rule (`image_lab.run.combo_scene_to_query`, the
   plain rarity-ranked top 3 with the gated pair/triple rescue), its Overpass counts fetched in
   the user's own area, never around a true spot. The area that is searched is the user's; the
   counts that pick the objects come from at most `SPOT_IMAGE_MAX_FETCH_KM` around its centre, from
   SPOT's own query (a Python call in this process) unless `SPOT_IMAGE_COUNTS=overpass`.
   Above `SPOT_IMAGE_WIDE_KM` (10 km, measured: the hit rate falls from 0.56 in a 4 km box to
   0.31 at 10 km and 0.25 at 40 km) the reply suggests a smaller area; it never refuses.

The recognised objects come back as `image_objects` (descriptor, bundle, key object or not, in
the search or not). The client sends them back with later turns: picking chips rebuilds the
search from the picks (`apply_picks`), any other follow-up is a normal chat turn. Nano's scene
sentence and the visible text it read live only in the request: they can carry personal data.
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import math
import os
import re
import tempfile
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from .config import number_setting
from .descriptors import norm
from .models import MAX_IMAGE_CHARS, MAX_IMAGE_OBJECTS as MAX_OBJECTS  # noqa: F401

# ------------------------------------------------------------------------------------------------ #
# Settings
# ------------------------------------------------------------------------------------------------ #


def enabled() -> bool:
    return os.getenv("SPOT_IMAGE_UPLOAD", "off").strip().lower() in ("on", "1", "true", "yes")


# What does not come from the environment.
MAX_PIXELS = 40_000_000              # a larger picture is refused before it is decoded in full
# PNG and WebP are decoded at full size (a JPEG at a fraction of it, see `prepare`): 16 MP of RGBA is about 64 MB,
# 40 MP took 335 MB, more than the demo's chat has. The apps send 1,024 px JPEG.
MAX_PIXELS_LOSSLESS = 16_000_000
LONG_SIDE = 1024
GEOCODER_TIMEOUT = 5.0
SCENE_TIMEOUT = 20.0
USER_AGENT = "spot-chat/1.0"

# The settings, read by `configure()` when the chat starts (never at import); these are their defaults.
IMAGE_MODEL = "GPT-5-nano"
WIDE_KM = 10.0
MAX_FETCH_KM = 10.0
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OVERPASS_TIMEOUT = 15.0
# Where the counts that pick the objects come from: "query" (SPOT's own query, a Python call in this process: the demo, no
# outbound Overpass, and the counts are of the data the search runs on) or "overpass".
COUNTS_SOURCE = "query"
GEOCODER_URL = "https://nominatim.openstreetmap.org/search"


def configure() -> None:
    """Read the image path's settings (SPOT_IMAGE_MODEL, SPOT_IMAGE_WIDE_KM, SPOT_IMAGE_MAX_FETCH_KM, SPOT_IMAGE_OVERPASS_URL,
    SPOT_IMAGE_OVERPASS_TIMEOUT, SPOT_IMAGE_COUNTS, SPOT_IMAGE_GEOCODER_URL). A junk number raises ValueError, as every
    other setting of the chat does; so does a library the path needs and the image lacks."""
    global IMAGE_MODEL, WIDE_KM, MAX_FETCH_KM, OVERPASS_URL, OVERPASS_TIMEOUT, COUNTS_SOURCE, GEOCODER_URL
    import importlib.util

    for library in ("PIL", "unidecode"):
        if importlib.util.find_spec(library) is None:
            raise RuntimeError(f"SPOT_IMAGE_UPLOAD=on needs the library {library} (requirements-image.txt; Docker: "
                               "--build-arg IMAGE_UPLOAD=on)")
    source = os.getenv("SPOT_IMAGE_COUNTS", "query").strip().lower() or "query"
    if source not in ("query", "overpass"):
        raise RuntimeError(f"SPOT_IMAGE_COUNTS must be 'query' or 'overpass', not '{source}'")
    IMAGE_MODEL = os.getenv("SPOT_IMAGE_MODEL", "GPT-5-nano").strip() or "GPT-5-nano"
    WIDE_KM = number_setting("SPOT_IMAGE_WIDE_KM", "10", float, 0)
    MAX_FETCH_KM = number_setting("SPOT_IMAGE_MAX_FETCH_KM", "10", float, 0)
    OVERPASS_URL = os.getenv("SPOT_IMAGE_OVERPASS_URL", "https://overpass-api.de/api/interpreter").strip()
    OVERPASS_TIMEOUT = number_setting("SPOT_IMAGE_OVERPASS_TIMEOUT", "15", float, 1)
    COUNTS_SOURCE = source
    GEOCODER_URL = os.getenv("SPOT_IMAGE_GEOCODER_URL", "https://nominatim.openstreetmap.org/search").strip()


def limits_from_env() -> dict:
    """The limits; 0 switches one off."""
    return {
        "user_day": int(number_setting("SPOT_IMAGE_LIMIT_USER_DAY", "5", int, 0, allow_zero=True)),
        "user_month": int(number_setting("SPOT_IMAGE_LIMIT_USER_MONTH", "50", int, 0, allow_zero=True)),
        "global_day": int(number_setting("SPOT_IMAGE_LIMIT_GLOBAL_DAY", "500", int, 0, allow_zero=True)),
        "global_day_eur": number_setting("SPOT_IMAGE_LIMIT_GLOBAL_DAY_EUR", "5.0", float, 0, allow_zero=True),
    }


# ------------------------------------------------------------------------------------------------ #
# Fixed texts (English, as the chat's other fixed replies)
# ------------------------------------------------------------------------------------------------ #

LINK_HINT = "I can't open image links, but you can upload the photo with the attach button."
AREA_QUESTION = "Where roughly was this taken? A city or region is enough."
WIDE_AREA = ("That's a big area to search in one go: picking a part of it (a district, a street, a landmark) will "
             "usually find the spot faster.")
NOTHING_SEEN = ("I could not recognise anything in the photo that SPOT can search for. You can describe the place "
                "in words instead.")
SCENE_FAILED = "The photo could not be analysed just now. Please try again in a moment, or describe the place in words."
LIMIT_REPLIES = {
    "user_day": "You have reached today's limit of {n} photos. You can still describe the place in words.",
    "user_month": "You have reached this month's limit of {n} photos. You can still describe the place in words.",
    "global_day": "Photo search has reached its limit for today. Please try again tomorrow, or describe the place "
                  "in words.",
    "global_day_eur": "Photo search has reached its limit for today. Please try again tomorrow, or describe the "
                      "place in words.",
}

# A link to an image file, read from the text alone (it is never opened): a URL whose path ends in a
# picture's extension, a query string or fragment allowed.
_IMAGE_LINK_RE = re.compile(
    r"\b(?:https?://|www\.)[^\s<>\"']*?\.(?:jpe?g|png|webp|gif|heic)(?:[?#][^\s<>\"']*)?(?=$|[\s<>\"'),.;!])",
    re.IGNORECASE)


def has_image_link(message: str) -> bool:
    return bool(_IMAGE_LINK_RE.search(message or ""))


# ------------------------------------------------------------------------------------------------ #
# The gate and the limits
# ------------------------------------------------------------------------------------------------ #


@dataclass
class GateDecision:
    allowed: bool = True
    reply: str = ""


def image_gate(user: str, message: str, conversation: list[dict]) -> GateDecision:
    """Called before the image model, for every photo. The place where the team's rules (access,
    a safety check for people, homes or plates) will go; none is built yet, so it always allows."""
    return GateDecision()


class ImageLimits:
    """Images per user and day / month, and all users' images and euros per day, counted in memory
    (one chat replica on the demo; a restart resets them). The cost is counted in USD against the
    euro cap one to one, which errs on the safe side (a dollar is worth less than a euro)."""

    def __init__(self, limits: dict | None = None, clock=time.time):
        self.limits = limits if limits is not None else limits_from_env()
        self.clock = clock
        self.lock = threading.Lock()
        self.users: dict[str, deque] = {}
        self.day: tuple[str, int, float] = ("", 0, 0.0)      # (day, images, spend)

    def _today(self) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime(self.clock()))

    def check(self, user: str) -> tuple[str, int] | None:
        """(the limit reached, its value) or None; a call that is allowed is counted at once."""
        now = self.clock()
        today = self._today()
        with self.lock:
            day, count, spend = self.day if self.day[0] == today else (today, 0, 0.0)
            self.day = (day, count, spend)
            times = self.users.setdefault(user, deque())
            while times and now - times[0] >= 31 * 86400:
                times.popleft()
            limits = self.limits
            if limits["global_day"] and count >= limits["global_day"]:
                return "global_day", limits["global_day"]
            if limits["global_day_eur"] and spend >= limits["global_day_eur"]:
                return "global_day_eur", 0
            same_day = sum(1 for t in times if time.strftime("%Y-%m-%d", time.gmtime(t)) == today)
            if limits["user_day"] and same_day >= limits["user_day"]:
                return "user_day", limits["user_day"]
            same_month = sum(1 for t in times if now - t < 30 * 86400)
            if limits["user_month"] and same_month >= limits["user_month"]:
                return "user_month", limits["user_month"]
            times.append(now)
            self.day = (day, count + 1, spend)
            if len(self.users) > 10_000:
                self.users = {u: t for u, t in self.users.items() if t and now - t[-1] < 31 * 86400}
            return None

    def add_cost(self, usd: float) -> None:
        with self.lock:
            day, count, spend = self.day
            self.day = (day, count, spend + max(0.0, usd))


# ------------------------------------------------------------------------------------------------ #
# The photo
# ------------------------------------------------------------------------------------------------ #


class ImageError(ValueError):
    """The upload is no readable JPEG, PNG or WebP picture (a 400 for the client)."""


_DATA_URL_RE = re.compile(r"^data:image/(?:jpeg|jpg|png|webp);base64,", re.IGNORECASE)


def prepare(image_b64: str, long_side: int = LONG_SIDE) -> bytes:
    """The upload as JPEG bytes: upright, downscaled to `long_side`, with no metadata at all (only
    the pixels are re-encoded, so EXIF, GPS, XMP and ICC blocks are gone). In memory only."""
    from PIL import Image, ImageOps

    text = _DATA_URL_RE.sub("", (image_b64 or "").strip())
    try:
        raw = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise ImageError("The image is not valid base64.") from None
    if not raw:
        raise ImageError("The image is empty.")
    try:
        with Image.open(io.BytesIO(raw)) as picture:
            if picture.format not in ("JPEG", "PNG", "WEBP"):
                raise ImageError("Only JPEG, PNG and WebP photos can be used.")
            limit = MAX_PIXELS if picture.format == "JPEG" else MAX_PIXELS_LOSSLESS
            if picture.width * picture.height > limit:
                raise ImageError("The image is too large.")
            # downscaled first (a JPEG is then decoded at a fraction of its size: a 12 MP photo needs about
            # a tenth of the memory), turned upright after (the orientation tag survives the downscale)
            picture.thumbnail((long_side, long_side))
            picture = ImageOps.exif_transpose(picture)
            picture = picture.convert("RGB")
            clean = Image.new("RGB", picture.size)
            clean.paste(picture)
    except ImageError:
        raise
    except Exception:
        raise ImageError("The image could not be read.") from None
    out = io.BytesIO()
    clean.save(out, "JPEG", quality=90)
    return out.getvalue()


# ------------------------------------------------------------------------------------------------ #
# The area
# ------------------------------------------------------------------------------------------------ #

_PLACE_WORD = r"[A-ZÀ-ÞА-ЯЁІЇЄΑ-Ω][\w'.-]*"
_PLACE_RE = re.compile(
    rf"\b(?:in|near|from|at|around|outside|bei|aus|von|nahe|um|à|en|de|près de|a|da|di|vicino a|cerca de|в|у|біля)\s+"
    rf"(?:the\s+|der\s+|dem\s+|la\s+|le\s+)?(?P<place>{_PLACE_WORD}(?:(?:\s+|-)(?:am|an der|upon|on|sur|de|"
    rf"del|di|la|le)?\s*{_PLACE_WORD}){{0,3}})")
_BARE_PLACE_RE = re.compile(rf"^\s*(?P<place>{_PLACE_WORD}(?:[\s-]+{_PLACE_WORD}){{0,3}})\s*[.!?]?\s*$")


def place_in_message(message: str, bare_ok: bool = False) -> str | None:
    """A place the message names ("a photo from Cologne", "taken in Bad Godesberg"), or, with `bare_ok`
    (the answer to the area question), a name alone ("Lisbon"); None when it names none the code can read."""
    text = message or ""
    match = _PLACE_RE.search(text)
    if match:
        return match.group("place").strip(" .,")[:80]
    match = _BARE_PLACE_RE.match(text) if bare_ok else None
    if match and len(match.group("place")) <= 60:
        return match.group("place").strip(" .,")
    return None


def query_place(query: dict) -> str | None:
    """The chat's current named area (a place, a circle around a point, the first of several)."""
    area = (query or {}).get("area") or {}
    if area.get("type") in ("area", "circle", "along") and area.get("value"):
        return str(area["value"])
    if area.get("type") == "areas" and area.get("values"):
        return str(area["values"][0])
    return None


def side_km(box: tuple[float, float, float, float]) -> float:
    """The longer side of a (south, west, north, east) box in km."""
    south, west, north, east = box
    km_per_deg = 6371.0 * math.pi / 180
    height = (north - south) * km_per_deg
    width = (east - west) * km_per_deg * max(math.cos(math.radians((north + south) / 2)), 0.01)
    return max(abs(height), abs(width))


def clamp_box(box: tuple[float, float, float, float], max_km: float) -> tuple[float, float, float, float]:
    """The box, or a square of `max_km` around its centre when it is larger."""
    if side_km(box) <= max_km:
        return box
    from .image_lab.score import box_around

    south, west, north, east = box
    return box_around((south + north) / 2, (west + east) / 2, side_km=max_km)


_GEOCODE_LOCK = threading.Lock()
_geocoded: dict[str, tuple | None] = {}
_last_geocode = 0.0


def geocode(place: str) -> tuple[float, float, float, float] | None:
    """The place's box from the geocoder (Nominatim's format), or None. Only the place name is sent; at
    most one call a second (Nominatim's rule), answers kept in memory."""
    global _last_geocode
    key = " ".join(place.lower().split())
    if not GEOCODER_URL or not key:
        return None
    with _GEOCODE_LOCK:
        if key in _geocoded:
            return _geocoded[key]
        wait = 1.0 - (time.monotonic() - _last_geocode)
        if wait > 0:
            time.sleep(wait)
        url = f"{GEOCODER_URL}?{urllib.parse.urlencode({'q': place, 'format': 'json', 'limit': 1})}"
        box = None
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=GEOCODER_TIMEOUT) as response:
                hits = json.load(response)
            south, north, west, east = (float(v) for v in hits[0]["boundingbox"])
            box = (south, west, north, east)
        except Exception:
            box = None
        _last_geocode = time.monotonic()
        if box is not None and len(_geocoded) < 5_000:
            _geocoded[key] = box
        return box


def map_view_box(map_view) -> tuple[float, float, float, float] | None:
    """The client's map view as (south, west, north, east), or None when it is missing or not a box."""
    try:
        south, west, north, east = (float(v) for v in map_view)
    except (TypeError, ValueError):
        return None
    if not (-90 <= south < north <= 90 and -180 <= west <= 180 and -180 <= east <= 180 and west < east):
        return None
    return south, west, north, east


@dataclass
class Area:
    query_area: dict              # what goes into the query: a named place, or the visible map
    box: tuple | None             # where the counts are fetched
    wide: bool = False


def find_area(message: str, query: dict, map_view, bare_ok: bool = False) -> Area | None:
    """The flow's order: a place in the message, the chat's current area, the map's view."""
    named = place_in_message(message, bare_ok) or query_place(query)
    if named:
        box = geocode(named)
        # a place the geocoder does not answer for is still the area (the client looks it up as for any
        # search); the objects are then not ranked by their counts
        return Area({"type": "area", "value": named}, box, box is not None and side_km(box) > WIDE_KM)
    view = map_view_box(map_view)
    if view is not None:
        return Area({"type": "bbox"}, view, side_km(view) > WIDE_KM)
    return None


# ------------------------------------------------------------------------------------------------ #
# Objects and the search
# ------------------------------------------------------------------------------------------------ #


def bundle_name(descriptors, name: str) -> str:
    """The bundle's first descriptor ("church" for "chapel"), as the tag list writes it."""
    if descriptors is None:
        return name
    ids = descriptors.entity_bundles(name)
    for key, bundles in descriptors.entities.items():
        if bundles & ids:
            return descriptors.entity_display.get(key, key)
    return name


_STOP_WORDS = frozenset({"to", "the", "of", "in", "a", "an", "and", "at", "on"})
# modifiers that make a descriptor a special case of the thing a photo shows (an "informal crosswalk")
_QUALIFIERS = frozenset({"informal", "unmarked", "uncontrolled", "unsignalized", "unsigned", "signalized", "marked",
                         "painted", "natural", "desert", "coastal", "island", "refuge", "mid", "safety"})
# bundles of natural rock formations: a photo's "window" or "arches" are not these unless it says so
_NATURE_MARKERS = frozenset({"rock window", "rock arch", "rock face", "natural arch", "natural rock bridge"})
_NATURE_WORDS = frozenset({"rock", "rocks", "natural", "cliff", "cave", "sandstone", "granite"})
# bundles the tag search returns for a plain word of a photo ("stone", "field", "cone") though they are a special case
_MISFIRES = frozenset({"stumbling stone", "standing stone", "border stone", "field hockey field", "wind cone",
                       "sea platform", "pedestal fire hydrant"})
MAX_BUNDLE_DESCRIPTORS = 60          # a bundle this long is a catch-all (information boards: 500+ hits in a town)
# what the photo path calls a thing the tag search maps to the wrong feature (each must be a descriptor)
PHOTO_SYNONYMS = {"sign": "street sign", "signs": "street sign", "signage": "street sign",
                  "signboard": "street sign", "crosswalk": "pedestrian crossing"}


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", str(text).lower()).encode("ascii", "ignore").decode())


def _singular(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("ses", "xes", "ches", "shes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us")):
        return word[:-1]
    return word


def _same_head(raw_head: str, descriptor: str) -> bool:
    """The descriptor is a kind of the raw word's thing ("street lamp" for "lamp", "roofing" for "roof"), not a
    business or a place that merely mentions it ("boat charter", "window installer", "old peoples home")."""
    words = _words(descriptor)
    if not words:
        return False
    head = _singular(words[-1])
    if head == raw_head or "".join(words) == raw_head:
        return True
    return False


def _display_name(raw_words: list[str], candidates: list[str]) -> str:
    raw = set(raw_words) - _STOP_WORDS

    def key(name: str):
        words = _words(name)
        return (-len(raw & {_singular(w) for w in words}), sum(w in _QUALIFIERS for w in words),
                sum(w in _STOP_WORDS for w in words), len(words), len(name), name)

    return min(candidates, key=key)


def _pick_match(raw_words: list[str], match) -> str | None:
    """The descriptor of the tag search's best bundle that names the raw word's own kind of thing, else None."""
    if match.name in _MISFIRES:
        return None
    descriptors = list(dict.fromkeys((match.name, *match.descriptors)))
    if len(descriptors) > MAX_BUNDLE_DESCRIPTORS:
        return None
    if _NATURE_MARKERS & set(descriptors) and not _NATURE_WORDS & set(raw_words):
        return None
    good = [d for d in descriptors if _same_head(raw_words[-1], d)]
    if not good:
        return None
    return _display_name(raw_words, good)


def photo_name(raw, descriptors, tag_search, _head: bool = True) -> str | None:
    """One name nano gave to a thing in the photo, as a SPOT descriptor: an exact descriptor as it is, else the
    tag search's best bundle if it is a kind of that thing (shown under its closest descriptor), else None."""
    text = " ".join(str(raw or "").split())
    if not text:
        return None
    words = [_singular(w) for w in _words(text)]
    if not words:
        return None
    plain = " ".join(words)
    forms = [text, " ".join(_words(text)), plain]
    if len(words) == 1:
        forms.insert(0, PHOTO_SYNONYMS.get(words[0], ""))
    for form in forms:
        if form and (descriptors is None or descriptors.knows_entity(form)):
            return form.lower()
    if tag_search is not None:
        matches = tag_search.search(plain)
        if matches:
            name = _pick_match(words, matches[0])
            if name:
                return name
    if _head and len(words) > 1:          # "church tower": the last word is the thing, the rest a modifier
        return photo_name(words[-1], descriptors, tag_search, _head=False)
    return None


def photo_names(raw_names, descriptors, tag_search, cap: int = MAX_OBJECTS) -> list[str]:
    """`photo_name` for each of the names in order, one per bundle, at most `cap`."""
    out, seen = [], set()
    for raw in raw_names:
        name = photo_name(raw, descriptors, tag_search)
        if name is None:
            continue
        key = descriptors.entity_bundles(name) if descriptors is not None else frozenset({name})
        if key in seen:
            continue
        seen.add(key)
        out.append(name)
        if len(out) >= cap:
            break
    return out


def objects_from_scene(scene: dict, descriptors, tag_search) -> list[dict]:
    """The scene's objects as SPOT descriptors: [{name, bundle, key, in_search}], key objects first."""
    from .image_lab.variants import norm_word

    key_objects = list(scene.get("key_objects") or [])
    rest = [o for o in (scene.get("objects") or []) if o not in key_objects]
    names = photo_names(key_objects + rest, descriptors, tag_search)
    key_names = set(photo_names(key_objects, descriptors, tag_search))
    keys = {norm_word(o) for o in key_objects}
    return [{"name": n, "bundle": bundle_name(descriptors, n),
             "key": n in key_names or norm_word(n) in keys, "in_search": False} for n in names]


def clean_objects(raw, descriptors) -> list[dict]:
    """`image_objects` as a client sent them back: known descriptors only, at most `MAX_OBJECTS`."""
    out, seen = [], set()
    for item in raw or []:
        name = " ".join(str(item.get("name") or "").split())[:120]
        if not name or norm(name) in seen or (descriptors is not None and not descriptors.knows_entity(name)):
            continue
        seen.add(norm(name))
        out.append({"name": name, "bundle": bundle_name(descriptors, name), "key": bool(item.get("key")),
                    "in_search": bool(item.get("in_search"))})
        if len(out) >= MAX_OBJECTS:
            break
    return out


def mark_in_search(objects: list[dict], query: dict) -> list[dict]:
    names = {norm(e.get("name", "")) for e in (query or {}).get("entities", [])}
    return [{**o, "in_search": norm(o["name"]) in names} for o in objects]


_SEARCH_LOCK = threading.Lock()     # the image lab's entity cache is one folder: one search at a time
_CONDITION_RE = re.compile(r'\["([^"]+)"(?:="([^"]*)")?\]')


def _imr_filters(overpass_filters: list[str]) -> list[dict]:
    """An entity's Overpass filters (`image_lab.osm_check.overpass_filters`: alternatives, each a chain of
    `["key"="value"]` or `["key"]` tests) as one SPOT filter: any alternative, each all of its tests."""
    alternatives = []
    for text in overpass_filters:
        # a bare `["key"]` (no value: the key is present) is SPOT's `***any***`; a tag value is never empty
        tests = [{"key": key, "operator": "=", "value": value or "***any***"}
                 for key, value in _CONDITION_RE.findall(text)]
        if tests:
            alternatives.append(tests[0] if len(tests) == 1 else {"and": tests})
    return [{"or": alternatives}] if alternatives else []


def query_api_batch(south: float, west: float, north: float, east: float, entities: list[tuple[str, list[str]]],
                    **_ignored) -> list[dict] | None:
    """`image_lab.entity_cache._fetch_batch`'s answer from SPOT's own query instead of Overpass: one search with one set per
    entity and no relations in the box, `[{"n_results", "points"}]` in the entities' order, or None when it does not answer.
    The query is a Python call into `spot_api.query` (the route `/run-spot-query`, the same code and pool), not a request.
    The query stops a set at its `MAX_NODES_PER_SET` (500), so a count of 500 means "500 or more" (the rule only asks
    whether a list stays under 50)."""
    nodes, index = [], []
    for i, (_name, filters) in enumerate(entities):
        imr = _imr_filters(filters)
        if imr:
            nodes.append({"id": len(nodes), "type": "nwr", "name": f"e{i}", "filters": imr})
            index.append(i)
    if not nodes:
        return [{"n_results": 0, "points": []} for _ in entities]
    body = {"area": {"type": "bbox", "bbox": [west, south, east, north]}, "nodes": nodes, "edges": []}
    try:
        from .. import query

        answer = query.run("/run-spot-query", body)
        if not answer.ok:
            return None
        data = answer.json()
        counts = data["sets"]["stats"]
        points: dict[str, list] = {}
        for feature in data["results"]["features"]:
            props = feature["properties"]
            lon, lat = props["center"]["coordinates"][:2]
            points.setdefault(props["set_name"], []).append([lat, lon, (props.get("tags") or {}).get("name")])
    except Exception:
        return None
    return [{"n_results": int(counts.get(f"e{i}", 0)), "points": points.get(f"e{i}", [])} for i in range(len(entities))]


def provisional_query(objects: list[dict], area: Area, descriptors, tag_search) -> tuple[dict | None, str]:
    """The image lab's fair rule on the objects, its counts fetched in the area's box. Returns
    (query or None, how: "rule", "plain" when the counts could not be fetched, "none")."""
    from .image_lab import entity_cache, run
    from .image_lab.variants import variant_a
    from .query import QueryError, build_query

    scene = {"key_objects": [o["name"] for o in objects if o.get("key")], "objects": [o["name"] for o in objects]}
    box = clamp_box(area.box, MAX_FETCH_KM) if area.box is not None else (0.0, 0.0, 0.0, 0.0)
    centre = {"lat": (box[0] + box[2]) / 2, "lon": (box[1] + box[3]) / 2, "hit_radius_m": 0}
    fetch = {"endpoints": (OVERPASS_URL,), "attempts": 1, "timeout": int(OVERPASS_TIMEOUT),
             "request_timeout": OVERPASS_TIMEOUT + 3}
    if COUNTS_SOURCE == "query":
        fetch = {"batch": query_api_batch}
    query, how = None, "rule"
    if area.box is None:
        how = "plain"
    with _SEARCH_LOCK, tempfile.TemporaryDirectory(prefix="spot-image-") as folder:
        if how == "plain":
            folder = None
        saved = entity_cache.CACHE
        entity_cache.CACHE = Path(folder or saved)
        try:
            if folder is None:
                raise RuntimeError("no box to count in")
            query = run.combo_scene_to_query(uuid.uuid4().hex, scene, centre, descriptors, tag_search,
                                             max_candidates=MAX_OBJECTS, box=box, fetch_kwargs=fetch)
        except RuntimeError:          # Overpass did not answer: the plain list, unranked
            how = "plain"
        finally:
            entity_cache.CACHE = saved
    if query is None and how == "plain":
        names = variant_a(scene, scene["objects"], max_entities=3)
        if names:
            try:
                query = build_query({"type": "bbox"}, [{"name": n} for n in names], [])
            except (QueryError, TypeError, ValueError, KeyError):
                query = None
    if query is None:
        return None, "none"
    query["area"] = dict(area.query_area)
    return query, how


def picks_query(objects: list[dict], query: dict) -> dict | None:
    """The search rebuilt from the chips the user picked, in the query's area (a plain list)."""
    from .query import QueryError, build_query

    names = [o["name"] for o in objects if o.get("in_search")]
    if not names:
        return None
    try:
        return build_query((query or {}).get("area") or {"type": "bbox"}, [{"name": n} for n in names[:5]], [])
    except (QueryError, TypeError, ValueError, KeyError):
        return None


def picks_changed(objects: list[dict], query: dict) -> bool:
    picked = {norm(o["name"]) for o in objects if o.get("in_search")}
    current = {norm(e.get("name", "")) for e in (query or {}).get("entities", [])}
    return bool(picked) and picked != current


# ------------------------------------------------------------------------------------------------ #
# The turn
# ------------------------------------------------------------------------------------------------ #


def call_scene(client, image_bytes: bytes) -> tuple[dict | None, float]:
    """One nano call with the image lab's plain schema. (scene or None, cost in USD)."""
    from .image_lab import run

    scoped = client.with_options(timeout=SCENE_TIMEOUT, max_retries=0) if hasattr(client, "with_options") else client
    try:
        scene, info = run.call_scene(scoped, IMAGE_MODEL, image_bytes)
    except Exception:
        return None, 0.0
    return scene, float(info.get("cost_usd") or 0.0)


def _names(objects: list[dict], only_search: bool = False) -> str:
    return ", ".join(o["name"] for o in objects if o.get("in_search") or not only_search)


def history_note(objects: list[dict]) -> str:
    """The short note on the user's turn in `history`: what the photo showed, for later turns."""
    return f"\n(Photo attached. Recognised: {_names(objects)}.)" if objects else "\n(Photo attached.)"


def search_reply(objects: list[dict], query: dict, area: Area, how: str) -> str:
    from .query import describe_area

    where = describe_area(query.get("area")) or "the map view"
    used = _names(objects, only_search=True) or ", ".join(e["name"] for e in query["entities"])
    near = " near each other" if query.get("relations") else ""
    text = (f"From the photo I recognised: {_names(objects)}. As a first try I searched for {used}{near} in {where}. "
            "Want to adjust it? Here are the objects I recognised: pick the ones that matter, or tell me in your own "
            "words.")
    if how == "plain":
        text += " (The map data could not be checked just now, so the objects were not ranked.)"
    if area.wide:
        text += " " + WIDE_AREA
    return text


def in_language(client, model: str, text: str, message: str) -> str:
    """A fixed reply in the language of the user's message, by one call of the chat model; the
    English text when the message is English, unclear, or the call fails."""
    from .language import NAMES, message_language

    code, sure = message_language(message)
    if not code or code == "en" or not sure or code not in NAMES:
        return text
    try:
        response = client.chat.completions.create(model=model, messages=[
            {"role": "system", "content": f"Translate the user's text into {NAMES[code]}. Keep object names "
                                          "understandable. Answer with the translation only."},
            {"role": "user", "content": text}])
        translated = (response.choices[0].message.content or "").strip()
    except Exception:
        return text
    return translated if 0 < len(translated) < 3 * len(text) + 200 else text


@dataclass
class ImageTurn:
    reply: str
    query: dict
    objects: list[dict] = field(default_factory=list)
    status: str = "ok"            # ok | need_area | nothing | limit | failed | blocked
    note: str = ""                # appended to the user's turn in history
    how: str = ""                 # rule | plain | none: how the search was built (for the log)
    cost_usd: float = 0.0


def photo_turn(client, nano_client, chat_model: str, message: str, query: dict, conversation: list[dict],
               image_b64: str, map_view, user: str, limits: ImageLimits, descriptors, tag_search) -> ImageTurn:
    """One turn with a photo. Raises ImageError for an upload that is no readable picture."""
    gate = image_gate(user, message, conversation)
    if not gate.allowed:
        return ImageTurn(gate.reply, query, status="blocked")
    image_bytes = prepare(image_b64)
    reached = limits.check(user)
    if reached:
        name, value = reached
        return ImageTurn(in_language(client, chat_model, LIMIT_REPLIES[name].format(n=value), message), query,
                         status="limit")
    scene, cost = call_scene(nano_client, image_bytes)
    del image_bytes
    limits.add_cost(cost)
    if not scene:
        return ImageTurn(in_language(client, chat_model, SCENE_FAILED, message), query, status="failed",
                         cost_usd=cost)
    objects = objects_from_scene(scene, descriptors, tag_search)
    scene = None                   # the scene sentence and the visible text go no further
    if not objects:
        return ImageTurn(in_language(client, chat_model, NOTHING_SEEN, message), query, status="nothing",
                         note=history_note([]), cost_usd=cost)
    turn = search_turn(client, chat_model, message, query, objects, map_view, descriptors, tag_search)
    turn.cost_usd = cost
    return turn


def search_turn(client, chat_model: str, message: str, query: dict, objects: list[dict], map_view,
                descriptors, tag_search, area: Area | None = None) -> ImageTurn:
    """The provisional search from the objects, or the area question when there is no area."""
    area = area or find_area(message, query, map_view)
    if area is None:
        text = f"From the photo I recognised: {_names(objects)}. {AREA_QUESTION}"
        return ImageTurn(in_language(client, chat_model, text, message), query, objects, status="need_area",
                         note=history_note(objects), how="none")
    built, how = provisional_query(objects, area, descriptors, tag_search)
    if built is None:
        return ImageTurn(in_language(client, chat_model, NOTHING_SEEN, message), query, objects, status="nothing",
                         note=history_note(objects), how=how)
    objects = mark_in_search(objects, built)
    return ImageTurn(in_language(client, chat_model, search_reply(objects, built, area, how), message), built,
                     objects, note=history_note(objects), how=how)


def picks_turn(client, chat_model: str, message: str, query: dict, objects: list[dict]) -> ImageTurn | None:
    """The chips the user picked, as the new search (None when they match the search already)."""
    if not picks_changed(objects, query):
        return None
    built = picks_query(objects, query)
    if built is None:
        return None
    objects = mark_in_search(objects, built)
    text = (f"I changed the search to {_names(objects, only_search=True)}. You can pick other objects, or tell me "
            "what to change.")
    return ImageTurn(in_language(client, chat_model, text, message), built, objects, how="picks")
