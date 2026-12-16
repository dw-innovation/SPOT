"""Build the image test set from Wikimedia Commons.

Openly licensed, geotagged photos around the places of `image_lab/places.json`, each with its
licence, author, file page and true (camera) location. Requests: at most 1 per second, a generic
User-Agent, every answer cached under `data/work/images/cache/`, so nothing is fetched twice.
Downloads are untrusted data: they go to `data/work/images/raw/` and are only read as images.

Command line:
    python -m spot_api.chat.image_lab.commons search                # candidates per place -> candidates.jsonl
    python -m spot_api.chat.image_lab.commons previews --per-place 6  # small previews for the hand screening
    python -m spot_api.chat.image_lab.commons select --hand hand/
                                                      # hand-chosen previews -> selection.json
    python -m spot_api.chat.image_lab.commons fetch --selection selection.json
                                                      # chosen files -> test/<id>.jpg (EXIF stripped)
    python -m spot_api.chat.image_lab.commons truth --selection selection.json \
        --hand hand/               # -> test/truth.jsonl with the dev/held-out split
"""

from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import random
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

# api/spot_api/chat/image_lab/commons.py -> api/ is three folders up
ROOT = Path(__file__).resolve().parents[3]
WORK = ROOT / "data" / "work" / "images"
CACHE = WORK / "cache"
RAW = WORK / "raw"
TEST = WORK / "test"
PLACES = ROOT / "data" / "chat" / "image_lab" / "places.json"

API = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "spot-image-research/0.1"
OPEN_LICENCES = ("cc0", "public domain", "pd", "cc by ", "cc by-sa", "cc-by", "cc-by-sa", "cc by 2", "cc by 3",
                 "cc by 4")
# Titles or categories that point at a person as the subject: never in the test set.
PERSON_WORDS = re.compile(
    r"\b(portrait|selfie|people|person|persons|man|men|woman|women|girl|boy|child|children|kid|"
    r"wedding|bride|musician|singer|performer|actor|actress|politician|player|concert|stage|"
    r"theatre photography|model|nude|crowd|protest|demonstration|family|friends|tourist)\b", re.I)
SPLIT_SEED = 20261211
HELD_OUT_IMAGES = 15
HIT_RADIUS_M = {"city": 300, "signage": 300, "non_latin": 300, "interior": 300,
                "countryside": 1000, "coast": 1000}

_last_request = 0.0


def prefer_ipv4() -> None:
    """Resolve hosts to IPv4 only: on this machine IPv6 connections hang for a minute first."""
    import socket

    if getattr(socket.getaddrinfo, "_ipv4_only", False):
        return
    original = socket.getaddrinfo

    def ipv4_only(host, port, family=0, *args, **kwargs):
        return original(host, port, socket.AF_INET, *args, **kwargs)

    ipv4_only._ipv4_only = True
    socket.getaddrinfo = ipv4_only


def _get(url: str, binary: bool = False, cache: bool = True):
    """GET with the cache and at most one request per second."""
    global _last_request
    prefer_ipv4()
    key = hashlib.sha256(url.encode()).hexdigest()[:32]
    path = (RAW if binary else CACHE) / (key + (".bin" if binary else ".json"))
    if cache and path.exists():
        data = path.read_bytes()
        return data if binary else json.loads(data)
    wait = 1.05 - (time.monotonic() - _last_request)
    if wait > 0:
        time.sleep(wait)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                data = response.read()
            break
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 503) and attempt < 3:
                time.sleep(5 * (attempt + 1))
                continue
            raise
    _last_request = time.monotonic()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data if binary else json.loads(data)


def plain(value: str) -> str:
    """Text of an extmetadata HTML value."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()


def is_open_licence(short_name: str) -> bool:
    name = (short_name or "").strip().lower()
    if not name or "nc" in name.split("-") or "-nd" in name or " nd" in name:
        return False
    return name.startswith(OPEN_LICENCES) or name in ("cc0", "public domain")


def mentions_person(text: str) -> bool:
    return bool(PERSON_WORDS.search(text or ""))


def search_url(lat: float, lon: float, radius_m: int, limit: int = 50) -> str:
    params = {
        "action": "query", "generator": "geosearch", "ggscoord": f"{lat}|{lon}",
        "ggsradius": str(max(10, min(int(radius_m), 10000))), "ggsnamespace": "6", "ggslimit": str(limit),
        "prop": "imageinfo|coordinates", "coprop": "type|dim", "coprimary": "all",
        "iiprop": "url|size|mime|extmetadata", "iiurlwidth": "640",
        "iiextmetadatafilter": "LicenseShortName|LicenseUrl|Artist|DateTimeOriginal|ImageDescription|Categories",
        "format": "json", "formatversion": "2",
    }
    return API + "?" + urllib.parse.urlencode(params)


def candidate_rows(place: dict, answer: dict) -> list[dict]:
    """Usable files of one geosearch answer: an open licence, a JPEG of at least 1,200 px,
    a camera location, no person in the title or categories."""
    rows = []
    for page in (answer.get("query") or {}).get("pages", []):
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        licence = plain((meta.get("LicenseShortName") or {}).get("value", ""))
        categories = (meta.get("Categories") or {}).get("value", "")
        coords = [c for c in page.get("coordinates") or [] if c.get("type") in (None, "camera")]
        if not coords or info.get("mime") != "image/jpeg" or max(info.get("width", 0), info.get("height", 0)) < 1200:
            continue
        if not is_open_licence(licence) or mentions_person(page["title"] + " " + categories.replace("|", " ")):
            continue
        camera = next((c for c in coords if c.get("type") == "camera"), coords[0])
        rows.append({
            "place": place["place"], "category": place["category"], "title": page["title"],
            "pageid": page["pageid"], "lat": camera["lat"], "lon": camera["lon"],
            "coord_type": camera.get("type") or "unknown", "licence": licence,
            "licence_url": plain((meta.get("LicenseUrl") or {}).get("value", "")),
            "artist": plain((meta.get("Artist") or {}).get("value", ""))[:200],
            "date": plain((meta.get("DateTimeOriginal") or {}).get("value", ""))[:40],
            "page_url": info.get("descriptionurl", ""), "file_url": info.get("url", ""),
            "preview_url": info.get("thumburl", ""), "width": info.get("width"), "height": info.get("height"),
            "categories": categories[:400],
        })
    return rows


def cmd_search(args) -> None:
    places = json.loads(PLACES.read_text())
    out = WORK / "candidates.jsonl"
    WORK.mkdir(parents=True, exist_ok=True)
    total = 0
    with open(out, "w", encoding="utf-8") as handle:
        for place in places:
            answer = _get(search_url(place["lat"], place["lon"], place["radius_search_m"]))
            rows = candidate_rows(place, answer)
            total += len(rows)
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(f"{place['place']}: {len(rows)} candidates")
    print(f"{total} candidates -> {out}")


def _image_bytes_to_jpeg(data: bytes, long_side: int) -> bytes:
    """Decode, downscale to `long_side`, and re-encode without any metadata (EXIF, XMP, ICC)."""
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(data)) as image:
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((long_side, long_side))
        clean = Image.new("RGB", image.size)
        clean.paste(image)
        buffer = io.BytesIO()
        clean.save(buffer, "JPEG", quality=90)
        return buffer.getvalue()


def cmd_previews(args) -> None:
    rows = [json.loads(line) for line in open(WORK / "candidates.jsonl", encoding="utf-8")]
    out = WORK / "previews"
    out.mkdir(parents=True, exist_ok=True)
    by_place: dict[str, list] = {}
    for row in rows:
        by_place.setdefault(row["place"], []).append(row)
    index = []
    for place, items in by_place.items():
        rng = random.Random(f"{SPLIT_SEED}-{place}")
        items = sorted(items, key=lambda r: r["pageid"])
        rng.shuffle(items)
        for n, row in enumerate(items[: args.per_place]):
            name = f"{place}__{n}.jpg"
            if not (out / name).exists():
                (out / name).write_bytes(_image_bytes_to_jpeg(_get(row["preview_url"], binary=True), 640))
            index.append({"preview": name, **row})
    (out / "index.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in index))
    print(f"{len(index)} previews -> {out}")


def hand_rows(hand_dir: Path) -> list[dict]:
    """The hand lists (every `*.json` of the folder but the `*_rejected.json` ones)."""
    rows = []
    for path in sorted(Path(hand_dir).glob("*.json")):
        if not path.stem.endswith("_rejected"):
            rows.extend(json.loads(path.read_text()))
    return rows


def cmd_select(args) -> None:
    index = {r["preview"]: r for r in map(json.loads, open(WORK / "previews" / "index.jsonl", encoding="utf-8"))}
    selection = []
    for h in hand_rows(Path(args.hand)):
        row = index[h["preview"]]
        selection.append({"id": h["id"], "place": row["place"], "category": h.get("category") or row["category"],
                          **{k: row[k] for k in ("title", "lat", "lon", "coord_type", "licence", "licence_url",
                                                 "artist", "page_url", "date")}})
    out = WORK / "selection.json"
    out.write_text(json.dumps(selection, ensure_ascii=False, indent=1))
    print(f"{len(selection)} images -> {out}")


def cmd_fetch(args) -> None:
    selection = json.loads(Path(args.selection).read_text())
    TEST.mkdir(parents=True, exist_ok=True)
    for item in selection:
        target = TEST / f"{item['id']}.jpg"
        if target.exists():
            continue
        answer = _get(API + "?" + urllib.parse.urlencode({
            "action": "query", "titles": item["title"], "prop": "imageinfo", "iiprop": "url",
            "iiurlwidth": "1600", "format": "json", "formatversion": "2"}))
        url = answer["query"]["pages"][0]["imageinfo"][0]["thumburl"]
        target.write_bytes(_image_bytes_to_jpeg(_get(url, binary=True), 1600))
        print(item["id"], "fetched")


def split_places(places: list[str], counts: dict[str, int], seed: int = SPLIT_SEED,
                 held_out: int = HELD_OUT_IMAGES) -> set[str]:
    """Held-out places (all images of a place stay on one side), drawn in a seeded order until
    they hold `held_out` images."""
    order = sorted(places)
    random.Random(seed).shuffle(order)
    chosen, n = set(), 0
    for place in order:
        if n + counts[place] <= held_out:
            chosen.add(place)
            n += counts[place]
        if n == held_out:
            break
    return chosen


def cmd_truth(args) -> None:
    selection = json.loads(Path(args.selection).read_text())
    hand_dir = Path(args.hand)
    hand = {row["id"]: row for row in hand_rows(hand_dir)}
    counts: dict[str, int] = {}
    for item in selection:
        counts[item["place"]] = counts.get(item["place"], 0) + 1
    held = split_places(list(counts), counts)
    rows = []
    for item in selection:
        h = hand[item["id"]]
        rows.append({
            "id": item["id"], "file": f"{item['id']}.jpg", "place": item["place"], "category": item["category"],
            "split": "held_out" if item["place"] in held else "dev",
            "lat": item["lat"], "lon": item["lon"], "coord_type": item["coord_type"],
            "hit_radius_m": HIT_RADIUS_M[item["category"]],
            "objects": h["objects"], "key_objects": h.get("key_objects", []), "visible_text": h.get("visible_text", []),
            "scene": h.get("scene", ""),
            "licence": item["licence"], "licence_url": item.get("licence_url", ""), "artist": item["artist"],
            "title": item["title"], "page_url": item["page_url"], "date": item.get("date", ""),
        })
    out = TEST / "truth.jsonl"
    out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    print(f"{len(rows)} images ({sum(r['split'] == 'held_out' for r in rows)} held-out) -> {out}")


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("search")
    p = sub.add_parser("previews")
    p.add_argument("--per-place", type=int, default=6)
    p = sub.add_parser("select")
    p.add_argument("--hand", required=True)
    p = sub.add_parser("fetch")
    p.add_argument("--selection", required=True)
    p = sub.add_parser("truth")
    p.add_argument("--selection", required=True)
    p.add_argument("--hand", required=True)
    args = parser.parse_args(argv)
    {"search": cmd_search, "previews": cmd_previews, "select": cmd_select, "fetch": cmd_fetch, "truth": cmd_truth}[args.cmd](args)


if __name__ == "__main__":
    main()
