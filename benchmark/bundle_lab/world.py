"""How the world tags it: taginfo counts, the OSM wiki and the iD tagging schema, against the bundle sheet.

    python -m bundle_lab.world fetch           # cached downloads, 1 request/s (data/work/taginfo/, data/work/world/)
    python -m bundle_lab.world report          # data/work/bundles/world.xlsx + data/work/session3/world_summary.json
    python -m bundle_lab.world wiki-phrases    # iD preset names and terms -> retrieval source `wiki`

Sources (all public, fetched once and cached on disk; generic User-Agent, nothing from the prompt
logs goes into a request):
- taginfo (taginfo.openstreetmap.org, API v4): the popular tags (every tag taginfo lists as
  popular, with counts per object type), the 2,997 most used keys, `tag/stats` for every sheet tag
  that is not among the popular ones, `key/stats` for every sheet key that is not among the top
  keys, and the top 50 values of each property candidate (`PROPERTY_KEYS`).
- the OSM wiki: `Template:Deprecated_features` (deprecated tags and their replacements), the
  categories of key and tag pages with status "deprecated", and the tags linked from
  `Map_features`.
- the iD tagging schema (`ID_SCHEMA`, pinned): presets (tags, search terms), `deprecated.json`,
  and the preset names and terms in English and in the prompt logs' main languages (`LANGS`).

`report` writes one workbook with the sheet's tags and their world counts, the coverage figures,
the top uncovered tags, unused and deprecated sheet tags, the property candidates' value
distributions, the iD terms per bundle, and a check of `SPOT_bundle_enhancer`'s suggestions.

Coverage counts tag uses (taginfo counts objects per key=value), over the popular tags of the
feature keys in `MAIN_KEYS`: "exact" when a bundle holds that key=value (alone or in an AND
group), "with wildcards" when a bundle also holds `key=***any***` on its own.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

from .retrieval import TESTSET, canon_imr, load_testset, norm, split_70_30, write_testset
from .sheet import Bundle, bundles, read_sheet, tags_to_imr

ROOT = Path(os.environ.get("SPOT_CHATBOT_DIR") or Path(__file__).resolve().parents[2] / "api" / "tools" / "chat")   # the chat scripts (data/work, spot_api.chat)
WORK = ROOT / "data" / "work"
TAGINFO_CACHE = WORK / "taginfo"
WORLD_CACHE = WORK / "world"
OUT = WORK / "session3"
BASE_SHEET = WORK / "bundles" / "base.xlsx"
WORLD_XLSX = WORK / "bundles" / "world.xlsx"
ENHANCER = Path(os.environ.get("SPOT_ENHANCER_REPORT", ROOT.parent / "SPOT_bundle_enhancer" / "second_ever_report"))

USER_AGENT = "spot-bundle-research/0.1"
TAGINFO = "https://taginfo.openstreetmap.org/api/4"
WIKI_API = "https://wiki.openstreetmap.org/w/api.php"
ID_VERSION = "7.3.0"
ID_SCHEMA = f"https://cdn.jsdelivr.net/npm/@openstreetmap/id-tagging-schema@{ID_VERSION}/dist"
LANGS = ["en", "de", "fr", "it", "es", "nl", "uk", "ru"]   # the prompt logs' main languages
MIN_INTERVAL = 1.0                                           # seconds between requests to one host
RARE = 100                                                   # "almost no use": fewer objects than this

# Keys that make a feature what it is (the "main tag"); attributes such as cuisine are not among them.
MAIN_KEYS = ("amenity shop building highway landuse natural leisure tourism man_made railway waterway power "
             "historic office craft healthcare emergency aeroway aerialway public_transport barrier military "
             "place boundary club geological telecom water wetland advertising attraction cemetery "
             "piste:type route sport landcover").split()

# Attributes users ask for (session 2) and the plan's list: value distributions are fetched for these.
PROPERTY_KEYS = ("opening_hours phone contact:phone website contact:website email contact:email wheelchair "
                 "toilets:wheelchair access fee cuisine diet:vegetarian diet:vegan religion denomination operator "
                 "brand material colour building:colour roof:colour roof:shape roof:material building:material "
                 "height building:levels roof:levels min_height ele surface lit smoking outdoor_seating "
                 "internet_access capacity maxspeed lanes oneway start_date addr:housenumber addr:street name level "
                 "layer stars drive_through delivery takeaway healthcare:speciality covered shelter bench "
                 "heritage wikidata payment:cash payment:credit_cards changing_table air_conditioning "
                 "description").split()


# ----- fetching ------------------------------------------------------------- #

def prefer_ipv4() -> None:
    """Try IPv4 addresses first: on this network IPv6 connects hang until the timeout (curl falls
    back at once, urllib does not)."""
    import socket
    if getattr(socket.getaddrinfo, "_ipv4_first", False):
        return
    original = socket.getaddrinfo

    def getaddrinfo(*args, **kwargs):
        return sorted(original(*args, **kwargs), key=lambda a: a[0] != socket.AF_INET)
    getaddrinfo._ipv4_first = True
    socket.getaddrinfo = getaddrinfo


class Fetcher:
    """GET with an on-disk cache (one file per URL) and at most one request per MIN_INTERVAL per host."""

    def __init__(self, cache_dir: Path, offline: bool = False):
        self.cache_dir = Path(cache_dir)
        self.offline = offline
        self.last: dict[str, float] = {}
        self.requests = 0

    def path(self, url: str) -> Path:
        return self.cache_dir / (hashlib.sha1(url.encode()).hexdigest() + ".json")

    def get(self, url: str, params: dict | None = None, raw: bool = False):
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"
        path = self.path(url)
        if path.exists():
            text = path.read_text("utf-8")
            return text if raw else json.loads(text)
        if self.offline:
            raise FileNotFoundError(f"not cached: {url}")
        prefer_ipv4()
        host = urllib.parse.urlparse(url).netloc
        for attempt in range(5):
            wait = self.last.get(host, 0) + MIN_INTERVAL - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self.last[host] = time.monotonic()
            try:
                request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(request, timeout=120) as response:
                    text = response.read().decode("utf-8")
                break
            except Exception as error:   # 429, 5xx, timeouts: back off and retry
                if attempt == 4:
                    raise
                print(f"  retry {attempt + 1} after {error!r}: {url[:120]}")
                time.sleep(10 * (attempt + 1))
        self.requests += 1
        if not raw:
            json.loads(text)   # do not cache what is not JSON
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, "utf-8")
        return text if raw else json.loads(text)


def taginfo_pages(fetch: Fetcher, endpoint: str, params: dict, limit: int | None = None) -> list[dict]:
    rows, page = [], 1
    while True:
        data = fetch.get(f"{TAGINFO}/{endpoint}", {**params, "page": page, "rp": 999})
        rows += data["data"]
        if not data["data"] or len(rows) >= (limit or data["total"]) or len(rows) >= data["total"]:
            return rows[:limit] if limit else rows
        page += 1


# ----- the sheet's tags ------------------------------------------------------ #

def is_wildcard(value: str) -> bool:
    return value.startswith("***") and value.endswith("***")


def bundle_filters(bundle: Bundle) -> list[dict]:
    """The bundle's filters as {key, operator, value, in_and, group}; group numbers the alternatives
    (a filter alone, or one AND group) of the bundle's top-level OR."""
    out: list[dict] = []
    imr = tags_to_imr(bundle.tags)
    top = imr[0] if imr else {}
    alternatives = top.get("or", [top]) if isinstance(top, dict) else []
    for group, alt in enumerate(alternatives):
        if not isinstance(alt, dict):
            continue
        if "and" in alt:
            for f in alt["and"]:
                if "key" in f:
                    out.append({**f, "in_and": True, "group": group})
        elif "key" in alt:
            out.append({**alt, "in_and": False, "group": group})
    return out


def sheet_tag_index(sheet_bundles: list[Bundle]) -> dict:
    """exact: (key, value) -> bundle ids (operator "=", concrete value); any: key -> bundle ids holding
    key=***any*** on its own; keys: key -> bundle ids using the key at all; regex: (key, pattern) -> ids."""
    exact, any_, keys, regex = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    for b in sheet_bundles:
        for f in bundle_filters(b):
            k, op, v = f["key"], f["operator"], f["value"]
            if b.id not in keys[k]:
                keys[k].append(b.id)
            if op == "=" and not is_wildcard(v):
                if b.id not in exact[(k, v)]:
                    exact[(k, v)].append(b.id)
            elif op == "=" and v == "***any***" and not f["in_and"]:
                if b.id not in any_[k]:
                    any_[k].append(b.id)
            elif op == "~" and not is_wildcard(v):
                regex[(k, v)].append(b.id)
    return {"exact": dict(exact), "any": dict(any_), "keys": dict(keys), "regex": dict(regex)}


def covers(index: dict, key: str, value: str, wildcards: bool = True) -> bool:
    if (key, value) in index["exact"]:
        return True
    for (k, pattern) in index["regex"]:
        if k == key:
            try:
                if re.search(pattern, value):
                    return True
            except re.error:
                pass
    return wildcards and key in index["any"]


# ----- fetch ------------------------------------------------------------------ #

def fetch_all(sheet=BASE_SHEET) -> dict:
    taginfo = Fetcher(TAGINFO_CACHE)
    world = Fetcher(WORLD_CACHE)
    index = sheet_tag_index(bundles(read_sheet(sheet)))
    summary = {}

    popular = taginfo_pages(taginfo, "tags/popular", {"sortname": "count_all", "sortorder": "desc"})
    print(f"popular tags: {len(popular)}")
    top_keys = taginfo_pages(taginfo, "keys/all", {"sortname": "count_all", "sortorder": "desc"}, limit=2997)
    print(f"top keys: {len(top_keys)}")
    known_tags = {(t["key"], t["value"]) for t in popular}
    known_keys = {k["key"] for k in top_keys}

    sheet_keys = sorted(set(index["keys"]) | set(PROPERTY_KEYS))
    for key in sheet_keys:
        if key not in known_keys:
            taginfo.get(f"{TAGINFO}/key/stats", {"key": key})
    missing_tags = sorted(t for t in index["exact"] if t not in known_tags)
    print(f"sheet tags not among the popular ones: {len(missing_tags)} (tag/stats each)")
    for i, (key, value) in enumerate(missing_tags, 1):
        taginfo.get(f"{TAGINFO}/tag/stats", {"key": key, "value": value})
        if i % 100 == 0:
            print(f"  {i}/{len(missing_tags)}")
    for key in PROPERTY_KEYS:
        taginfo.get(f"{TAGINFO}/key/values", {"key": key, "page": 1, "rp": 50,
                                               "sortname": "count_all", "sortorder": "desc"})
    # wiki descriptions of the most used uncovered main tags (candidates for new bundles)
    for t in uncovered(popular, index)[:300]:
        taginfo.get(f"{TAGINFO}/tag/wiki_pages", {"key": t["key"], "value": t["value"]})

    world.get(WIKI_API, {"action": "parse", "page": "Template:Deprecated_features", "prop": "wikitext",
                         "format": "json", "formatversion": 2})
    world.get(WIKI_API, {"action": "parse", "page": "Map_features", "prop": "links",
                         "format": "json", "formatversion": 2})
    for category in ('Category:Tag descriptions with status "deprecated"',
                     'Category:Key descriptions with status "deprecated"'):
        wiki_category(world, category)
    world.get(f"{ID_SCHEMA}/presets.json")
    world.get(f"{ID_SCHEMA}/deprecated.json")
    for lang in LANGS:
        world.get(f"{ID_SCHEMA}/translations/{lang}.json")
    summary["requests"] = {"taginfo": taginfo.requests, "wiki_and_id": world.requests}
    print(f"new requests: {summary['requests']}")
    return summary


def wiki_category(fetch: Fetcher, category: str) -> list[str]:
    titles, cont = [], {}
    while True:
        data = fetch.get(WIKI_API, {"action": "query", "list": "categorymembers", "cmtitle": category,
                                    "cmlimit": 500, "format": "json", **cont})
        titles += [m["title"] for m in data["query"]["categorymembers"]]
        if "continue" not in data:
            return titles
        cont = {"cmcontinue": data["continue"]["cmcontinue"]}


def uncovered(popular: list[dict], index: dict, wildcards: bool = False) -> list[dict]:
    """Popular main-key tags no bundle holds, most used first."""
    rows = [t for t in popular if t["key"] in MAIN_KEYS and not covers(index, t["key"], t["value"], wildcards)]
    return sorted(rows, key=lambda t: -t["count_all"])


# ----- parsing the downloads ---------------------------------------------------- #

TAG_TEMPLATE = re.compile(r"\{\{\s*[Tt]ag\s*\|([^|}]*)(?:\|([^|}]*))?")


def parse_deprecated_template(wikitext: str) -> list[dict]:
    """Rows of Template:Deprecated_features: key, value ('' for a whole key), suggested tags (text)."""
    rows = []
    for item in re.split(r"\{\{Deprecated features/item", wikitext)[1:]:
        fields = dict(re.findall(r"\|\s*(dkey|dvalue|suggestion)\s*=\s*(.*?)(?=\n\||\}\}\s*$|\|\s*\w+\s*=)", item,
                                 flags=re.S))
        key = fields.get("dkey", "").strip()
        if not key:
            continue
        suggestion = fields.get("suggestion", "")
        repl = ["=".join(p for p in (k.strip(), v.strip()) if p) for k, v in TAG_TEMPLATE.findall(suggestion)]
        rows.append({"key": key, "value": fields.get("dvalue", "").strip(), "replacement": ", ".join(repl),
                     "source": "wiki Deprecated_features"})
    return rows


def parse_wiki_titles(titles: list[str]) -> list[tuple[str, str]]:
    """'Tag:amenity=bar' -> (amenity, bar); 'Key:wood' -> (wood, ''). Wiki titles show underscores as
    spaces ('Tag:cycleway=opposite lane'), so spaces become underscores again in keys and values."""
    out = []
    for t in titles:
        if t.startswith("Tag:") and "=" in t:
            k, v = t[4:].split("=", 1)
            out.append((k.replace(" ", "_"), v.replace(" ", "_")))
        elif t.startswith("Key:"):
            out.append((t[4:].replace(" ", "_"), ""))
    return out


def parse_id_deprecated(items: list[dict]) -> list[dict]:
    """iD's deprecated.json: single-tag 'old' entries as key, value ('' when the value is '*'); entries whose
    replacement keeps the old tag (e.g. railway=platform -> + public_transport=platform) are upgrades, left out."""
    rows = []
    for item in items:
        old, new = item.get("old", {}), item.get("replace", {})
        if len(old) != 1:
            continue
        (k, v), = old.items()
        if new.get(k) == v:   # the old tag stays: an upgrade (add a tag), not a deprecation
            continue
        rows.append({"key": k, "value": "" if v == "*" else v,
                     "replacement": ", ".join(f"{a}={b}" for a, b in new.items()), "source": "iD deprecated.json"})
    return rows


def as_list(value, sep: str) -> list[str]:
    """iD terms and aliases: a list (schema 7) or a separated string (older translations)."""
    items = value if isinstance(value, list) else (value or "").split(sep)
    return [t.strip() for t in items if isinstance(t, str) and t.strip()]


def id_presets(presets: dict, translations: dict[str, dict]) -> list[dict]:
    """Searchable iD presets with their tags and, per language, name and terms (aliases included)."""
    out = []
    for pid, p in presets.items():
        if pid.startswith("@") or p.get("searchable") is False or not p.get("tags"):
            continue
        row = {"preset": pid, "tags": p["tags"], "terms_en_schema": p.get("terms", [])}
        for lang, tr in translations.items():
            entry = (tr.get(lang, {}).get("presets", {}).get("presets", {}).get(pid)) or {}
            terms = as_list(entry.get("terms"), ",") + as_list(entry.get("aliases"), "\n")
            row[f"name_{lang}"] = entry.get("name", "")
            row[f"terms_{lang}"] = terms
        out.append(row)
    return out


def preset_bundles(tags: dict, sheet_bundles: list[Bundle]) -> list[str]:
    """Bundles with an alternative (a filter alone or an AND group) whose tags equal the preset's tags.
    Presets with a '*' value match nothing."""
    if any(v == "*" for v in tags.values()):
        return []
    want = set(tags.items())
    ids = []
    for b in sheet_bundles:
        groups: dict[int, set] = defaultdict(set)
        for f in bundle_filters(b):
            if f["operator"] == "=":
                groups[f["group"]].add((f["key"], f["value"]))
            else:
                groups[f["group"]].add(("~", f["key"]))
        if any(g == want for g in groups.values()):
            ids.append(b.id)
    return ids


# ----- report ------------------------------------------------------------------ #

def load_cached(sheet=BASE_SHEET) -> dict:
    taginfo = Fetcher(TAGINFO_CACHE, offline=True)
    world = Fetcher(WORLD_CACHE, offline=True)
    popular = taginfo_pages(taginfo, "tags/popular", {"sortname": "count_all", "sortorder": "desc"})
    top_keys = taginfo_pages(taginfo, "keys/all", {"sortname": "count_all", "sortorder": "desc"}, limit=2997)
    tw = world.get(WIKI_API, {"action": "parse", "page": "Template:Deprecated_features", "prop": "wikitext",
                              "format": "json", "formatversion": 2})["parse"]["wikitext"]
    mf = world.get(WIKI_API, {"action": "parse", "page": "Map_features", "prop": "links",
                              "format": "json", "formatversion": 2})["parse"]["links"]
    dep_titles = []
    for category in ('Category:Tag descriptions with status "deprecated"',
                     'Category:Key descriptions with status "deprecated"'):
        dep_titles += wiki_category(world, category)
    translations = {lang: world.get(f"{ID_SCHEMA}/translations/{lang}.json") for lang in LANGS}
    return {"taginfo": taginfo, "popular": popular, "top_keys": top_keys, "deprecated_template": tw,
            "map_features": [l["title"] for l in mf], "deprecated_titles": dep_titles,
            "presets": world.get(f"{ID_SCHEMA}/presets.json"),
            "id_deprecated": world.get(f"{ID_SCHEMA}/deprecated.json"), "translations": translations}


def tag_counts(data: dict, key: str, value: str) -> dict:
    """count_all / nodes / ways / relations of key=value (value '' = the whole key), from the cache."""
    for t in data["_popular_by_tag"].get((key, value), []):
        return {"all": t["count_all"], "nodes": t["count_nodes"], "ways": t["count_ways"],
                "relations": t["count_relations"]}
    if value == "":
        k = data["_keys"].get(key)
        if k:
            return {"all": k["count_all"], "nodes": k["count_nodes"], "ways": k["count_ways"],
                    "relations": k["count_relations"]}
        stats = data["taginfo"].get(f"{TAGINFO}/key/stats", {"key": key})["data"]
    else:
        try:
            stats = data["taginfo"].get(f"{TAGINFO}/tag/stats", {"key": key, "value": value})["data"]
        except FileNotFoundError:
            return {}
    return {s["type"]: s["count"] for s in stats}


def report(sheet=BASE_SHEET, out=WORLD_XLSX) -> dict:
    import pandas as pd

    data = load_cached(sheet)
    data["_popular_by_tag"] = defaultdict(list)
    for t in data["popular"]:
        data["_popular_by_tag"][(t["key"], t["value"])].append(t)
    data["_keys"] = {k["key"]: k for k in data["top_keys"]}
    sheet_bundles = bundles(read_sheet(sheet))
    by_id = {b.id: b for b in sheet_bundles}
    index = sheet_tag_index(sheet_bundles)
    map_features = set(parse_wiki_titles(data["map_features"]))
    deprecated = (parse_deprecated_template(data["deprecated_template"])
                  + parse_id_deprecated(data["id_deprecated"])
                  + [{"key": k, "value": v, "replacement": "", "source": "wiki status deprecated"}
                     for k, v in parse_wiki_titles(data["deprecated_titles"])])
    dep_index: dict[tuple, list] = defaultdict(list)
    for d in deprecated:
        dep_index[(d["key"], d["value"])].append(d)

    # 1. every sheet tag with its world counts
    rows = []
    for (key, value), ids in sorted(index["exact"].items()):
        c = tag_counts(data, key, value)
        deps = dep_index.get((key, value), []) + dep_index.get((key, ""), [])
        rows.append({"key": key, "value": value, "bundles": len(ids), "bundle_ids": " ".join(ids),
                     "count_all": c.get("all", 0), "nodes": c.get("nodes", 0), "ways": c.get("ways", 0),
                     "relations": c.get("relations", 0), "in_map_features": (key, value) in map_features,
                     "deprecated": "; ".join(sorted({d["source"] for d in deps})),
                     "replacement": "; ".join(sorted({d["replacement"] for d in deps if d["replacement"]}))})
    sheet_tags = pd.DataFrame(rows)
    key_rows = []
    for key, ids in sorted(index["keys"].items()):
        c = tag_counts(data, key, "")
        key_rows.append({"key": key, "bundles": len(ids), "count_all": c.get("all", 0),
                         "any_bundles": len(index["any"].get(key, [])),
                         "deprecated": "; ".join(sorted({d["source"] for d in dep_index.get((key, ""), [])}))})
    sheet_keys = pd.DataFrame(key_rows)

    # 2. coverage over the popular main-key tags
    main = [t for t in data["popular"] if t["key"] in MAIN_KEYS]
    total = sum(t["count_all"] for t in main)
    exact = sum(t["count_all"] for t in main if covers(index, t["key"], t["value"], False))
    wild = sum(t["count_all"] for t in main if covers(index, t["key"], t["value"], True))
    by = [t for t in main if (t["key"], t["value"]) != ("building", "yes")]
    total_nb = sum(t["count_all"] for t in by)
    exact_nb = sum(t["count_all"] for t in by if covers(index, t["key"], t["value"], False))
    wild_nb = sum(t["count_all"] for t in by if covers(index, t["key"], t["value"], True))
    per_key = []
    for key in MAIN_KEYS:
        ts = [t for t in main if t["key"] == key]
        if not ts:
            continue
        s = sum(t["count_all"] for t in ts)
        per_key.append({"key": key, "popular_tags": len(ts), "uses": s,
                        "covered_tags": sum(covers(index, t["key"], t["value"], False) for t in ts),
                        "share_exact": round(sum(t["count_all"] for t in ts
                                                 if covers(index, t["key"], t["value"], False)) / s, 4),
                        "share_with_wildcards": round(sum(t["count_all"] for t in ts
                                                          if covers(index, t["key"], t["value"], True)) / s, 4)})
    coverage = {
        "popular_tags": len(data["popular"]), "popular_main_tags": len(main),
        "main_tags_covered_exact": sum(covers(index, t["key"], t["value"], False) for t in main),
        "share_uses_exact": round(exact / total, 4), "share_uses_with_wildcards": round(wild / total, 4),
        "share_uses_exact_without_building_yes": round(exact_nb / total_nb, 4),
        "share_uses_with_wildcards_without_building_yes": round(wild_nb / total_nb, 4),
    }

    # 3. top uncovered main tags (no wildcard counted), with the wiki description where fetched
    unc = []
    for t in uncovered(data["popular"], index)[:500]:
        desc = ""
        try:
            pages = data["taginfo"].get(f"{TAGINFO}/tag/wiki_pages", {"key": t["key"], "value": t["value"]})["data"]
            en = [p for p in pages if p.get("lang") == "en"] or pages
            desc = en[0].get("description", "") if en else ""
        except FileNotFoundError:
            pass
        unc.append({"key": t["key"], "value": t["value"], "count_all": t["count_all"],
                    "nodes": t["count_nodes"], "ways": t["count_ways"], "relations": t["count_relations"],
                    "in_wiki": bool(t["in_wiki"]), "in_map_features": (t["key"], t["value"]) in map_features,
                    "key_has_any_bundle": t["key"] in index["any"],
                    "deprecated": "; ".join(sorted({d["source"] for d in dep_index.get((t["key"], t["value"]), [])})),
                    "description": desc})
    uncovered_df = pd.DataFrame(unc)
    unused = sheet_tags[sheet_tags["count_all"] < RARE].sort_values("count_all")
    dep_df = sheet_tags[sheet_tags["deprecated"] != ""]
    dep_keys = sheet_keys[sheet_keys["deprecated"] != ""]

    # 4. property candidates
    prop_rows, value_rows = [], []
    for key in PROPERTY_KEYS:
        c = tag_counts(data, key, "")
        values = data["taginfo"].get(f"{TAGINFO}/key/values", {"key": key, "page": 1, "rp": 50,
                                                                "sortname": "count_all", "sortorder": "desc"})
        prop_rows.append({"key": key, "count_all": c.get("all", 0), "nodes": c.get("nodes", 0),
                          "ways": c.get("ways", 0), "distinct_values": values["total"],
                          "in_sheet_bundles": len(index["keys"].get(key, [])),
                          "top_values": ", ".join(f"{v['value']} ({v['count']})" for v in values["data"][:10])})
        for v in values["data"]:
            value_rows.append({"key": key, "value": v["value"], "count": v["count"],
                               "fraction": v["fraction"], "in_wiki": v.get("in_wiki", False)})

    # 5. iD terms per bundle (descriptor candidates, all languages)
    presets = id_presets(data["presets"], data["translations"])
    id_rows = []
    for p in presets:
        ids = preset_bundles(p["tags"], sheet_bundles)
        row = {"preset": p["preset"], "tags": ", ".join(f"{k}={v}" for k, v in p["tags"].items()),
               "bundle_ids": " ".join(ids)}
        for lang in LANGS:
            row[f"name_{lang}"] = p[f"name_{lang}"]
            row[f"terms_{lang}"] = " | ".join(p[f"terms_{lang}"])
        if ids:
            have = {d for i in ids for d in by_id[i].descriptors}
            new = [t for t in [p["name_en"], *p["terms_en"]] if t and norm(t) not in have]
            row["en_not_in_bundle"] = " | ".join(dict.fromkeys(new))
        id_rows.append(row)
    id_df = pd.DataFrame(id_rows)

    # 6. the enhancer's suggestions, checked against these sources
    enh = enhancer_check(data, index, dep_index, map_features, presets)

    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(out) as xl:
        pd.DataFrame([{"figure": k, "value": v} for k, v in coverage.items()]).to_excel(xl, sheet_name="coverage", index=False)
        pd.DataFrame(per_key).to_excel(xl, sheet_name="coverage_per_key", index=False)
        uncovered_df.to_excel(xl, sheet_name="top_uncovered", index=False)
        sheet_tags.to_excel(xl, sheet_name="sheet_tags", index=False)
        sheet_keys.to_excel(xl, sheet_name="sheet_keys", index=False)
        unused.to_excel(xl, sheet_name="unused_sheet_tags", index=False)
        dep_df.to_excel(xl, sheet_name="deprecated_sheet_tags", index=False)
        dep_keys.to_excel(xl, sheet_name="deprecated_sheet_keys", index=False)
        pd.DataFrame(prop_rows).to_excel(xl, sheet_name="property_keys", index=False)
        pd.DataFrame(value_rows).to_excel(xl, sheet_name="property_values", index=False)
        id_df.to_excel(xl, sheet_name="id_presets", index=False)
        for name, df in enh.items():
            df.to_excel(xl, sheet_name=f"enhancer_{name}", index=False)
        pd.DataFrame(deprecated).to_excel(xl, sheet_name="deprecated_world", index=False)
    summary = {"coverage": coverage, "sheet_tags": len(sheet_tags), "sheet_keys": len(sheet_keys),
               "sheet_tags_unused_lt_100": int((sheet_tags["count_all"] < RARE).sum()),
               "sheet_tags_zero": int((sheet_tags["count_all"] == 0).sum()),
               "sheet_tags_deprecated": len(dep_df), "sheet_keys_deprecated": len(dep_keys),
               "deprecated_world_rows": len(deprecated),
               "id_presets": len(id_df), "id_presets_with_bundle": int((id_df["bundle_ids"] != "").sum()),
               "top_uncovered": [f"{r['key']}={r['value']} {r['count_all']}" for r in unc[:40]],
               "enhancer": {k: v["verdict"].value_counts().to_dict() for k, v in enh.items()}}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "world_summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), "utf-8")
    return summary


def enhancer_check(data, index, dep_index, map_features, presets) -> dict:
    """Each tag the enhancer proposed (new bundles) or called deprecated, against taginfo, the wiki, iD and
    the base sheet. Merge and split suggestions refer to the old 534-bundle ids and are left to session 4."""
    import pandas as pd

    id_tags = {tuple(sorted(p["tags"].items())) for p in presets}
    out = {}
    path = ENHANCER / "new_bundles.csv"
    if path.exists():
        rows = []
        for r in pd.read_csv(path).to_dict(orient="records"):
            b = Bundle(id=str(r.get("index")), descriptors=(), tags=str(r.get("tags", "")), kind="core",
                       geometry="")
            for f in bundle_filters(b):
                k, v = f["key"], f["value"]
                value = "" if is_wildcard(v) or v == "*" else v
                c = tag_counts(data, k, value)
                in_sheet = covers(index, k, value, False) if value else k in index["keys"]
                deprecated = bool(dep_index.get((k, value)) or dep_index.get((k, "")))
                count = c.get("all", 0)
                verdict = ("already in sheet" if in_sheet else "deprecated" if deprecated
                           else "rare (<1,000)" if count < 1000 else "candidate")
                rows.append({"enhancer_index": r.get("index"), "key": k, "value": value or "*", "count_all": count,
                             "in_base_sheet": in_sheet, "in_map_features": (k, value) in map_features,
                             "id_preset": ((k, value),) in id_tags, "deprecated": deprecated, "verdict": verdict,
                             "descriptors": str(r.get("descriptors", ""))[:200]})
        out["new"] = pd.DataFrame(rows)
    path = ENHANCER / "deprecated_fixes.csv"
    if path.exists():
        rows = []
        for r in pd.read_csv(path).to_dict(orient="records"):
            for tag in str(r.get("deprecated_tags", "")).split(","):
                if "=" not in tag:
                    continue
                k, v = (s.strip() for s in tag.split("=", 1))
                world = bool(dep_index.get((k, v)) or dep_index.get((k, "")))
                in_sheet = (k, v) in index["exact"]
                verdict = ("confirmed, still in sheet" if world and in_sheet else "confirmed, not in sheet"
                           if world else "not deprecated per wiki/iD (single-tag entries)")
                rows.append({"enhancer_index": r.get("index"), "tag": f"{k}={v}",
                             "replacement": r.get("replacement_tags", ""), "deprecated_world": world,
                             "in_base_sheet": in_sheet, "count_all": tag_counts(data, k, v).get("all", 0),
                             "verdict": verdict})
        out["deprecated"] = pd.DataFrame(rows)
    return out


# ----- retrieval source `wiki` ---------------------------------------------------- #

def wiki_phrases(sheet=BASE_SHEET, testset=TESTSET) -> dict:
    """English iD preset names and terms whose preset tags equal a bundle alternative, as retrieval rows.
    Phrases that are already descriptors of the sheet are left out (the `descriptors` source has them);
    a phrase several presets share expects all their bundles."""
    world = Fetcher(WORLD_CACHE, offline=True)
    translations = {"en": world.get(f"{ID_SCHEMA}/translations/en.json")}
    presets = id_presets(world.get(f"{ID_SCHEMA}/presets.json"), translations)
    sheet_bundles = bundles(read_sheet(sheet))
    imr = {b.id: canon_imr(tags_to_imr(b.tags)) for b in sheet_bundles}
    descriptors = {d for b in sheet_bundles for d in b.descriptors}
    expected: dict[str, list[str]] = defaultdict(list)
    for p in presets:
        ids = preset_bundles(p["tags"], sheet_bundles)
        if not ids:
            continue
        for phrase in [p["name_en"], *p["terms_en"]]:
            phrase = norm(phrase)
            if not phrase or phrase in descriptors or len(phrase) > 60:
                continue
            for i in ids:
                if i not in expected[phrase]:
                    expected[phrase].append(i)
    split = split_70_30(list(expected))
    rows = [{"phrase": p, "source": "wiki", "kind": "core", "split": split[p], "expected_ids": ids,
             "expected_imrs": sorted({imr[i] for i in ids})} for p, ids in sorted(expected.items())]
    others = [r for r in load_testset(testset) if r["source"] != "wiki"] if Path(testset).exists() else []
    write_testset(others + rows, testset)
    counts = Counter(r["split"] for r in rows)
    print(f"wiki phrases: {dict(counts)} from {len(presets)} searchable presets")
    return dict(counts)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["fetch", "report", "wiki-phrases"])
    parser.add_argument("--sheet", default=str(BASE_SHEET))
    args = parser.parse_args()
    if args.action == "fetch":
        print(json.dumps(fetch_all(args.sheet)))
    elif args.action == "report":
        print(json.dumps(report(args.sheet), indent=1, ensure_ascii=False))
    else:
        wiki_phrases(args.sheet)


if __name__ == "__main__":
    main()
