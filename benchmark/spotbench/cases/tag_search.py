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
