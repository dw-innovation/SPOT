"""Layers 5 (end to end) and 6 (dialogues): runs of the e2e harness, scored by `e2e/score.py`, and
regrouped for the summary and the detail tables (kind of question, hop where it broke, area and
script, one row per failing case)."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean

from e2e import score
from e2e.cli import tag_index_path
from e2e.compare import read_rows
from e2e.config import load_settings
from e2e.geocode import GeocodeCacheMiss

# The kinds of question of the summary, from the gold set's categories (a case that expects a
# limit is a limit case whatever its category).
KINDS = {
    "basic": "plain objects", "multi_object": "plain objects", "any_bundle": "plain objects",
    "vague": "vague wording",
    "distance_unit": "distances", "spatial_term": "distances",
    "height_compare": "heights and measurements",
    "colour": "colours",
    "name_diacritics": "names, Latin", "same_name": "names, Latin",
    "name_nonlatin": "names, non-Latin",
    "contains": "contains / inside",
    "shapes": "lines and shapes", "alternatives": "A or B",
    "terms_part": "finer terms", "terms_size": "finer terms", "terms_direction": "finer terms",
    "terms_absence": "finer terms", "terms_count": "finer terms", "terms_top": "finer terms",
    "terms_min_distance": "finer terms",
    "cluster": "clusters",
    "property": "properties",
    "area": "areas", "several_areas": "areas", "flexible_areas": "areas",
    "limit": "limit cases",
    "dialogue": "dialogues",
}
KIND_ORDER = ["plain objects", "distances", "heights and measurements", "colours", "names, Latin",
              "names, non-Latin", "contains / inside", "lines and shapes", "A or B", "finer terms", "clusters", "properties", "areas", "vague wording",
              "limit cases", "dialogues", "other"]

# Where a failure broke, from the first failing hop the scorer names.
HOPS = {"nlp": "LLM", "chat": "LLM", "convert": "frontend code", "sync": "frontend code",
        "merge": "frontend code", "validate": "schema validate", "geocode": "geocode", "run": "query API"}
HOP_ORDER = ["LLM", "tag search", "frontend code", "schema validate", "geocode", "query API", "harness", "other",
             "ran: IMR differs from the gold", "ran: IMR right, ids differ"]
CYRILLIC = re.compile(r"[Ѐ-ӿ]")


def kind_of(case: dict) -> str:
    if ((case.get("gold") or {}).get("expect")) == "limit":
        return "limit cases"
    return KINDS.get(case.get("category") or "", "other")


def hop_of(failure: str | None) -> str | None:
    """The part of the pipeline a failure line of the scorer points at."""
    if not failure:
        return None
    if failure.startswith("limit answered with a query"):
        return "LLM"
    if failure.startswith("harness error"):
        return "harness"
    hop, _, reason = failure.partition(":")
    if re.search(r"tag ?search", reason, re.I):
        return "tag search"
    return HOPS.get(hop.strip(), "other")


def script_of(case: dict) -> str:
    text = " ".join([case.get("sentence") or "", *(case.get("turns") or [])])
    return "Cyrillic" if CYRILLIC.search(text) else "Latin"


def _first_lon(geometry) -> float | None:
    coords = (geometry or {}).get("coordinates")
    while isinstance(coords, list) and coords and isinstance(coords[0], list):
        coords = coords[0]
    return float(coords[0]) if isinstance(coords, list) and coords else None


class Regions:
    """The extract a case's area lies in, from its recorded outline (longitude east of 19° = North
    Macedonia, else the Köln region); "map view" for a case without an area name."""

    def __init__(self, geocoder):
        self.geocoder = geocoder
        self.known: dict[str, str] = {}

    def of(self, case: dict) -> str:
        names = case.get("areas") or []
        if not names:
            return "map view"
        name = names[0]
        if name not in self.known:
            region = "unknown"
            try:
                area = self.geocoder.lookup(name)
                lon = _first_lon(area.geometry) if area else None
                if lon is not None:
                    region = "North Macedonia" if lon > 19 else "Köln, Bonn, Aachen"
            except GeocodeCacheMiss:
                pass
            self.known[name] = region
        return self.known[name]


@dataclass
class SetRun:
    """One case set of one run: the scored rows next to the raw ones."""
    name: str                      # quick, dev, heldout, dialogues
    run: str                       # the e2e run id
    db: str | None
    runs: int
    rows: list[dict] = field(default_factory=list)       # raw rows (rows.jsonl)
    scored: list[dict] = field(default_factory=list)     # score.score_row of each

    def paths(self) -> list[str]:
        return sorted({s["path"] for s in self.scored}, key=lambda p: (p != "oneshot", p))

    def case_ids(self) -> set[str]:
        return {s["case_id"] for s in self.scored}


class Scorer:
    def __init__(self):
        self.settings = load_settings()
        self.ctx = score.load_context(self.settings, tag_index_path(self.settings))
        self.regions = Regions(self.ctx.geocoder)

    def case(self, case_id: str) -> dict:
        return self.ctx.cases.get(case_id) or {}

    def load(self, name: str, folder: Path, only: set[str] | None = None) -> SetRun:
        rows = read_rows(folder)
        meta_path = folder / "meta.json"
        meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
        kept = [row for _, row in sorted(rows.items()) if only is None or row["case_id"] in only]
        return SetRun(name=name, run=meta.get("run_id", folder.name), db=meta.get("db"),
                      runs=meta.get("runs") or 1, rows=kept,
                      scored=[score.score_row(row, self.ctx) for row in kept])


def figures(run: SetRun, path: str) -> dict:
    """The e2e report's figures for one path (mean and min-max over the run indices)."""
    mine = [s for s in run.scored if s["path"] == path]
    return score.group_report(mine) if mine else {}


def case_table(run: SetRun, path: str) -> dict:
    cases = {}
    for s in run.scored:
        if s["path"] != path:
            continue
        entry = cases.setdefault(s["case_id"], {"success": [], "f1": [], "failure": []})
        entry["success"].append(s.get("success"))
        entry["f1"].append((s.get("result") or {}).get("f1"))
        entry["failure"].append(s.get("failure"))
    return cases


def flips(run: SetRun, base: SetRun | None, path: str) -> dict:
    if base is None:
        return {"better": [], "worse": []}
    return score._flips(case_table(run, path), case_table(base, path))


def _share(items, test):
    return sum(1 for i in items if test(i)) / len(items) if items else None


def by_kind(run: SetRun, scorer: Scorer, base: SetRun | None = None) -> dict:
    """{kind: {path: {rows, success, f1, better, worse}}}"""
    out: dict = {}
    for path in run.paths():
        flip = flips(run, base, path)
        for kind in KIND_ORDER:
            rows = [s for s in run.scored if s["path"] == path and s.get("scored")
                    and kind_of(scorer.case(s["case_id"])) == kind]
            if not rows:
                continue
            ids = {s["case_id"] for s in rows}
            f1 = [s["result"]["f1"] for s in rows if (s.get("result") or {}).get("f1") is not None]
            out.setdefault(kind, {})[path] = {
                "cases": len(ids), "success": _share(rows, lambda s: s["success"]),
                "f1": mean(f1) if f1 else None,
                "better": sorted(ids & set(flip["better"])), "worse": sorted(ids & set(flip["worse"]))}
    return out


# The docs check's G4: the cases SPOT can answer, the ones it can answer only in part (the gold has a
# query and names the parts SPOT cannot express, `gold.limits`), and the ones it cannot answer at all
# (`gold.expect = "limit"`), scored apart so a better refusal rate does not hide in the query cases.
ANSWERABLE_ORDER = ["answerable", "partly answerable", "unanswerable"]


def answerable_of(case: dict) -> str:
    gold = case.get("gold") or {}
    if gold.get("expect") == "limit":
        return "unanswerable"
    return "partly answerable" if gold.get("limits") else "answerable"


def by_answerable(run: SetRun, scorer: Scorer) -> dict:
    """{group: {path: {cases, success, f1, limit_stated}}}; `limit_stated` only for the partly
    answerable cases: the share of rows whose answer named every part SPOT cannot express."""
    out: dict = {}
    for path in run.paths():
        for group in ANSWERABLE_ORDER:
            rows = [s for s in run.scored if s["path"] == path and s.get("scored")
                    and answerable_of(scorer.case(s["case_id"])) == group]
            if not rows:
                continue
            f1 = [s["result"]["f1"] for s in rows if (s.get("result") or {}).get("f1") is not None]
            stated = None
            if group == "partly answerable":
                stated = _share(rows, lambda s: not any(str(lost).startswith("limit ") for lost in
                                                        (((s.get("imr") or {}).get("conditions") or {}).get("lost") or [])))
            out.setdefault(group, {})[path] = {"cases": len({s["case_id"] for s in rows}), "rows": len(rows),
                                               "success": _share(rows, lambda s: s["success"]),
                                               "f1": mean(f1) if f1 else None, "limit_stated": stated}
    return out


def broke_at(s: dict) -> str | None:
    """Where a scored row broke; for a row that ran, whether its IMR or only its ids differ."""
    if not s.get("scored"):
        return hop_of(s.get("failure")) if (s.get("failure") or "").startswith("harness") else None
    if not s["success"]:
        return hop_of(s.get("failure"))
    if s.get("expect") != "query":
        return None
    f1 = (s.get("result") or {}).get("f1")
    if f1 is None or f1 >= 1.0 - 1e-9:
        return None
    return "ran: IMR right, ids differ" if s["imr"]["perfect"] else "ran: IMR differs from the gold"


def by_hop(run: SetRun) -> dict:
    """{hop: {path: {"rows": n, "cases": [ids]}}}"""
    out: dict = {}
    for s in run.scored:
        hop = broke_at(s)
        if hop is None:
            continue
        entry = out.setdefault(hop, {}).setdefault(s["path"], {"rows": 0, "cases": set()})
        entry["rows"] += 1
        entry["cases"].add(s["case_id"])
    return {hop: {p: {"rows": e["rows"], "cases": sorted(e["cases"])} for p, e in paths.items()}
            for hop, paths in sorted(out.items(), key=lambda kv: HOP_ORDER.index(kv[0]) if kv[0] in HOP_ORDER else 99)}


def by_area(run: SetRun, scorer: Scorer) -> dict:
    """{(region, script): {path: {cases, success, f1}}}"""
    groups: dict = defaultdict(lambda: defaultdict(list))
    for s in run.scored:
        if not s.get("scored"):
            continue
        case = scorer.case(s["case_id"])
        groups[(scorer.regions.of(case), script_of(case))][s["path"]].append(s)
    out = {}
    for key in sorted(groups):
        out[key] = {}
        for path, rows in groups[key].items():
            f1 = [s["result"]["f1"] for s in rows if (s.get("result") or {}).get("f1") is not None]
            out[key][path] = {"cases": len({s["case_id"] for s in rows}),
                              "success": _share(rows, lambda s: s["success"]), "f1": mean(f1) if f1 else None}
    return out


def compact_query(query: dict | None) -> str:
    """A short text of a chat-format query or an IMR: area; objects with their filters; relations."""
    if not query:
        return "(no search)"
    area = query.get("area") or {}
    parts = [f"area {area.get('value') or area.get('type') or '?'}"]
    nodes = query.get("entities") or query.get("nodes") or []
    names = []
    for node in nodes:
        text = str(node.get("name") or node.get("id"))
        if node.get("type") == "cluster":
            text += f" (cluster {node.get('minPoints')} within {node.get('maxDistance')})"
        props = node.get("properties") or []
        extra = [f"{p.get('name')} {p.get('operator', '')} {p.get('value', '')}".strip() for p in props]
        if extra:
            text += " [" + "; ".join(extra) + "]"
        names.append(text)
    parts.append("objects: " + (", ".join(names) or "none"))
    edges = query.get("relations") or query.get("edges") or []
    if edges:
        parts.append("relations: " + ", ".join(
            f"{e.get('source')}-{e.get('target')} {e.get('type')} {e.get('value') or e.get('distance') or ''}".strip()
            for e in edges))
    return "; ".join(parts)


# The fixed bugs a kind of e2e case would show again (session 18e): a failing case names them, so a
# fix that came back on the whole pipeline is said in the summary next to the hop where it broke.
CATEGORY_BUGS = {
    "cluster": ("NLP1", "CAP-bug3"), "same_name": ("NLP16", "INF19"), "height_compare": ("QA1", "QA9"),
    "distance_unit": ("QA2", "NLP5"), "name_nonlatin": ("CAP-bug1",), "name_diacritics": ("CAP-bug1",),
    "contains": ("CAP-bug4", "INF18"), "colour": ("NLP3", "TS13"), "any_bundle": ("QA20",),
    "property": ("NLP2", "NLP4", "QA20"), "limit": ("NLP17",), "spatial_term": ("NLP8",),
    "shapes": ("CAP-c6", "CAP-c7"), "alternatives": ("CAP-c12",), "terms_part": ("CAP-c8",),
    "terms_size": ("CAP-c10",), "terms_direction": ("CAP-c9",), "terms_absence": ("CAP-c14",),
    "terms_count": ("CAP-c11",), "terms_top": ("CAP-c13",), "terms_min_distance": ("CAP-c14",), "tag_candidates": ("CAP-c1",), "all_conditions": ("CAP-c2",),
}


def guards(case: dict) -> tuple[str, ...]:
    return CATEGORY_BUGS.get(case.get("category") or "", ())


def failing_rows(run: SetRun, scorer: Scorer) -> list[dict]:
    """One entry per path and case that failed in at least one run: the first failing run's details."""
    out = {}
    for row, s in zip(run.rows, run.scored):
        if s.get("success") is not False and s.get("scored", True):
            continue
        key = (s["path"], s["case_id"])
        entry = out.get(key)
        if entry is None:
            case = scorer.case(s["case_id"])
            gold = case.get("gold") or {}
            got = score.final_imr(row)
            entry = out[key] = {
                "set": run.name, "path": s["path"], "case_id": s["case_id"], "kind": kind_of(case),
                "sentence": case.get("sentence") or " / ".join(case.get("turns") or []),
                "hop": broke_at(s) or hop_of(s.get("failure")), "reason": s.get("failure"),
                "failed_runs": 0, "runs": 0, "guards": list(guards(case)),
                "expected": compact_query(gold.get("query")) if gold.get("expect") != "limit" else "a limit, no search",
                "got": compact_query(got) if got else "(no search)",
                "gold_imr": gold.get("imr"), "imr": got}
        entry["failed_runs"] += 1
    for s in run.scored:
        key = (s["path"], s["case_id"])
        if key in out:
            out[key]["runs"] += 1
    return sorted(out.values(), key=lambda e: (e["path"] != "oneshot", e["path"], e["case_id"]))
