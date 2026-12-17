"""Layer 2, the tag list: the one bundle list (the tag search's `datasets/SPOT_OSM-tag-bundles.csv`),
the index file made from it, the Elasticsearch index the stack's tag search reads, and whether every
bundle can be found by its own words."""

from __future__ import annotations

import csv
import hashlib
import json
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from e2e import net, schema

from . import CaseSkipped, case, check

INDEX = "manual_mapping_v5"
COLOURS = "color_mappings"
TRIES = 3            # descriptors tried per bundle before it counts as not findable


# Where the list is: the one repository's folder, the old sibling checkout. (Not the folder the tag search was imported as,
# apis/osmtagsearch: the review steps between 17 and 79 change its list before the copies, so they differ there by design.)
TAG_SEARCH_FOLDERS = ("api/data/tagsearch", "kid2-spot-osm-tag-search-api")
# The copies of the list in the one repository (the umbrella's and the chat's).
LIST_COPIES = ("SPOT_OSM-tag-bundles.csv", "api/data/chat/data/SPOT_OSM-tag-bundles.csv")


def repo(ctx) -> Path:
    """The tag search checkout next to the others (the cases that run its code and its index need it)."""
    path = Path(ctx.e2e.root) / "kid2-spot-osm-tag-search-api"
    if not (path / "datasets" / "SPOT_OSM-tag-bundles.csv").exists():
        raise CaseSkipped(f"no tag search checkout with datasets/SPOT_OSM-tag-bundles.csv at {path}")
    return path


def list_folder(ctx) -> Path:
    """The folder that holds datasets/SPOT_OSM-tag-bundles.csv, in whichever layout the checkout has."""
    root = Path(ctx.e2e.root)
    for folder in TAG_SEARCH_FOLDERS:
        if (root / folder / "datasets" / "SPOT_OSM-tag-bundles.csv").exists():
            return root / folder
    raise CaseSkipped("no tag list (datasets/SPOT_OSM-tag-bundles.csv) in " + ", ".join(TAG_SEARCH_FOLDERS) + f" under {root}")


def sheet(ctx) -> dict[str, list[str]]:
    """The one list: bundle id -> its descriptors (lower case, each once, the sheet's order)."""
    if "sheet" not in ctx.cache:
        bundles = {}
        with open(repo(ctx) / "datasets" / "SPOT_OSM-tag-bundles.csv", encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                words = []
                for part in (row.get("descriptors") or "").split("|"):
                    part = part.strip().lower()
                    if part and part not in words:
                        words.append(part)
                if words:
                    bundles[(row.get("index") or "").strip()] = words
        ctx.cache["sheet"] = bundles
    return ctx.cache["sheet"]


def index_file(ctx) -> list[dict]:
    if "index_file" not in ctx.cache:
        path = repo(ctx) / "datasets" / "imr-tag-search-indices.jsonl"
        ctx.cache["index_file"] = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    return ctx.cache["index_file"]


@case("taglist-ids-equal-the-one-list", layer=2, target="tag list", bugs=("TS3", "INF15", "INF34", "TS7"))
def _(ctx):
    """The index file has every bundle of the one list under the list's own id, with its descriptors."""
    bundles, rows = sheet(ctx), index_file(ctx)
    by_id: dict[str, list[str]] = {}
    for row in rows:
        by_id.setdefault(row["cluster_id"], []).append(row["key"])
        check(row["descriptors"] == bundles.get(row["cluster_id"]),
              f"row {row['key']!r}: descriptors {row['descriptors'][:3]} differ from the list's")
    missing, invented = set(bundles) - set(by_id), set(by_id) - set(bundles)
    check(not missing and not invented, f"ids only in the list: {sorted(missing)[:3]}; only in the index file: "
                                        f"{sorted(invented)[:3]}")
    wrong = [i for i in bundles if sorted(by_id[i]) != sorted(bundles[i])]
    check(not wrong, f"{len(wrong)} bundles have other descriptors in the index file, e.g. {wrong[:2]}")
    return f"{len(bundles)} bundles, {len(rows)} rows, ids equal"


@case("taglist-index-file-not-stale", layer=2, target="tag list", bugs=("TS3",))
def _(ctx):
    """The committed index file is what the tag search's converter makes from the list today (bundle_sheet --check)."""
    done = subprocess.run(["python3", "-m", "app.search_engine.bundle_sheet", "--check"], cwd=repo(ctx),
                          capture_output=True, text=True, timeout=120)
    check(done.returncode == 0, "the index file drifts from the list: " + (done.stdout + done.stderr).strip()[-200:])
    return done.stdout.strip().rsplit(":", 1)[-1].strip()


@case("taglist-a-broken-row-fails-and-names-its-row", layer=2, target="tag list", bugs=("TagList-checks",))
def _(ctx):
    """The tag search's check of the list fails on an invented broken row and names that row."""
    good = (repo(ctx) / "datasets" / "SPOT_OSM-tag-bundles.csv").read_text(encoding="utf-8").splitlines(True)[:3]
    broken = good + ["not-a-uuid,an invented thing,point,core,amenity invented\n"]
    with tempfile.TemporaryDirectory(prefix="bench-taglist-") as folder:
        sheet = Path(folder) / "list.csv"
        sheet.write_text("".join(broken), encoding="utf-8")
        done = subprocess.run(["python3", "-m", "app.search_engine.bundle_sheet", "--sheet", str(sheet), "--strict",
                               "--check", "--out", str(Path(folder) / "index.jsonl")],
                              cwd=repo(ctx), capture_output=True, text=True, timeout=120)
    check(done.returncode == 1, f"the check passed a broken list (exit {done.returncode})")
    for problem in ("row 4: bundle id 'not-a-uuid' is not a UUID", "row 4: tag 'amenity invented' has no operator"):
        check(problem in done.stderr, f"the check does not say {problem!r}: {done.stderr.strip()[-160:]}")
    return "a broken row fails and its row is named (id, tag)"


@case("taglist-copies-are-the-list", layer=2, target="tag list",
      bugs=("TagList-umbrella-copy", "TagList-chat-copy", "TagList-retire-copy"))
def _(ctx):
    """The umbrella's and the chat's tag lists are copies of the one list, byte for byte; the
    datageneration copy is retired (a pointer in its place)."""
    source = list_folder(ctx)
    if source.name == "kid2-spot-osm-tag-search-api":      # separate checkouts: the copies are in their repositories
        rows = schema.check(ctx.e2e, "tag_list")
        bad = [f"{repository}: {state}" for repository, _, state in rows[1:] if state != "same"]
        check(rows[0][2] == "source", f"no tag list at {rows[0][1]}")
        copies = len(rows) - 1
    else:                                                  # the one repository: the copies that exist
        want = (source / "datasets" / "SPOT_OSM-tag-bundles.csv").read_bytes()
        root = Path(ctx.e2e.root)
        here = [name for name in LIST_COPIES if (root / name).exists()]
        bad = [f"{name}: differs" for name in here if (root / name).read_bytes() != want]
        copies = len(here)
    check(not bad, "copies not equal to the list: " + "; ".join(bad) + " (python3 scripts/tag_list.py there)")
    datagen = Path(ctx.e2e.root) / "kid2-spot-datageneration" / "datageneration" / "data"
    if datagen.exists():
        check(not (datagen / "SPOT_OSM-tag-bundles-UPDATED.csv").exists(), "the datageneration copy is back")
        check((datagen / "SPOT_OSM-tag-bundles-UPDATED.txt").exists(), "the datageneration pointer is gone")
    return f"{copies} copies equal the list" + ("; datageneration copy retired" if datagen.exists() else "")


@case("taglist-endpoint-serves-the-list", layer=2, target="tag list", bugs=("TagList-endpoint",), needs=("stack",))
def _(ctx):
    """The tag search's GET /bundles serves the one list: its version (the file's sha256), every bundle
    with the list's id and descriptors, the filters of the index file, a 304 for the same version,
    and nothing without the service token."""
    path = repo(ctx) / "datasets" / "SPOT_OSM-tag-bundles.csv"
    answer = ctx.tag("/bundles")
    check(answer.status == 200, f"GET /bundles: {answer.status} {str(answer.body)[:120]} (an image before 23a: "
                                "e2e/stack.sh build)")
    body = answer.body
    want = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    check(body["version"] == want, f"version {body['version']} is not the list's {want} (stale image: e2e/stack.sh build)")
    served = {b["id"]: b["descriptors"] for b in body["bundles"]}
    check(served == sheet(ctx), f"{len(served)} bundles served, the list has {len(sheet(ctx))}; "
                                f"{len(set(served) ^ set(sheet(ctx)))} ids differ")
    filters = {row["cluster_id"]: row["imr"] for row in index_file(ctx)}
    check(all(b["imr"] == filters[b["id"]] for b in body["bundles"]), "the served filters differ from the index file's")
    one = ctx.tag(f"/bundles/{body['bundles'][0]['id']}")
    check(one.status == 200 and one.body["id"] == body["bundles"][0]["id"], f"GET /bundles/<id>: {one.status}")
    same = net.call("GET", f"{ctx.e2e.tagsearch}/bundles", headers={"If-None-Match": f'"{want}"'}, timeout=30)
    check(same.status == 304, f"the same version gave {same.status}, not 304")
    unsigned = net.call("GET", f"{ctx.e2e.tagsearch}/bundles", timeout=30, auth=False)
    check(unsigned.status == 401, f"GET /bundles without the token: {unsigned.status}, not 401")
    return f"{body['count']} bundles, version {want}, 304 and 401 as expected"


def es_rows(ctx) -> list[dict]:
    if "es_rows" not in ctx.cache:
        rows, body = [], {"size": 2000, "_source": ["cluster_id", "name"], "sort": ["_doc"], "query": {"match_all": {}}}
        answer = ctx.es(f"/{INDEX}/_search?scroll=1m", body)
        check(answer.status == 200, f"Elasticsearch {INDEX}: {answer.status} {str(answer.body)[:120]}")
        while answer.body["hits"]["hits"]:
            rows += [hit["_source"] for hit in answer.body["hits"]["hits"]]
            answer = ctx.es("/_search/scroll", {"scroll": "1m", "scroll_id": answer.body["_scroll_id"]})
        ctx.es("/_search/scroll", {"scroll_id": answer.body.get("_scroll_id")}, method="DELETE")
        ctx.cache["es_rows"] = rows
    return ctx.cache["es_rows"]


@case("taglist-elasticsearch-not-stale", layer=2, target="tag list", bugs=("TS9",), needs=("es",))
def _(ctx):
    """The search's index is an alias on a versioned index (TS9) and holds exactly the index file's rows."""
    aliases = ctx.es(f"/_alias/{INDEX}")
    check(aliases.status == 200 and isinstance(aliases.body, dict),
          f"{INDEX} is no alias (a concrete index cannot be swapped without a gap: TS9)")
    target = next(iter(aliases.body))
    check(target != INDEX, f"{INDEX} is a concrete index")
    colours = ctx.es(f"/_alias/{COLOURS}")
    check(colours.status == 200, f"{COLOURS} is no alias")
    have = sorted((r["cluster_id"], r["name"]) for r in es_rows(ctx))
    want = sorted((r["cluster_id"], r["key"]) for r in index_file(ctx))
    check(have == want, f"Elasticsearch has {len(have)} rows, the file {len(want)}; "
                        f"{len(set(want) - set(have))} file rows missing, {len(set(have) - set(want))} not in the file "
                        "(stale: e2e/stack.sh index --force)")
    return f"{INDEX} -> {target}, {len(have)} rows equal to the file"


@case("taglist-every-bundle-findable", layer=2, target="tag list", needs=("stack",))
def _(ctx):
    """Every bundle is the first hit of one of its own descriptors (up to three tried)."""
    bundles = sheet(ctx)

    def findable(item):
        bundle_id, words = item
        answer = None
        for word in words[:TRIES]:
            answer = ctx.tag("/search_osm_tag_v2", word=word, limit=1)
            if answer.status != 200:
                return bundle_id, f"{word!r}: {answer.status}"
            if answer.body and answer.body[0]["cluster_id"] == bundle_id:
                return bundle_id, None
        return bundle_id, f"{words[0]!r} finds {(answer.body or [{}])[0].get('name')!r}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        lost = [(i, why) for i, why in pool.map(findable, bundles.items()) if why]
    ctx.cache["not_findable"] = lost
    check(not lost, f"{len(lost)} of {len(bundles)} bundles not found by their first {TRIES} descriptors: " +
          "; ".join(why for _, why in lost[:4]))
    return f"{len(bundles)} of {len(bundles)} bundles found by their own words"


def bundles_full(ctx) -> list[dict]:
    """The one list's rows as written (id, descriptors, tags), for checks on its tags."""
    if "rows_full" not in ctx.cache:
        with open(repo(ctx) / "datasets" / "SPOT_OSM-tag-bundles.csv", encoding="utf-8", newline="") as handle:
            ctx.cache["rows_full"] = [
                {"id": row["index"], "words": [w.strip().lower() for w in row["descriptors"].split("|") if w.strip()],
                 "tags": [t.strip() for t in row["tags"].split(",") if t.strip()]} for row in csv.DictReader(handle)]
    return ctx.cache["rows_full"]


def bundle_of(ctx, word: str) -> dict:
    hits = [b for b in bundles_full(ctx) if word in b["words"]]
    check(len(hits) == 1, f"the descriptor {word!r} is in {len(hits)} bundles")
    return hits[0]


@case("taglist-session24-tags", layer=2, target="tag list",
      bugs=("L135", "L136", "S24-04", "S24-05", "S24-10", "S24-20", "S24-40", "S24-42", "G008"))
def _(ctx):
    """The tags the bundle list got wrong stay fixed: nightclub, the cycle route, the bus stop's stop
    areas, 'concert hall', 'accessible by lift', tram lines without trains, subways and shops apart."""
    every = [t for b in bundles_full(ctx) for t in b["tags"]]
    for wrong in ("amenity=night_club", "route=bicyle", "building=public_toilet", "trees=olive"):
        check(wrong not in every, f"{wrong} (no OSM use) is in the list again")
    check("amenity=nightclub" in bundle_of(ctx, "nightclub")["tags"], "the nightclub bundle lacks amenity=nightclub")
    check("route=bicycle" in bundle_of(ctx, "bicycle route")["tags"], "the cycle route bundle lacks route=bicycle")
    check("public_transport=stop_area" not in bundle_of(ctx, "bus stop")["tags"],
          "the bus stop bundle matches every stop area (tram and train ones too)")
    bundle_of(ctx, "concert hall")
    check("accessible by lift" not in bundle_of(ctx, "elevator")["words"], "'accessible by lift' is an elevator again")
    tram_line = bundle_of(ctx, "tram line")["tags"]
    check(tram_line == ["route=tram"], f"'tram line' matches {tram_line} (trains and rail tracks with it before)")
    check("railway=subway" not in bundle_of(ctx, "tram")["tags"], "'tram' matches subways again")
    check("shop=***any***" not in bundle_of(ctx, "mall")["tags"] + bundle_of(ctx, "shopping district")["tags"],
          "'mall' or 'shopping district' matches every shop again")
    check(bundle_of(ctx, "mall")["tags"] == ["shop=mall"], "'mall' is not shop=mall alone")
    return f"{len(bundles_full(ctx))} bundles; the fixed tags hold"


@case("taglist-glued-descriptors", layer=2, target="tag list", bugs=("Bundles-fix",))
def _(ctx):
    """Two descriptors glued by a missing '|' (M8 review) stay split: the marketplace answers 'street
    market' and 'farmers market', the residential building 'flat' and 'residential house'."""
    words = {w for b in bundles_full(ctx) for w in b["words"]}
    for glued in ("street farmers market", "flatresidential house"):
        check(glued not in words, f"the glued descriptor {glued!r} is in the list again")
    check(bundle_of(ctx, "street market")["id"] == bundle_of(ctx, "marketplace")["id"] == bundle_of(ctx, "farmers market")["id"],
          "'street market' or 'farmers market' is not the marketplace")
    check(bundle_of(ctx, "flat")["id"] == bundle_of(ctx, "residential house")["id"] == bundle_of(ctx, "residential building")["id"],
          "'flat' or 'residential house' is not the residential building")
    return "split"


@case("taglist-route-bundles-match", layer=2, target="tag list", bugs=("L136", "S24-20"), needs=("db",))
def _(ctx):
    """The cycle route and tram route bundles find their route relations in osm_full (all tags)."""
    found = {}
    for word, tag in (("bicycle route", "route=bicycle"), ("tram route", "route=tram")):
        check(tag in bundle_of(ctx, word)["tags"], f"the {word!r} bundle lacks {tag}")
        key, value = tag.split("=")
        found[word] = ctx.sql(f"SELECT count(*) AS n FROM planet WHERE primitive_type = 'relation' "
                              f"AND tags->>'{key}' = '{value}'")[0]["n"]
        check(int(found[word]) > 0, f"no relation with {tag} in the database")
    return "; ".join(f"{w}: {n} relations" for w, n in found.items())
