"""Layer 2, the tag list: the one bundle list (the tag search's `datasets/SPOT_OSM-tag-bundles.csv`),
the index file made from it, the Elasticsearch index the stack's tag search reads, and whether every
bundle can be found by its own words."""

from __future__ import annotations

import csv
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import CaseSkipped, case, check

INDEX = "manual_mapping_v5"
COLOURS = "color_mappings"
TRIES = 3            # descriptors tried per bundle before it counts as not findable


def repo(ctx) -> Path:
    path = Path(ctx.e2e.root) / "kid2-spot-osm-tag-search-api"
    if not (path / "datasets" / "SPOT_OSM-tag-bundles.csv").exists():
        raise CaseSkipped(f"no tag search checkout with datasets/SPOT_OSM-tag-bundles.csv at {path}")
    return path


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
