"""Layer 4, the tag search alone: its input checks, error answers, colours, placeholders and health,
against the stack's tag search (and its Elasticsearch)."""

from __future__ import annotations

import json
from pathlib import Path

from . import case, check

NEEDS = ("stack",)


def placeholders(imr) -> list[str]:
    text = json.dumps(imr)
    out, start = [], 0
    while (i := text.find("***", start)) != -1:
        j = text.find("***", i + 3)
        if j == -1:
            break
        out.append(text[i:j + 3])
        start = j + 3
    return out


@case("tag-search-checks-its-input", layer=4, target="tag search", bugs=("TS12",), needs=NEEDS)
def _(ctx):
    """limit outside 1-50 and a word over 200 characters are 422 invalidInput; a blank word is no match; 20 results come back when asked."""
    for params in ({"word": "cafe", "limit": 0}, {"word": "cafe", "limit": 51}, {"word": "x" * 201}):
        answer = ctx.tag("/search_osm_tag_v2", **params)
        shown = {k: (v if len(str(v)) < 20 else "...") for k, v in params.items()}
        check(answer.status == 422 and isinstance(answer.body, dict) and answer.body.get("errorType") == "invalidInput",
              f"{shown}: {answer.status} {str(answer.body)[:100]}")
    blank = ctx.tag("/search_osm_tag_v2", word="   ")
    check(blank.status == 200 and blank.body == [], f"a blank word: {blank.status} {str(blank.body)[:80]}")
    many = ctx.tag("/search_osm_tag_v2", word="shop", limit=20)
    check(many.status == 200 and len(many.body) == 20, f"limit 20 gave {len(many.body or [])} results (Elasticsearch's 10?)")


@case("tag-search-colours-in-any-spelling", layer=4, target="tag search", bugs=("TS13", "NLP3", "TagList-colours"),
      needs=NEEDS)
def _(ctx):
    """Colours are found in any case and spelling ('Grey' and 'grey' are gray, 'dark blue' is blue); an unknown colour is null."""
    # 'turquoise' had no row until session 24 (TagList-colours); an invented colour stays unknown
    for word, name in (("Red", "red"), ("Grey", "gray"), ("grey", "gray"), ("light grey", "light gray"),
                       ("dark blue", "blue"), ("Turquoise", "turquoise"), ("glimmerwick", None)):
        answer = ctx.tag("/color_mapping", color=word)
        check(answer.status == 200, f"{word!r}: {answer.status} {str(answer.body)[:80]}")
        got = answer.body.get("name") if isinstance(answer.body, dict) else None
        check(got == name, f"{word!r} is {got!r} (expected {name!r})")


@case("tag-search-placeholders-in-lower-case", layer=4, target="tag search", bugs=("NLP30",), needs=NEEDS)
def _(ctx):
    """A bundle whose list writes ***ANY*** is answered with ***any*** (the query API compared it case by case)."""
    path = Path(ctx.e2e.root) / "kid2-spot-osm-tag-search-api" / "datasets" / "imr-tag-search-indices.jsonl"
    rows = [json.loads(line) for line in path.open(encoding="utf-8")] if path.exists() else []
    upper = next((r for r in rows if any(p != p.lower() for p in placeholders(r["imr"]))), None)
    word = upper["key"] if upper else "road"
    answer = ctx.tag("/search_osm_tag_v2", word=word, limit=1)
    check(answer.status == 200 and answer.body, f"{word!r}: {answer.status}")
    found = placeholders(answer.body[0]["imr"])
    check(found, f"{word!r} answers no placeholder, so nothing was checked")
    check(all(p == p.lower() for p in found), f"{word!r} answers {sorted(set(found))}")
    return f"{word!r}: {sorted(set(found)) or 'no placeholder'}"


@case("tag-search-health-names-its-parts", layer=4, target="tag search", bugs=("TS11",), needs=NEEDS)
def _(ctx):
    """/health is 200 and names Elasticsearch and the model, each ok."""
    answer = ctx.tag("/health")
    checks = answer.body.get("checks", {}) if isinstance(answer.body, dict) else {}
    check(answer.status == 200 and {"elasticsearch", "model"} <= set(checks) and all(c.get("ok") for c in checks.values()),
          f"/health {answer.status}: {str(answer.body)[:120]}")


@case("tag-search-elasticsearch-heap", layer=4, target="tag search", bugs=("TS18",), needs=("es",))
def _(ctx):
    """Elasticsearch runs with at most 1 GB of heap (it was 8 GB in the umbrella, 2 GB in the stack)."""
    answer = ctx.es("/_nodes/stats/jvm")
    heaps = [n["jvm"]["mem"]["heap_max_in_bytes"] for n in answer.body["nodes"].values()]
    check(heaps and max(heaps) <= 1024 ** 3, f"heap {max(heaps) / 1024 ** 3:.1f} GB")
    return f"heap {max(heaps) / 1024 ** 3:.1f} GB"


@case("tag-search-answers-in-time", layer=4, target="tag search", needs=NEEDS)
def _(ctx):
    """A word is answered within 2 s (the NLP asks several at once for one sentence)."""
    answer = ctx.tag("/search_osm_tag_v2", word="pharmacy")
    check(answer.status == 200 and answer.seconds < 2, f"{answer.status} in {answer.seconds:.1f} s")
    return f"{answer.seconds:.2f} s"


def _tags(hit) -> str:
    return json.dumps(hit.get("imr", []))


@case("tag-search-meaning-beats-a-shared-word", layer=4, target="tag search", bugs=("TS1",), needs=NEEDS)
def _(ctx):
    """'street light' finds the street lamps first, not the roads (one shared word, 'street', outscored the meaning)."""
    answer = ctx.tag("/search_osm_tag_v2", word="street light", limit=3)
    check(answer.status == 200 and answer.body, f"{answer.status} {str(answer.body)[:80]}")
    first = answer.body[0]
    check("street_lamp" in _tags(first), f"first answer {first.get('name')!r} ({_tags(first)[:60]})")
    check(0 <= first["score"] <= 1, f"score {first['score']} is not on the 0-1 scale")
    return f"{first['name']!r} {first['score']:.3f}"


@case("tag-search-keyword-ties-go-to-the-meaning", layer=4, target="tag search", bugs=("TS15",), needs=NEEDS)
def _(ctx):
    """'power grid' finds a power bundle before the cattle grid (a keyword tie went to the file's order); each bundle answers once."""
    answer = ctx.tag("/search_osm_tag_v2", word="power grid", limit=10)
    check(answer.status == 200 and answer.body, f"{answer.status} {str(answer.body)[:80]}")
    first = answer.body[0]
    check('"power"' in _tags(first) and "cattle_grid" not in _tags(first), f"first answer {first.get('name')!r}")
    bundles = [hit["cluster_id"] for hit in answer.body]
    check(len(bundles) == len(set(bundles)), f"{len(bundles) - len(set(bundles))} bundles answered twice")
    return f"{first['name']!r}"


@case("tag-search-says-no-match", layer=4, target="tag search", bugs=("TS4",), needs=NEEDS)
def _(ctx):
    """Invented words are no match ([]); real words still answer (the 0.5 cut kept every word, the kNN part never fell below it).

    About a quarter of invented words still reach the threshold (0.425, chosen to keep 99% of the right
    answers), mostly on the descriptor 'klockstapel'; these four are below it."""
    for word in ("blorvantisk", "quimblesnatch", "glimmerwick", "vexulantrop"):
        answer = ctx.tag("/search_osm_tag_v2", word=word, limit=5)
        hits = answer.body if isinstance(answer.body, list) else []
        check(answer.status == 200 and answer.body == [],
              f"{word!r}: {answer.status} {[(h.get('name'), round(h.get('score', 0), 2)) for h in hits][:3] or str(answer.body)[:80]}")
    for word in ("pharmacy", "bus stop", "playground"):
        answer = ctx.tag("/search_osm_tag_v2", word=word, limit=1)
        check(answer.status == 200 and answer.body, f"{word!r} found nothing")
    return "4 invented words: no match; 3 real ones answered"
