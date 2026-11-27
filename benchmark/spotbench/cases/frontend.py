"""Layer 4, the frontend's own code alone: the chat path's conversion and merge, and the pure logic of
`src/lib/` (lengths, map boxes, the search area), run unchanged through the Node bridge
(e2e/node/bridge.mjs, op `call`) with invented input. The rest of the frontend's fixes (the editor,
the dialogs, the error records, the map layer) are its own unit tests, run by `spotbench.cases.unit`."""

from __future__ import annotations

from . import case, check

NEEDS = ("node",)


def call(ctx, module: str, fn: str, *args):
    ok, result = ctx.frontend("call", module=f"src/lib/{module}", fn=fn, args=list(args))
    check(ok, f"{module} {fn}: {result}")
    return result


@case("frontend-same-name-objects-numbered", layer=4, target="frontend", bugs=("INF19",), needs=("node", "stack"))
def _(ctx):
    """The chat conversion names two bakeries 'bakery' and 'bakery 2', so the query API takes the query."""
    query = {"area": {"type": "area", "value": "Bonn"},
             "entities": [{"id": 0, "type": "nwr", "name": "bakery"}, {"id": 1, "type": "nwr", "name": "bakery"}],
             "relations": [{"source": 0, "target": 1, "type": "distance", "value": "100 m"}]}
    ok, spot = ctx.frontend("convert", query=query)
    check(ok, f"convert failed: {spot}")
    names = [n["name"] for n in spot["nodes"]]
    check(names == ["bakery", "bakery 2"], f"names {names}")
    valid = ctx.query("/validate-spot-query", spot)
    check(valid.status == 200, f"the query API refuses it: {str(valid.body)[:120]}")


@case("frontend-grey-is-gray", layer=4, target="frontend", bugs=("TS13",), needs=NEEDS)
def _(ctx):
    """The chat conversion reads 'grey', 'Grey' and 'light grey' as the gray bundle, as the tag search does."""
    gray = call(ctx, "chatQuery.server.ts", "colourValues", "gray")
    check(len(gray) > 1, f"gray has the values {gray}")
    for word in ("grey", "Grey", "light grey", "Dark_Grey"):
        got = call(ctx, "chatQuery.server.ts", "colourValues", word)
        check(set(gray) <= set(got) or got == gray, f"{word!r} gives {got[:4]}")


@case("frontend-first-answer-without-search", layer=4, target="frontend", bugs=("Chat-first-answer",), needs=NEEDS)
def _(ctx):
    """A first chat answer without objects starts the chat and searches nothing; the next turn picks its area."""
    step = call(ctx, "chat.ts", "firstAnswerStep", {"imr": {"nodes": []}, "history": []})
    check(step == "chatOnly", f"first answer step {step!r}")
    empty = {"area": {"type": "area", "value": "Bonn"}, "nodes": [], "edges": []}
    sent = {"area": {"type": "area", "value": "Bonn"}, "entities": []}
    received = {"area": {"type": "area", "value": "Bonn"}, "entities": [{"id": 0, "type": "nwr", "name": "cafe"}]}
    imr = {"area": {"type": "area", "value": "Bonn"}, "nodes": [{"id": 0, "type": "nwr", "name": "cafe",
                                                                 "filters": [{"key": "amenity", "operator": "=",
                                                                              "value": "cafe"}]}], "edges": []}
    merged = call(ctx, "chat.ts", "mergeChatTurn", {"current": empty, "sent": sent, "received": received, "imr": imr})
    check(merged["areaChanged"] is True, "the next turn keeps an area that was never picked")


@case("frontend-map-view-box-wrapped", layer=4, target="frontend", bugs=("QA10",), needs=NEEDS)
def _(ctx):
    """A map view's bounds become a box with longitudes in ±180, a view across the date line west > east."""
    box = call(ctx, "mapBounds.ts", "searchBox", [[50.725, 367.09], [50.74, 367.11]])
    check(all(abs(a - b) < 1e-9 for a, b in zip(box, [7.09, 50.725, 7.11, 50.74])), f"a view 360° east: {box}")
    box = call(ctx, "mapBounds.ts", "searchBox", [[-17, 170], [-16, 190]])
    check(box == [170, -17, -170, -16], f"across the date line: {box}")


@case("frontend-lengths-like-the-query-api", layer=4, target="frontend", bugs=("FE8",), needs=NEEDS)
def _(ctx):
    """The editor reads lengths as the query API does ('1,5 km' 1500 m, '1,100 m' 1100 m, '2 kilometres', feet) and null for words."""
    for text, metres in (("1,5 km", 1500), ("1,100 m", 1100), ("2 kilometres", 2000), ("500 feet", 152.4), ("about 2 m", None)):
        got = call(ctx, "units.ts", "parseLength", text)
        check((got is None and metres is None) or (got is not None and metres is not None and abs(got - metres) < 1e-6),
              f"{text!r} is {got} (expected {metres})")


@case("frontend-search-area-from-its-own-outline", layer=4, target="frontend", bugs=("QA21",), needs=NEEDS)
def _(ctx):
    """The map draws the outline the search was sent with, also when the query API answered only a summary."""
    outline = {"type": "Polygon", "coordinates": [[[7.09, 50.725], [7.11, 50.725], [7.11, 50.74], [7.09, 50.725]]]}
    shape = call(ctx, "searchArea.ts", "searchAreaShape", {"type": "area", "value": "Bonn", "geometry": outline},
                 {"type": "area", "bbox": [7.09, 50.725, 7.11, 50.74]})
    check(shape == outline, f"drew {str(shape)[:80]} instead of the outline it was sent with")
