"""Scoring a run against the gold set, and the report.

    python -m e2e report <run> [--vs <run>] [--categories] [--json]

Every row of a run (rows.jsonl) is scored against its case's gold (`gold` in e2e/cases/*.jsonl)
and the gold ids of the run's database (e2e/gold/ids.<db>.jsonl). The rules, in short:

Pipeline success. A query case (`gold.expect = "query"`) succeeds when its last search ran and
had something to look for: a search with an area but no objects ("area but no objects": no nodes,
or a chat answer of that turn without entities) is no success, even if the query API runs it.
A limit case (`gold.expect = "limit"`) succeeds when the model gave no search: the chat answered
with an empty query (a refusal or a question back), or the NLP returned no nodes. A limit case
answered with a search is a miss ("limit answered with a query", "(noted)" when the chat also
listed a limitation or a refusal), whatever the later hops did. The harness stops a chat case
whose first answer is empty at geocode (no map view); the scorer reads the chat's answer instead,
so a query case answered with an empty query fails at "chat: no query". Harness errors (an area
missing from the geocode cache, the Node process) are not pipeline results: they are counted and
left out of every share. The frontend's code not answering within the hop timeout is not a
harness error but a timeout at that hop (convert, sync or merge): scored as a failure.

IMR match. The search in effect at the end (the NLP's IMR, the first chat turn's converted
query, or the last merged search) against `gold.imr`, field by field. Nodes are paired by their
filters, never by name (the pipeline names nodes as it likes): the pairing with the most equal
tag filters wins, then the most shared filter leaves, then equal node ids. Fields:
  area        same type, and the same OSM area (the last geocode hop's; when it failed, none: an
              earlier turn's area is not used), else the same name, any case
  nodes       as many nodes as the gold
  names       each gold node's partner has a name of the same bundle (as the official benchmark
              scores names: equal names, or names whose bundles in the tag index are equal)
  types       nwr / cluster as the gold
  tags        each gold node's partner has the gold bundle's filters ("found the right bundle")
  properties  the filters besides the bundle (height, colour, cuisine, name, ...) are the gold's
  cluster     minPoints and maxDistance (in metres) of every cluster node (only where a cluster is)
  edges       the same relations between the paired nodes: type, distance in metres (1 % slack),
              and the direction for "contains"
Conditions kept (CAP-c2): every condition the user gave is a part of the gold IMR, and each is
counted as kept or lost on its own: the area, each object (its partner has the gold bundle, one of its
filters, or a name with the gold name's words), each property filter of an object (or one of its
filters among the partner's), each cluster's minPoints and maxDistance, each relation (type, ends,
distance), and each part SPOT cannot express (`gold.limits`), which is kept when the answer states a
limit. `all conditions kept` is the share of query cases that lose none; `conditions kept` the share
of all conditions. A case with no IMR loses every condition but its limits.
`perfect` = every field. Filter values are compared in any case and distances in metres. names,
types, tags, properties and cluster are checked on the paired nodes, also when the node counts
differ (a missing or extra node fails `nodes` and, through its relations, `edges`). A case with
no IMR (or no node to pair) fails every field.

Result. The OSM ids of every feature of the last run (a cluster lists its members) against the
union of the gold ids of all nodes: precision, recall, F1. An empty answer to a non-empty gold
scores 0; an empty answer to an empty gold scores 1; a failed case scores 0. Nodes over the
query API's 500-row cut (`gold.over_cut_on` names the database: g013, and g032 on osm_full): the
API keeps 500 rows of such a set in no order, so recall counts at most 500 of that node's ids
against at most 500 expected, while precision still counts every returned id. A cut that the
gold does not expect is reported as "unexpected cut".

Report levels per path, for dev and held-out apart and together: pipeline success, IMR match
(perfect and per field), tag match (cases and nodes), result P/R/F1 and exact ids, empty
results, unexpected cuts, timeouts, latency (median, p95, share over 60 s, the frontend's
budget; per case and per call of the frontend's API routes, which is what the 60 s apply to:
the chat and convert hops of one turn are one call of /api/transformSentence), the LLM time per
case and per call, and the first failing hop per failure. A run with --runs N gives each figure as the
mean of the N runs with their min-max; `--vs` puts two runs side by side, and a change larger
than the wider min-max of the two is marked as beyond the noise band.
"""

from __future__ import annotations

import itertools
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median
from typing import Any

from . import cases as case_sets
from . import gold as gold_mod
from . import lengths
from .compare import read_rows, truncated_sets
from .geocode import GeocodeCache, GeocodeCacheMiss

REPORT_SCHEMA = "e2e.report.v1"
CUT = gold_mod.CUT
BUDGET = 60.0          # the frontend's routes stop at 60 s (maxDuration)
FIELDS = ("area", "nodes", "names", "types", "tags", "properties", "cluster", "edges")
SPLITS = ("dev", "heldout")
LLM_HOPS = ("nlp", "chat")

# ---------------------------------------------------------------------------------------------
# Small readers


def metres(text) -> float | None:
    """A length in metres from "100 m", "1.5 km", "1,5 km", "1,100 m", "250 yards", 30, by the
    query API's rules (e2e/lengths.py: "1,100 m" is 1100 m); None if unreadable. Negative values
    read (an elevation): the scorer compares, it does not refuse."""
    return lengths.parse_length(text, allow_negative=True)


def norm_value(value, key: str | None = None) -> str:
    """A filter value in a comparable form: casefolded, and a number with a length unit in
    metres ("1,5 km" and "1500 m" are "1500 m"). The value of a length key (height, width, ...)
    is a length even without a unit: "10" and "10 m" are both "10 m", as the query API reads them."""
    text = re.sub(r"\s+", " ", str(value).strip()).casefold()
    if key in gold_mod.LENGTH_KEYS or lengths.parse_number(text) is None:
        found = metres(text)
        if found is not None:
            return metre_text(found)
    return text


def metre_text(found: float) -> str:
    """1500.0 -> "1500 m", 0.3048 -> "0.3048 m" (to the micrometre, no exponent)."""
    return f"{found:.6f}".rstrip("0").rstrip(".") + " m"


def canon(block) -> Any:
    """A filter tree in a comparable form: leaves as (key, operator, value), children sorted,
    a group of one child replaced by the child, nested groups of the same kind merged."""
    if isinstance(block, list):
        block = {"and": block}
    if not isinstance(block, dict):
        return ("?", json.dumps(block, sort_keys=True))
    if "key" in block:
        key = str(block.get("key", "")).strip().casefold()
        return ("leaf", key, str(block.get("operator", "")).strip(), norm_value(block.get("value", ""), key))
    kind = "or" if "or" in block else "and"
    children = []
    for child in block.get(kind) or []:
        item = canon(child)
        children.extend(item[1] if item[0] == kind else [item])
    if len(children) == 1:
        return children[0]
    return (kind, tuple(sorted(set(children), key=repr)))


def leaves(item) -> set:
    if item[0] == "leaf":
        return {item}
    if item[0] in ("and", "or"):
        return set().union(*(leaves(c) for c in item[1])) if item[1] else set()
    return {item}


def split_filters(filters) -> tuple[Any, tuple]:
    """(the bundle's filters, the other filters). Both builders (the NLP, the frontend's
    conversion) and the gold write a node as [{"or": bundle}] or [{"and": [{"or": bundle},
    property, ...]}]; the first "or" group of the top "and" is the bundle. A node without such a
    group (an "and" of plain leaves, e.g. building=* and building:levels>10) is all bundle."""
    filters = filters or []
    if len(filters) == 1 and isinstance(filters[0], dict) and "and" in filters[0]:
        children = filters[0]["and"] or []
    elif len(filters) == 1:
        return canon(filters[0]), ()
    else:
        children = filters
    bundle = next((c for c in children if isinstance(c, dict) and "or" in c), None)
    if bundle is None:
        return canon(children), ()
    rest = [c for c in children if c is not bundle]
    return canon(bundle), tuple(sorted((canon(c) for c in rest), key=repr))


def edge_type(edge: dict) -> str:
    kind = str(edge.get("type", "")).strip().casefold()
    return "distance" if kind in ("dist", "distance") else kind


# ---------------------------------------------------------------------------------------------
# What the pipeline answered


def llm_hops(row: dict) -> list[dict]:
    return [h for h in row["hops"] if h["hop"] in LLM_HOPS]


# The frontend's API routes a hop belongs to; each route call has the 60 s budget (maxDuration).
# The chat path's chat and convert hops of one turn are one call of /api/transformSentence (the
# route asks the chat API, then converts); sync and merge run in the browser; geocoding is read
# from the recorded cache here, so it has no realistic time and is left out.
ROUTE_OF_HOP = {"nlp": "transformSentence", "chat": "transformSentence", "convert": "transformSentence",
                "validate": "validateQuery", "run": "queryOSM"}


def route_calls(row: dict) -> list[float]:
    """Seconds of every call the frontend makes to its own API routes in this row."""
    calls: dict[tuple, float] = {}
    for number, hop in enumerate(row["hops"]):
        route = ROUTE_OF_HOP.get(hop["hop"])
        if route is None or hop.get("seconds") is None:
            continue
        key = (hop.get("turn"), route) if route == "transformSentence" else (number, route)
        calls[key] = calls.get(key, 0.0) + hop["seconds"]
    return [round(v, 3) for v in calls.values()]


def llm_answer(hop: dict | None) -> str:
    """"query", "no_query" (an empty answer: refusal or question back), or "error"."""
    if hop is None or not hop.get("ok"):
        return "error"
    output = hop.get("output") or {}
    if hop["hop"] == "nlp":
        return "query" if (output.get("imr") or {}).get("nodes") else "no_query"
    return "query" if (output.get("query") or {}).get("entities") else "no_query"


def searched_nothing(row: dict) -> bool:
    """True when the last search ran without any object to look for: its query has no nodes, or
    the chat's answer of that turn had an area but no entities (the query API might accept it)."""
    final = row.get("final") or {}
    query = final.get("query")
    if isinstance(query, dict) and isinstance(query.get("nodes"), list) and not query["nodes"]:
        return True
    chats = [h for h in row["hops"] if h["hop"] == "chat" and h.get("turn") == final.get("turn")]
    return bool(chats) and llm_answer(chats[-1]) == "no_query"


def noted(hop: dict | None) -> bool:
    output = (hop or {}).get("output") or {}
    return bool(output.get("limitations") or output.get("refusal"))


def final_imr(row: dict) -> dict | None:
    """The search in effect at the end of the row (see the module docstring)."""
    imr = None
    for hop in row["hops"]:
        if not hop.get("ok"):
            continue
        if hop["hop"] == "nlp":
            imr = (hop.get("output") or {}).get("imr")
        elif hop["hop"] == "convert" and hop["turn"] == 0:
            imr = hop.get("output")
        elif hop["hop"] == "merge":
            imr = (hop.get("output") or {}).get("spotQuery")
    return imr if isinstance(imr, dict) else None


def same_flexible_area(pred: dict, gold: dict, ctx) -> bool:
    """A circle or a band (CAP-c3): the same place or line by name and the same radius in metres;
    several areas: the same places (by their OSM area when both were found, else by name), in any
    order."""
    def place(value) -> str:
        return ctx.osm(value) or norm_value(value or "")
    if gold.get("type") == "areas":
        names = lambda area: sorted(place(p.get("value")) for p in area.get("areas") or [])
        return names(pred) == names(gold)
    radius = lambda area: lengths.parse_length(area.get("radius") or "")
    return norm_value(pred.get("value") or "") == norm_value(gold.get("value") or "") and \
        radius(pred) is not None and radius(pred) == radius(gold)


def final_osm_area(row: dict) -> str | None:
    """The OSM area of the last geocode hop; None when that lookup failed (an earlier turn's
    area is not the search's area)."""
    found = None
    for hop in row["hops"]:
        if hop["hop"] == "geocode":
            found = (hop.get("output") or {}).get("osm") if hop.get("ok") else None
    return found


def result_ids(row: dict) -> set[str] | None:
    final = row.get("final")
    if not final or not isinstance(final.get("result"), dict):
        return None
    return {osm_id for f in final["result"].get("features") or [] for osm_id in f.get("osm_ids") or []}


TIMEOUT_PATTERN = re.compile(r"timed? ?out|timeout|queryTimeout|no answer from the frontend code within", re.I)
# The harness gives up on the frontend's own code (convert, sync, merge) after the hop timeout
# (e2e/frontend.py): the frontend was too slow, so it is a timeout of the pipeline, not a harness error.
FRONTEND_TIMEOUT = re.compile(r"no answer from the frontend code within")


def frontend_timeout(row: dict) -> dict | None:
    """The hop at which the frontend's code timed out in a row the harness ended, else None."""
    if row.get("status") != "harness_error":
        return None
    for hop in row["hops"]:
        if hop.get("harness_error") and FRONTEND_TIMEOUT.search(hop.get("error") or ""):
            return hop
    return None


def is_timeout(hop: dict) -> bool:
    return hop.get("status") in (408, 504) or bool(TIMEOUT_PATTERN.search(hop.get("error") or ""))


def reason(error: str | None) -> str:
    """A short class for an error text, without anything from the input."""
    text = error or ""
    if TIMEOUT_PATTERN.search(text):
        return "timeout"
    for pattern in (r"^\d{3}: ([A-Za-z_][\w]*)", r"^([A-Za-z_]\w*):", r"^(HTTP \d{3})"):
        match = re.match(pattern, text)
        if match:
            return match.group(1)
    if "map view" in text:
        return "bbox without a map view"
    if text.startswith("no "):
        return text[:40]
    return "error"


# ---------------------------------------------------------------------------------------------
# IMR match


class Context:
    """What scoring needs besides the rows: gold cases, gold ids, tag index, geocode cache."""

    def __init__(self, cases: dict[str, dict], ids: dict[str, dict[str, dict]] | None = None,
                 index: dict[str, list] | None = None, geocoder: GeocodeCache | None = None):
        self.cases = cases
        self.ids = ids or {}
        # casefolded like the names compared with it ("Straße" is "strasse" on both sides)
        self.index = {k.strip().casefold(): canon(v) for k, v in (index or {}).items()}
        self.geocoder = geocoder
        self._osm: dict[str, str | None] = {}

    def gold_ids(self, db: str, case_id: str) -> dict | None:
        if db not in self.ids:
            self.ids[db] = {r["id"]: r for r in gold_mod.read_ids(db)}
        return self.ids[db].get(case_id)

    def osm(self, name: str | None) -> str | None:
        if not name or self.geocoder is None:
            return None
        if name not in self._osm:
            try:
                found = self.geocoder.lookup(name)
            except GeocodeCacheMiss:
                found = None
            self._osm[name] = found.osm if found else None
        return self._osm[name]

    def same_bundle(self, name_a: str | None, name_b: str | None) -> bool:
        """Names as the official benchmark pairs them: equal, of the same bundle in the tag index,
        or (its fuzzy token-set match) the words of one, singular, are all words of the other."""
        a, b = (name_a or "").strip().casefold(), (name_b or "").strip().casefold()
        if not a or not b:
            return False
        if a == b or (a in self.index and b in self.index and self.index[a] == self.index[b]):
            return True
        words_a, words_b = name_words(a), name_words(b)
        return bool(words_a and words_b) and (words_a <= words_b or words_b <= words_a)


def name_words(name: str) -> set[str]:
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"\w+", name.casefold())}


def pair_nodes(pred: list[dict], gold: list[dict]) -> dict[int, int]:
    """gold node id -> pipeline node id, by filters (see the module docstring)."""
    pred_parts = [(n, split_filters(n.get("filters"))) for n in pred]
    gold_parts = [(n, split_filters(n.get("filters"))) for n in gold]

    def score(p, g) -> tuple:
        (pn, (ptag, pprops)), (gn, (gtag, gprops)) = p, g
        union = leaves(ptag) | leaves(gtag)
        overlap = len(leaves(ptag) & leaves(gtag)) / len(union) if union else 0.0
        return (ptag == gtag, overlap, pprops == gprops, pn.get("id") == gn.get("id"))

    best, best_key = {}, None
    if len(pred_parts) <= 7 and len(gold_parts) <= 7:
        small, large = (gold_parts, pred_parts) if len(gold_parts) <= len(pred_parts) else (pred_parts, gold_parts)
        for chosen in itertools.permutations(range(len(large)), len(small)):
            pairs = [(i, j) for i, j in enumerate(chosen)]
            if small is gold_parts:
                scored = [score(large[j], small[i]) for i, j in pairs]
                mapping = {small[i][0].get("id"): large[j][0].get("id") for i, j in pairs}
            else:
                scored = [score(small[i], large[j]) for i, j in pairs]
                mapping = {large[j][0].get("id"): small[i][0].get("id") for i, j in pairs}
            key = tuple(sum(s[k] for s in scored) for k in range(4))
            if best_key is None or key > best_key:
                best, best_key = mapping, key
        return best
    used = set()
    for g in gold_parts:   # greedy for unusually large queries
        options = [(score(p, g), k) for k, p in enumerate(pred_parts) if k not in used]
        if options:
            _, k = max(options)
            used.add(k)
            best[g[0].get("id")] = pred_parts[k][0].get("id")
    return best


def same_size_and_top(p: dict, g: dict, back: dict) -> bool:
    """CAP-c10, CAP-c13: the paired nodes have the same size limits and the same top n (areas in m2, lengths in
    metres, the entity a 'nearest' is measured to through the pairing)."""
    def size(node):
        return {key: (metres(value) if "length" in key else _area_m2(value))
                for key, value in (node.get("size") or {}).items() if value not in (None, "")}

    def top(node, mapping):
        t = node.get("top")
        if not t:
            return None
        by = t.get("by")
        order = t.get("order") or ("asc" if by == "distance" else "desc")
        return t.get("n"), by, order, mapping(t.get("to")) if by == "distance" else None

    same = size(p).keys() == size(g).keys() and all(
        math.isclose(size(p)[k], size(g)[k], rel_tol=0.01) for k in size(g))
    return same and top(p, lambda x: back.get(x)) == top(g, lambda x: x)


def _area_m2(value) -> float:
    number, _, unit = str(value).strip().partition(" ")
    return float(number) * {"": 1.0, "m2": 1.0, "ha": 10_000.0, "km2": 1_000_000.0, "acre": 4046.8564}[unit.strip().lower()]


def match_imr(pred: dict | None, gold: dict, gold_query: dict, ctx: Context, pred_osm: str | None) -> dict:
    """Field -> True / False / None (None: the field does not apply to this case)."""
    fields: dict[str, bool | None] = dict.fromkeys(FIELDS, False)
    gold_nodes = gold.get("nodes") or []
    has_cluster = any(n.get("type") == "cluster" for n in gold_nodes)
    if not isinstance(pred, dict):
        if not has_cluster:
            fields["cluster"] = None
        fields["perfect"] = False
        fields["node_tags"] = [False] * len(gold_nodes)
        fields["conditions"] = _no_conditions(gold)
        return fields
    pred_nodes = pred.get("nodes") or []
    has_cluster = has_cluster or any(n.get("type") == "cluster" for n in pred_nodes)

    # area
    p_area, g_area = pred.get("area") or {}, gold.get("area") or {}
    if p_area.get("type") != g_area.get("type"):
        fields["area"] = False
    elif g_area.get("type") in ("circle", "along", "areas"):
        fields["area"] = same_flexible_area(p_area, g_area, ctx)
    elif g_area.get("type") != "area":
        fields["area"] = True
    elif (p_area.get("part") or None) != (g_area.get("part") or None):
        fields["area"] = False             # CAP-c8: the north of a place is not the place
    else:
        g_osm = ctx.osm(g_area.get("value"))
        p_osm = pred_osm or ctx.osm(p_area.get("value"))
        if g_osm and p_osm:
            fields["area"] = g_osm == p_osm
        else:
            fields["area"] = norm_value(p_area.get("value", "")) == norm_value(g_area.get("value", ""))

    pairs = pair_nodes(pred_nodes, gold_nodes)
    by_id = {n.get("id"): n for n in pred_nodes}
    back = {p: g for g, p in pairs.items()}
    names = {e.get("id"): e.get("name") for e in gold_query.get("entities") or []}
    fields["nodes"] = len(pred_nodes) == len(gold_nodes)
    # the per-node fields are checked on the paired nodes, also when the counts differ (a node
    # too many or too few is the "nodes" field's miss, not every field's)
    names_ok = types_ok = tags_ok = props_ok = cluster_ok = bool(pairs)
    node_tags = []
    for g in gold_nodes:
        p = by_id.get(pairs.get(g.get("id")))
        if p is None:
            node_tags.append(False)
            continue
        gtag, gprops = split_filters(g.get("filters"))
        ptag, pprops = split_filters(p.get("filters"))
        node_tags.append(ptag == gtag)
        tags_ok = tags_ok and ptag == gtag
        props_ok = props_ok and pprops == gprops and same_size_and_top(p, g, back)
        names_ok = names_ok and ctx.same_bundle(p.get("name"), names.get(g.get("id"), g.get("name")))
        types_ok = types_ok and p.get("type", "nwr") == g.get("type", "nwr")
        if g.get("type") == "cluster" or p.get("type") == "cluster":
            cluster_ok = cluster_ok and p.get("type") == g.get("type") and \
                str(p.get("minPoints")) == str(g.get("minPoints")) and \
                _same_distance(p.get("maxDistance"), g.get("maxDistance"))
    fields.update(names=names_ok, types=types_ok, tags=tags_ok, properties=props_ok,
                  cluster=cluster_ok if has_cluster else None)
    fields["node_tags"] = node_tags

    # edges, through the pairing
    back = {p: g for g, p in pairs.items()}

    def edge_key(edge, mapping):
        kind = edge_type(edge)
        a, b = mapping(edge.get("source")), mapping(edge.get("target"))
        # the finer terms (CAP-c9, CAP-c11, CAP-c14) make a relation point from the source to the target
        options = "".join(f"|{key}={metres(edge[key]) if key == 'min_value' else edge[key]}"
                          for key in ("direction", "min_value", "negate", "min_count", "max_count")
                          if edge.get(key) not in (None, False))
        ends = (a, b) if kind == "contains" or options else tuple(sorted((a, b), key=repr))
        value = metres(edge.get("value")) if kind == "distance" else None
        return kind + options, ends, value

    gold_edges = [edge_key(e, lambda x: x) for e in gold.get("edges") or []]
    pred_edges = [edge_key(e, lambda x: back.get(x, ("extra", x))) for e in pred.get("edges") or []]
    fields["edges"] = len(gold_edges) == len(pred_edges) and _edges_equal(gold_edges, pred_edges)
    fields["perfect"] = all(v for k, v in fields.items() if k in FIELDS and v is not None)
    fields["conditions"] = kept_conditions(gold_nodes, gold_edges, pred_edges, by_id, pairs, fields["area"])
    return fields


def kept_conditions(gold_nodes: list, gold_edges: list, pred_edges: list, by_id: dict, pairs: dict,
                    area_ok: bool) -> dict:
    """CAP-c2: each condition of the gold IMR, kept or lost (see the module docstring)."""
    lost, total = [], 1
    if not area_ok:
        lost.append("area")
    for g in gold_nodes:
        p = by_id.get(pairs.get(g.get("id")))
        gtag, gprops = split_filters(g.get("filters"))
        ptag, pprops = split_filters(p.get("filters")) if p is not None else (None, ())
        label = g.get("name") or f"node {g.get('id')}"
        total += 1 + len(gprops)
        # kept, not necessarily in the gold's form: the gold bundle, a filter of it, or a name that holds
        # the gold name's words ("italian restaurant" for restaurant + cuisine); a wrong tag is the tag
        # match's miss, a lost condition is one the search does not hold at all
        found = set().union(*(leaves(canon(f)) for f in p.get("filters") or [])) if p is not None else set()
        if p is None or not (ptag == gtag or leaves(gtag) & found
                             or name_words(label) <= name_words(p.get("name") or "")):
            lost.append(f"object {label}")
        lost += [f"property of {label}" for prop in gprops if prop not in pprops and not leaves(prop) & found]
        if g.get("type") == "cluster":
            total += 1
            if p is None or p.get("type") != "cluster" or str(p.get("minPoints")) != str(g.get("minPoints")) \
                    or not _same_distance(p.get("maxDistance"), g.get("maxDistance")):
                lost.append(f"cluster of {label}")
    left = list(pred_edges)
    for edge in gold_edges:
        total += 1
        match = next((e for e in left if _edges_equal([edge], [e])), None)
        if match is None:
            lost.append(f"relation {edge[0]}")
        else:
            left.remove(match)
    return {"total": total, "kept": total - len(lost), "lost": lost}


def _no_conditions(gold: dict) -> dict:
    """A case without an IMR loses every condition of the gold."""
    nodes = gold.get("nodes") or []
    total = 1 + sum(1 + len(split_filters(n.get("filters"))[1]) + (n.get("type") == "cluster") for n in nodes) \
        + len(gold.get("edges") or [])
    return {"total": total, "kept": 0, "lost": ["everything"]}


def _same_distance(a, b) -> bool:
    x, y = metres(a), metres(b)
    if x is None or y is None:
        return norm_value(a or "") == norm_value(b or "")
    return math.isclose(x, y, rel_tol=0.01, abs_tol=0.01)


def _edges_equal(gold_edges: list, pred_edges: list) -> bool:
    left = list(pred_edges)
    for kind, ends, value in gold_edges:
        for k, (pkind, pends, pvalue) in enumerate(left):
            if pkind == kind and pends == ends and (value is None and pvalue is None or (
                    value is not None and pvalue is not None and math.isclose(value, pvalue, rel_tol=0.01))):
                left.pop(k)
                break
        else:
            return False
    return not left


# ---------------------------------------------------------------------------------------------
# Result


def score_result(returned: set[str] | None, gold_row: dict | None, over_cut: bool) -> dict:
    if gold_row is None:
        return {"precision": None, "recall": None, "f1": None, "exact": None, "note": "no gold ids"}
    by_node = {node: set(ids) for node, ids in gold_row["ids"].items()}
    every = set().union(*by_node.values()) if by_node else set()
    cut_nodes = [node for node, ids in by_node.items() if over_cut and len(ids) > CUT]
    rest = set().union(*(ids for node, ids in by_node.items() if node not in cut_nodes)) if by_node else set()
    cut = every - rest
    cap = CUT * len(cut_nodes)
    expected = len(rest) + min(len(cut), cap)
    out = {"gold": len(every), "expected": expected, "cut_nodes": cut_nodes}
    if returned is None:
        return {**out, "returned": 0, "precision": 0.0, "recall": 0.0, "f1": 0.0, "exact": False, "ran": False}
    hits = len(returned & rest) + min(len(returned & cut), cap)
    out.update(returned=len(returned), ran=True)
    if not returned and not every:
        return {**out, "precision": 1.0, "recall": 1.0, "f1": 1.0, "exact": True}
    if not returned or not every:
        return {**out, "precision": 0.0, "recall": 0.0 if every else 1.0, "f1": 0.0, "exact": False}
    precision = len(returned & every) / len(returned)
    recall = hits / expected if expected else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    exact = returned == every if not cut_nodes else (returned <= every and hits == expected)
    return {**out, "precision": precision, "recall": recall, "f1": f1, "exact": exact}


# ---------------------------------------------------------------------------------------------
# One row


def score_row(row: dict, ctx: Context) -> dict:
    slow = frontend_timeout(row)
    if slow is not None:   # a pipeline failure at that hop, scored like any other timeout
        row = {**row, "status": "failed", "failed_hop": slow["hop"], "failed_turn": slow.get("turn"),
               "error": slow["error"]}
    case = ctx.cases.get(row["case_id"])
    gold = (case or {}).get("gold") or {}
    db = row.get("db")
    out = {"case_id": row["case_id"], "path": row["path"], "run_index": row.get("run_index", 0),
           "split": (case or {}).get("split", "other"), "category": (case or {}).get("category", "other"),
           "expect": gold.get("expect"), "seconds": row.get("seconds"), "status": row["status"]}
    timeouts = [h["hop"] for h in row["hops"] if not h.get("ok") and is_timeout(h)]
    out["timeout"] = timeouts[0] if timeouts else None
    llm = llm_hops(row)
    first = llm[0] if llm else None
    out["llm_seconds"] = round(sum(h.get("seconds") or 0 for h in llm), 3)
    out["llm_calls"] = [h["seconds"] for h in llm if h.get("seconds") is not None]
    out["route_calls"] = route_calls(row)
    if case is None or not gold:
        out.update(scored=False, success=None, failure="no gold for this case")
        return out
    limit = gold.get("expect") == "limit"
    if row["status"] == "harness_error" and not (limit and first is not None and first.get("ok")):
        # a limit case is scored on the model's answer even when a later hop could not run
        out.update(scored=False, success=None, failure="harness error: " + reason(row.get("error")))
        return out
    out["scored"] = True
    if limit:
        answer = llm_answer(first)
        out["answer"] = answer
        out["success"] = answer == "no_query"
        if answer == "query":
            out["failure"] = "limit answered with a query" + (" (noted)" if noted(first) else "")
        elif answer == "error":
            out["failure"] = f"{first['hop'] if first else 'llm'}: {reason((first or {}).get('error'))}"
        else:
            out["failure"] = None
        return out

    # a query case
    answers = [llm_answer(h) for h in llm]
    ran = row["status"] == "ok" and row.get("final") is not None
    objectless = ran and searched_nothing(row)
    out["success"] = ran and not objectless
    if objectless:
        out["failure"] = ("chat" if row["path"] == "chat" else "nlp") + ": area but no objects"
    elif ran:
        out["failure"] = None
    elif answers and answers[0] == "no_query":
        out["failure"] = f"{llm[0]['hop']}: no query"
    else:
        out["failure"] = f"{row.get('failed_hop') or '?'}: {reason(row.get('error'))}"
    imr = final_imr(row)
    if imr is not None and answers and answers[0] == "no_query" and not ran:
        imr = None   # an empty first answer is no IMR, even though the frontend code converts it
    out["imr"] = match_imr(imr, gold.get("imr") or {}, gold.get("query") or {}, ctx, final_osm_area(row))
    limits = list(gold.get("limits") or [])
    if limits:   # parts SPOT cannot express: kept when an answer of the row states a limit
        conditions = dict(out["imr"]["conditions"])
        stated = any(noted(h) for h in llm)
        conditions["total"] += len(limits)
        conditions["kept"] += len(limits) if stated else 0
        conditions["lost"] = list(conditions["lost"]) + ([] if stated else [f"limit {w}" for w in limits])
        out["imr"]["conditions"] = conditions
    returned = result_ids(row)
    out["result"] = score_result(returned if ran else None, ctx.gold_ids(db, row["case_id"]),
                                 db in (gold.get("over_cut_on") or []))
    cut = truncated_sets((row.get("final") or {}).get("result")) if ran else []
    out["unexpected_cut"] = bool(cut) and not out["result"].get("cut_nodes")
    out["empty"] = ran and returned is not None and not returned and out["result"].get("gold", 0) > 0
    return out


# ---------------------------------------------------------------------------------------------
# Aggregates


def percentile(values: list[float], share: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(share * len(ordered)))
    return ordered[rank - 1]


def share(items: list, test) -> float | None:
    return sum(1 for i in items if test(i)) / len(items) if items else None


def aggregate(scored: list[dict]) -> dict:
    """The figures of one group of scored rows (one path, one split, one run index)."""
    rows = [s for s in scored if s.get("scored")]
    queries = [s for s in rows if s["expect"] == "query"]
    limits = [s for s in rows if s["expect"] == "limit"]
    counted = [s for s in scored if not (s["status"] == "harness_error" and not s.get("scored"))]
    timed = [s["seconds"] for s in counted if s.get("seconds") is not None]
    figures = {
        "rows": len(scored), "scored": len(rows), "query_cases": len(queries), "limit_cases": len(limits),
        "harness_errors": sum(1 for s in scored if s["status"] == "harness_error" and not s.get("scored")),
        "pipeline_success": share(rows, lambda s: s["success"]),
        "query_success": share(queries, lambda s: s["success"]),
        "limit_success": share(limits, lambda s: s["success"]),
        "imr_perfect": share(queries, lambda s: s["imr"]["perfect"]),
    }
    counted_conditions = [s["imr"]["conditions"] for s in queries if s["imr"].get("conditions")]
    figures["all_conditions_kept"] = share(counted_conditions, lambda c: not c["lost"])
    every = sum(c["total"] for c in counted_conditions)
    figures["conditions_kept"] = sum(c["kept"] for c in counted_conditions) / every if every else None
    for field in FIELDS:
        applies = [s for s in queries if s["imr"].get(field) is not None]
        figures[f"imr_{field}"] = share(applies, lambda s: s["imr"][field])
    node_flags = [flag for s in queries for flag in s["imr"].get("node_tags") or []]
    figures["tag_match_cases"] = figures["imr_tags"]
    figures["tag_match_nodes"] = sum(node_flags) / len(node_flags) if node_flags else None
    results = [s["result"] for s in queries if s["result"].get("f1") is not None]
    for key in ("precision", "recall", "f1"):
        figures[f"result_{key}"] = mean(r[key] for r in results) if results else None
    figures["result_exact"] = share(results, lambda r: r["exact"])
    ran = [s["result"]["f1"] for s in queries if s["success"] and s["result"].get("f1") is not None]
    figures["result_f1_ran"] = mean(ran) if ran else None
    figures["empty_results"] = sum(1 for s in queries if s.get("empty"))
    figures["unexpected_cuts"] = sum(1 for s in queries if s.get("unexpected_cut"))
    figures["timeouts"] = sum(1 for s in scored if s.get("timeout"))
    figures["latency_median"] = median(timed) if timed else None
    figures["latency_p95"] = percentile(timed, 0.95)
    figures["over_budget"] = share(timed, lambda t: t > BUDGET)
    llm = [s["llm_seconds"] for s in counted if s.get("llm_seconds")]
    figures["llm_median"] = median(llm) if llm else None
    # per route call and per LLM call, not per case (a case has several calls, a dialogue several turns)
    calls = [t for s in counted for t in s.get("route_calls") or []]
    figures["route_calls"] = len(calls)
    figures["route_p95"] = percentile(calls, 0.95)
    figures["route_over_budget"] = share(calls, lambda t: t > BUDGET)
    llm_calls = [t for s in counted for t in s.get("llm_calls") or []]
    figures["llm_call_median"] = median(llm_calls) if llm_calls else None
    figures["failures"] = dict(sorted(Counter(s["failure"] for s in rows if s.get("failure")).items(),
                                      key=lambda kv: (-kv[1], kv[0])))
    return figures


def combine(per_run: list[dict]) -> dict:
    """Mean and min/max of every number over the run indices; failures summed."""
    out = {}
    for key in per_run[0]:
        values = [r[key] for r in per_run]
        if key == "failures":
            total = Counter()
            for value in values:
                total.update(value)
            out[key] = dict(sorted(total.items(), key=lambda kv: (-kv[1], kv[0])))
        elif all(isinstance(v, (int, float)) for v in values):
            out[key] = {"mean": mean(values), "min": min(values), "max": max(values)}
        else:
            known = [v for v in values if isinstance(v, (int, float))]
            out[key] = {"mean": mean(known), "min": min(known), "max": max(known)} if known else None
    out["runs"] = len(per_run)
    return out


def group_report(scored: list[dict]) -> dict:
    indices = sorted({s["run_index"] for s in scored})
    return combine([aggregate([s for s in scored if s["run_index"] == i]) for i in indices])


def build_report(run: Path, ctx: Context) -> dict:
    rows = read_rows(run)
    scored = [score_row(row, ctx) for _, row in sorted(rows.items())]
    meta_path = (run if run.is_dir() else run.parent) / "meta.json"
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    report = {"schema": REPORT_SCHEMA, "run": meta.get("run_id", run.name), "set": meta.get("set"),
              "db": meta.get("db"), "runs": meta.get("runs"), "commits": meta.get("commits"),
              "stack": meta.get("stack"), "paths": {}}
    for path in sorted({s["path"] for s in scored}, key=lambda p: (p != "oneshot", p)):
        mine = [s for s in scored if s["path"] == path]
        groups = {"all": group_report(mine)}
        for split in SPLITS:
            part = [s for s in mine if s["split"] == split]
            if part and len(part) != len(mine):
                groups[split] = group_report(part)
        categories = {}
        for category in sorted({s["category"] for s in mine}):
            part = [s for s in mine if s["category"] == category and s.get("scored")]
            if part:
                categories[category] = {
                    "rows": len(part), "success": share(part, lambda s: s["success"]),
                    "imr_perfect": share([s for s in part if "imr" in s], lambda s: s["imr"]["perfect"]),
                    "all_conditions_kept": share([s for s in part if s.get("imr", {}).get("conditions")],
                                                 lambda s: not s["imr"]["conditions"]["lost"]),
                    "result_f1": (mean(s["result"]["f1"] for s in part if s.get("result", {}).get("f1") is not None)
                                  if any(s.get("result", {}).get("f1") is not None for s in part) else None)}
        cases = {}
        for s in mine:
            entry = cases.setdefault(s["case_id"], {"success": [], "f1": [], "failure": []})
            entry["success"].append(s.get("success"))
            entry["f1"].append((s.get("result") or {}).get("f1"))
            entry["failure"].append(s.get("failure"))
        report["paths"][path] = {"groups": groups, "categories": categories, "cases": cases}
    return report


# ---------------------------------------------------------------------------------------------
# Text


ROWS = [("pipeline success", "pipeline_success", "%"), ("  query cases", "query_success", "%"),
        ("  limit cases (refused)", "limit_success", "%"), ("IMR perfect", "imr_perfect", "%")] + \
       [(f"  IMR {f}", f"imr_{f}", "%") for f in FIELDS] + \
       [("all conditions kept", "all_conditions_kept", "%"), ("  conditions kept", "conditions_kept", "%")] + \
       [("tag match (nodes)", "tag_match_nodes", "%"), ("result precision", "result_precision", "f"),
        ("result recall", "result_recall", "f"), ("result F1", "result_f1", "f"),
        ("  F1 where it ran", "result_f1_ran", "f"), ("result exact ids", "result_exact", "%"),
        ("empty results", "empty_results", "n"), ("unexpected cuts", "unexpected_cuts", "n"),
        ("timeouts", "timeouts", "n"), ("latency median s", "latency_median", "s"),
        ("latency p95 s", "latency_p95", "s"), ("cases over 60 s", "over_budget", "%"),
        ("route call p95 s", "route_p95", "s"), ("route calls over 60 s", "route_over_budget", "%"),
        ("LLM per case median s", "llm_median", "s"), ("LLM call median s", "llm_call_median", "s"),
        ("harness errors (unscored)", "harness_errors", "n")]


def _fmt(value, kind: str) -> str:
    if value is None:
        return "-"
    if kind == "%":
        return f"{100 * value:.1f}%"
    if kind == "f":
        return f"{value:.3f}"
    if kind == "s":
        return f"{value:.1f}"
    return f"{value:g}" if isinstance(value, float) else str(value)


def _cell(figure, kind: str) -> str:
    if figure is None:
        return "-"
    text = _fmt(figure["mean"], kind)
    if figure["min"] != figure["max"]:
        text += f" ({_fmt(figure['min'], kind)}-{_fmt(figure['max'], kind)})"
    return text


def _delta(delta: float, kind: str) -> str:
    if kind == "%":
        return f"{100 * delta:+.1f} pp"
    if kind == "f":
        return f"{delta:+.3f}"
    if kind == "s":
        return f"{delta:+.1f} s"
    return f"{delta:+g}"


def render(report: dict, other: dict | None = None, categories: bool = False) -> str:
    lines = [f"run {report['run']}  set {report['set']}  db {report['db']}  runs {report['runs']}"]
    if other:
        lines.append(f"  vs {other['run']}  set {other['set']}  db {other['db']}  runs {other['runs']}")
    for path, data in report["paths"].items():
        theirs = (other or {}).get("paths", {}).get(path)
        for group, figures in data["groups"].items():
            lines.append("")
            lines.append(f"== {path} / {group}: {figures['rows']['mean']:g} rows per run, "
                         f"{figures['query_cases']['mean']:g} query and {figures['limit_cases']['mean']:g} "
                         f"limit cases, {figures['runs']} run(s)")
            base = (theirs or {}).get("groups", {}).get(group)
            for label, key, kind in ROWS:
                mine = figures.get(key)
                text = f"  {label:<26}{_cell(mine, kind):>22}"
                if base is not None:
                    theirs_fig = base.get(key)
                    text += f"{_cell(theirs_fig, kind):>22}"
                    if mine is not None and theirs_fig is not None:
                        delta = mine["mean"] - theirs_fig["mean"]
                        spans = [f["max"] - f["min"] for f in (mine, theirs_fig)]
                        band = max(spans) if figures["runs"] > 1 or base["runs"] > 1 else None
                        text += "  " + _delta(delta, kind)
                        if band is None:
                            text += "  (1 run each: no band)" if delta else ""
                        elif abs(delta) > band:
                            text += "  beyond noise"
                lines.append(text)
            failures = figures["failures"]
            if failures:
                lines.append("  first failing hop: " + "; ".join(f"{k} {v}" for k, v in failures.items()))
        if theirs:
            flips = _flips(data["cases"], theirs["cases"])
            lines.append(f"  cases: {len(flips['better'])} better, {len(flips['worse'])} worse than {other['run']}"
                         + (f"; better {', '.join(flips['better'][:12])}" if flips["better"] else "")
                         + (f"; worse {', '.join(flips['worse'][:12])}" if flips["worse"] else ""))
        if categories:
            lines.append(f"  by category ({path}): success / IMR perfect / all conditions kept / result F1")
            for category, c in data["categories"].items():
                lines.append(f"    {category:<18}{c['rows']:>4}  {_fmt(c['success'], '%'):>7}  "
                             f"{_fmt(c['imr_perfect'], '%'):>7}  {_fmt(c.get('all_conditions_kept'), '%'):>7}  "
                             f"{_fmt(c['result_f1'], 'f'):>6}")
    return "\n".join(lines)


def _flips(mine: dict, theirs: dict) -> dict:
    better, worse = [], []
    for case_id in sorted(set(mine) & set(theirs)):
        a = [x for x in mine[case_id]["f1"] if x is not None] or \
            [float(bool(x)) for x in mine[case_id]["success"] if x is not None]
        b = [x for x in theirs[case_id]["f1"] if x is not None] or \
            [float(bool(x)) for x in theirs[case_id]["success"] if x is not None]
        if not a or not b:
            continue
        if mean(a) > mean(b) + 1e-9:
            better.append(case_id)
        elif mean(a) < mean(b) - 1e-9:
            worse.append(case_id)
    return {"better": better, "worse": worse}


def load_context(settings, index_path: Path | None = None) -> Context:
    cases = {}
    for name in case_sets.available_sets():
        for line in case_sets.set_path(name).read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.lstrip().startswith("//"):
                data = json.loads(line)
                cases.setdefault(str(data["id"]), data)
    index = gold_mod.load_index(index_path) if index_path and index_path.exists() else None
    return Context(cases, index=index, geocoder=GeocodeCache(settings.geocode_dir))


def report_command(run: Path, vs: Path | None, settings, index_path: Path | None, as_json: bool = False,
                   categories: bool = False, log=print) -> int:
    ctx = load_context(settings, index_path)
    report = build_report(run, ctx)
    other = build_report(vs, ctx) if vs else None
    folder = run if run.is_dir() else run.parent
    (folder / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False, sort_keys=True))
    if as_json:
        log(json.dumps({"report": report, "vs": other}, indent=1, ensure_ascii=False, sort_keys=True))
    else:
        log(render(report, other, categories))
    return 0
