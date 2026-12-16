"""Properties and attributes: new property bundles, the property survey and the import proposal.

    python -m bundle_lab.properties report             # rows P... of changes.xlsx, properties.xlsx, source `prop`
    python -m bundle_lab.properties measure            # each group of property rows on the gap candidate (dev only)
    python -m bundle_lab.properties import-proposal    # data/work/bundles/import_proposal.md (+ .xlsx)

Inputs: the hand-checked entries of `bundle_lab/property_rows.json` (rows, survey decisions, asks the
query cannot express); the base sheet with the lint and gap rows applied (the "gap candidate": property
rows are written on top of them); `demand.xlsx` (session 2), `world.xlsx` and `import_keys.xlsx`
(session 3), cached taginfo and the iD tagging schema's fields (`fields.json`, labels and terms from
the English translation).

`report`:
- every entry becomes a change row: `new_property` (a property bundle), `descriptor_add` (words for an
  existing property bundle), `fix` (tags or core/prop of a bundle). The evidence gives taginfo counts,
  the iD field, the user phrases with their prompt counts, the expected gain (prompt share x world
  uses, as in `gaps`), the value type as the chat reads it (`spot_api.chat.descriptors`: ***any*** or a
  fixed value = flag, ***numeric*** = number, ***example*** = exact value, ~***example*** = text
  search) and how the chat writes it in a query; `needs_import` comes from the import's key lists,
  `needs_query` from the entry (what the query API cannot do today);
- checks as in `gaps`: each row applies alone on the gap candidate and all together, descriptors stay
  unique, and no descriptor is a held-out phrase of any retrieval source, except the iD field label of
  the row's own key (its canonical name);
- the retrieval source `prop`: the iD field labels and terms of the keys a row brings in (fields named
  after the key, or listed in the entry's `fields`) and the row's `answers` that no other source holds,
  each expecting the rows that use the key, minus phrases that are descriptors; split 70/30 by the same
  hash as `gap`. Answers that another source holds are relabelled (the new bundle counts as right too);
- `data/work/bundles/properties.xlsx`: `rows` (ranked by gain, value type, chat form, query support),
  `survey` (each property key: world uses, top values, user demand, existing bundle, import class,
  query support, decision), `attribute_demand` (the attribute phrases of session 2 with the row that
  answers them) and `query_needs`.

`import-proposal`: the keys the documented import (47 keys) does not keep, used by the candidate sheet
(base + lint + gap + property rows), ranked greedily by the bundles each unblocks (no alternative of a
bundle can match without it), then by taginfo uses; per key the bundles that use it, the property rows
that need it, its uses on nodes / ways / relations, the share of its objects that carry a kept key
already (taginfo's key combinations: a lower bound, the largest single kept key), the new rows (upper
bound) and the size of the stored tags it adds (uses x (key + mean value length + 8 bytes), the mean
from taginfo's top values: a rough planet-wide figure).
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd

from .changes import BASE_SHEET, CHANGES_XLSX, apply_rows, is_empty, new_id, read_changes, split_items, write_changes
from .gaps import (DISTINCT_PROMPTS, demand_of, entry_parts, gap_split, held_out_phrases, prompt_counts, receiver,
                   relabel_map as gap_relabel_map, resolve, to_row as gap_to_row, world_count)
from .gaps import load_entries as load_gap_entries
from .lint import BUNDLES, CANDIDATES, World, bundle_name, check_rows, describe_delta, parse_tag
from .retrieval import TESTSET, compare_key, load_testset, norm, write_testset

ENTRIES = Path(__file__).with_name("property_rows.json")
DEMAND_XLSX = BUNDLES / "demand.xlsx"
WORLD_XLSX = BUNDLES / "world.xlsx"
PROPERTIES_XLSX = BUNDLES / "properties.xlsx"
PROPOSAL_MD = BUNDLES / "import_proposal.md"
PROPOSAL_XLSX = BUNDLES / "import_proposal.xlsx"
SOURCE = "properties"
GROUPS = ["new_property", "descriptor_add", "tags"]
DEV_KEYS = ("gold/dev", "gold_hand/dev", "user/dev", "wiki/dev", "gap/dev", "prop/dev", "descriptors/all")
JSONB_ENTRY_BYTES = 8          # jsonb: about 4 bytes per key and per value entry header


# ----- pure helpers ---------------------------------------------------------------- #

def value_type(tags: str) -> str:
    """The chat's reading of a property bundle's tags (spot_api.chat.descriptors._property_spec)."""
    tags = str(tags)
    if "~***" in tags:
        return "text search (~)"
    if "***numeric***" in tags:
        return "number (=, <, >)"
    if "***example***" in tags:
        return "exact value (=)"
    return "flag (no value)"


def query_support(tags: str) -> str:
    """What the query API does with the bundle's filters (spot_api/query/lib/ctes/construct_where_clause.py)."""
    kinds = []
    for item in split_items(tags, "tags"):
        for _, op, v in parse_tag(item):
            if v == "***any***":
                kinds.append("key exists (tags ? key)")
            elif v == "***numeric***":
                kinds.append("number compare (plain numbers only)")
            elif op == "~":
                kinds.append("text regex over letters and digits")
            elif v == "***example***":
                kinds.append("exact value")
            else:
                kinds.append("fixed value")
    return ", ".join(dict.fromkeys(kinds))


def tag_keys(tags: str) -> list[str]:
    keys = []
    for item in split_items(tags, "tags"):
        for k, _, _ in parse_tag(item):
            for key in re.findall(r'"([^"]+)"', k) or [k]:
                if key not in keys:
                    keys.append(key)
    return keys


def field_phrases(fields: dict, labels: dict, key: str, extra: list[str] = ()) -> list[str]:
    """English iD label and terms of the fields named after `key` ('roof:shape' -> 'roof/shape') or listed in
    `extra`; parentheses are dropped ('Height (Meters)' -> 'height')."""
    out = []
    for fid, f in fields.items():
        if fid.replace("/", ":") != key and fid not in extra:
            continue
        if fid in extra or f.get("key") == key:
            tr = labels.get(fid, {})
            for p in [tr.get("label", "")] + list(tr.get("terms") or []):
                p = norm(re.sub(r"\([^)]*\)", "", str(p)))
                if p and p not in out:
                    out.append(p)
    return out


def canonical_labels(fields: dict, labels: dict, entry: dict) -> set[str]:
    """compare keys of the iD field labels of the entry's own fields (its canonical names)."""
    out = set()
    for fid in entry.get("fields", []):
        label = labels.get(fid, {}).get("label")
        if label:
            out.add(compare_key(re.sub(r"\([^)]*\)", "", label)))
    return out


def prop_phrases(entries: list[dict], df: pd.DataFrame, fields: dict, labels: dict, tested: set[str],
                 descriptors: set[str]) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Phrases of the `prop` source -> expected bundle ids, and answers other sources hold -> extra ids.
    A field phrase expects every new or changed bundle whose tags use the field's key."""
    by_key: dict[str, list[str]] = defaultdict(list)
    for e in entries:
        for key in tag_keys(e.get("tags", "")) if e["kind"] == "new_property" else []:
            by_key[key].append(e["id"])
    targets = {e["id"]: receiver(e, df) for e in entries if e.get("field") != "core/prop"}
    phrases: dict[str, list[str]] = defaultdict(list)
    relabel: dict[str, list[str]] = defaultdict(list)
    for e in entries:
        if e["kind"] != "new_property":
            pool = []
        else:
            pool = [p for key in tag_keys(e["tags"]) for p in field_phrases(fields, labels, key, e.get("fields", []))]
        for phrase in pool:
            p = compare_key(phrase)
            if p in tested or p in descriptors:
                continue
            for key in tag_keys(e["tags"]):
                for rid in by_key.get(key, []):
                    if targets[rid] not in phrases[norm(phrase)]:
                        phrases[norm(phrase)].append(targets[rid])
        for phrase in e.get("answers", []):
            p, target = norm(phrase), targets.get(e["id"])
            if not p or target is None:
                continue
            if compare_key(p) in tested:
                if target not in relabel[p]:
                    relabel[p].append(target)
            elif compare_key(p) not in descriptors and target not in phrases[p]:
                phrases[p].append(target)
    return dict(phrases), dict(relabel)


def row_parts(e: dict) -> dict:
    if e.get("field") == "core/prop":
        return {"new_descriptors": [], "moved": [], "tags": []}
    return entry_parts(e)


def to_row(e: dict, df: pd.DataFrame) -> dict:
    """A change row from an entry (gaps.to_row, plus the core/prop field)."""
    if e.get("field") == "core/prop":
        i = resolve(df, e["bundle"])
        row = {"id": e["id"], "kind": "fix", "group": e.get("group", "tags"), "bundle_index": i,
               "bundle_name": e.get("name") or bundle_name(df[df["index"].astype(str) == i].iloc[0]),
               "field": "core/prop", "before": e["before"], "after": e["after"], "target_index": "", "evidence": "",
               "needs_import": "", "needs_query": e.get("needs_query", ""), "risk": e.get("risk", "medium"),
               "source": f"{SOURCE}:core_prop", "trial_result": "", "team_decision": ""}
        return row
    row = gap_to_row(e, df)
    row["group"] = e["group"] if e["group"] in GROUPS else "new_property"
    row["source"] = f"{SOURCE}:{e['kind']}"
    return row


def greedy_order(blocked: dict[str, set[str]], counts: dict[str, int]) -> list[tuple[str, int, int]]:
    """blocked: bundle id -> the missing keys of its cheapest alternatives (any one set unblocks it) given as
    a set of frozensets; returns (key, bundles unblocked when added after the keys before it, cumulative),
    keys picked by most bundles unblocked, then most uses. Keys that unblock nothing come last, by uses."""
    keys = {k for alts in blocked.values() for alt in alts for k in alt}
    chosen: set[str] = set()
    done: set[str] = set()
    out, total = [], 0
    while True:
        best, best_n = None, 0
        for k in sorted(keys - chosen):
            n = sum(1 for b, alts in blocked.items() if b not in done and any(alt <= chosen | {k} for alt in alts))
            if n > best_n or (n == best_n and n > 0 and counts.get(k, 0) > counts.get(best, 0)):
                best, best_n = k, n
        if best is None:
            break
        chosen.add(best)
        newly = {b for b, alts in blocked.items() if b not in done and any(alt <= chosen for alt in alts)}
        done |= newly
        total += len(newly)
        out.append((best, len(newly), total))
    for k in sorted(keys - chosen, key=lambda x: -counts.get(x, 0)):
        out.append((k, 0, total))
    return out


def stored_bytes(uses: int, key: str, mean_value_len: float | None) -> int | None:
    if mean_value_len is None:
        return None
    return int(uses * (len(key) + mean_value_len + JSONB_ENTRY_BYTES))


# ----- inputs ------------------------------------------------------------------- #

def load_entries(path=ENTRIES) -> dict:
    return json.loads(Path(path).read_text("utf-8"))


def gap_candidate(base: pd.DataFrame, changes: pd.DataFrame) -> pd.DataFrame:
    """The base sheet with the lint and the gap rows (sessions 4 and 5)."""
    rows = changes[changes["source"].str.startswith(("lint", "gaps"))]
    return apply_rows(base, rows.to_dict(orient="records"))


def id_fields(world: World) -> tuple[dict, dict]:
    from .world import ID_SCHEMA, WORLD_CACHE, Fetcher
    fetch = Fetcher(WORLD_CACHE, offline=world.fetch.offline)
    fields = fetch.get(f"{ID_SCHEMA}/fields.json")
    labels = fetch.get(f"{ID_SCHEMA}/translations/en.json")["en"]["presets"]["fields"]
    return fields, labels


def key_stats(world: World, key: str) -> dict:
    from .world import TAGINFO
    try:
        data = world.fetch.get(f"{TAGINFO}/key/stats", {"key": key})["data"]
    except FileNotFoundError:
        return {}
    return {s["type"]: s["count"] for s in data}


def key_values(world: World, key: str, n: int = 50) -> list[dict]:
    from .world import TAGINFO
    try:
        return world.fetch.get(f"{TAGINFO}/key/values", {"key": key, "page": 1, "rp": n, "sortname": "count",
                                                         "sortorder": "desc"})["data"]
    except FileNotFoundError:
        return []


def key_combinations(world: World, key: str) -> list[dict]:
    from .world import TAGINFO
    try:
        params = {"key": key, "filter": "all", "sortname": "together_count", "sortorder": "desc", "page": 1, "rp": 30}
        return world.fetch.get(f"{TAGINFO}/key/combinations", params)["data"]
    except FileNotFoundError:
        return []


def uses_of(e: dict, parts: dict, candidate: pd.DataFrame, target: str, world: World) -> tuple[int, str]:
    """World uses for the gain: concrete tags by taginfo, key-wide wildcards by the key's uses."""
    items = parts["tags"]
    what = "the tags it brings in"
    if not items:
        cell = candidate.loc[candidate["index"].astype(str) == target, "tags"]
        items, what = split_items(cell.iloc[0] if len(cell) else "", "tags"), "the receiving bundle's tags"
    concrete = world_count(items, world.counts)
    wild = 0
    for item in items:
        for k, _, v in parse_tag(item):
            if "***" in v:
                wild = max(wild, key_stats(world, k).get("all", 0))
    return max(concrete, wild), what


# ----- report ------------------------------------------------------------------- #

def report(offline: bool = False) -> dict:
    data = load_entries()
    entries = data["rows"]
    base = pd.read_excel(BASE_SHEET)
    changes = read_changes()
    gap_df = gap_candidate(base, changes)
    world = World(offline=offline)
    fields, labels = id_fields(world)
    prompts = prompt_counts()
    testset = load_testset() if TESTSET.exists() else []
    others = [r for r in testset if r["source"] != "prop"]

    rows = [to_row(e, gap_df) for e in entries]
    check_rows(gap_df, rows)                               # alone, together, descriptors unique
    earlier = changes[changes["source"].str.startswith(("lint", "gaps"))].to_dict(orient="records")
    candidate = apply_rows(base, earlier + rows)           # all rows together on the base sheet
    descriptors = {compare_key(d) for cell in pd.concat([base["descriptors"], candidate["descriptors"]])
                   for d in split_items(cell, "descriptors")}
    tested = {compare_key(r["phrase"]) for r in others}
    pool, _ = prop_phrases(entries, gap_df, fields, labels, tested, set())
    held = held_out_phrases(others) | {compare_key(p) for p in pool if gap_split(p) == "holdout"}
    bad = [f"{e['id']}: '{d}'" for e in entries for d in row_parts(e)["new_descriptors"]
           if compare_key(d) in held and compare_key(d) not in canonical_labels(fields, labels, e)]
    if bad:
        raise ValueError("descriptors that are held-out test phrases: " + "; ".join(bad))
    phrases, relabel = prop_phrases(entries, gap_df, fields, labels, tested, descriptors)

    ranked = []
    for e, row in zip(entries, rows):
        parts = row_parts(e)
        target = row["bundle_index"] or receiver(e, gap_df)
        uses, what = uses_of(e, parts, candidate, target, world)
        asked, found = demand_of(e.get("answers", []) + parts["new_descriptors"], prompts)
        share = asked / DISTINCT_PROMPTS
        gain = share * uses
        tags = e.get("tags", "") if e["kind"] == "new_property" else \
            candidate.loc[candidate["index"].astype(str) == target, "tags"].iloc[0]
        evidence = []
        concrete = world.describe(parts["tags"]) if parts["tags"] else ""
        if concrete:
            evidence.append(f"taginfo: {concrete}")
        wild = [f"{k}=* {key_stats(world, k).get('all', '?'):,}" for item in parts["tags"]
                for k, _, v in parse_tag(item) if "***" in v]
        if wild:
            evidence.append("taginfo key uses: " + "; ".join(dict.fromkeys(wild)))
        field_names = [labels.get(f, {}).get("label", "") for f in e.get("fields", [])]
        if any(field_names):
            evidence.append("iD field: " + ", ".join(f for f in field_names if f))
        evidence.append("users: " + (", ".join(f"'{p}' {n}" for p, n in found[:6]) +
                                     f" (sum {asked} of {DISTINCT_PROMPTS:,} distinct prompts)" if found else "none"))
        evidence.append(f"expected gain {gain:,.1f} = prompt share {share:.4f} x {uses:,} uses of {what}")
        if e["kind"] == "new_property" or e.get("field") == "core/prop" or parts["tags"]:
            evidence.append(f"value type: {value_type(tags)}; query: {query_support(tags)}")
        if e.get("chat"):
            evidence.append(f"the chat writes {e['chat']}")
        if e.get("why"):
            evidence.append(e["why"])
        row["evidence"] = "; ".join(evidence)
        row["needs_import"] = world.needs_import(parts["tags"]) if parts["tags"] else ""
        ranked.append({"id": e["id"], "kind": e["kind"], "group": row["group"],
                       "survey_group": e.get("group", ""), "bundle": row["bundle_name"],
                       "descriptors": e.get("descriptors", e.get("add", "")), "tags": e.get("tags", ""),
                       "value_type": value_type(tags) if e["kind"] == "new_property" else "",
                       "chat_writes": e.get("chat", ""), "query_support": query_support(tags),
                       "prompts": asked, "prompt_share": round(share, 5), "world_uses": uses, "gain": round(gain, 2),
                       "needs_import": row["needs_import"], "needs_query": row["needs_query"], "risk": row["risk"],
                       "answers": ", ".join(e.get("answers", []))})
    order = sorted(range(len(rows)), key=lambda n: (-ranked[n]["gain"], -ranked[n]["world_uses"], rows[n]["id"]))
    rows = [rows[n] for n in order]
    ranked = [dict(ranked[n], rank=k + 1) for k, n in enumerate(order)]
    write_changes(rows, SOURCE)

    prop_rows = [{"phrase": p, "source": "prop", "kind": "prop", "split": gap_split(p), "expected_ids": ids,
                  "expected_imrs": []} for p, ids in sorted(phrases.items())]
    write_testset(others + prop_rows)

    tables = side_tables(data, entries, candidate, world, prompts)
    with pd.ExcelWriter(PROPERTIES_XLSX, engine="openpyxl") as xl:
        pd.DataFrame(ranked).to_excel(xl, sheet_name="rows", index=False)
        for name, table in tables.items():
            table.to_excel(xl, sheet_name=name, index=False)
    summary = {"rows": len(rows), "per_kind": dict(Counter(r["kind"] for r in rows)),
               "prop_phrases": dict(Counter(r["split"] for r in prop_rows)), "relabelled_phrases": len(relabel),
               "bundles_after": len(candidate), "taginfo_requests": world.fetch.requests}
    print(json.dumps(summary, indent=1))
    return summary


def side_tables(data: dict, entries: list[dict], candidate: pd.DataFrame, world: World, prompts: dict) -> dict:
    from .world import PROPERTY_KEYS, MAIN_KEYS

    classified = pd.read_excel(DEMAND_XLSX, sheet_name="classified")
    attr = classified[classified["class"] == "attribute"].copy()
    attr["key"] = attr["judge_tag"].astype(str).str.split(r"[=~<>]", regex=True).str[0].str.strip()
    demand = defaultdict(list)
    for r in attr.to_dict(orient="records"):
        demand[r["key"]].append((r["phrase"], int(r["prompts"])))
    rows_by_key = defaultdict(list)
    answers = {}
    for e in entries:
        for key in tag_keys(e.get("tags", "")):
            rows_by_key[key].append(e["id"])
        for p in e.get("answers", []) + row_parts(e)["new_descriptors"]:
            answers.setdefault(compare_key(p), e["id"])
    existing = defaultdict(list)
    for d, t, cp in zip(candidate["descriptors"], candidate["tags"], candidate["core/prop"]):
        if "prop" in str(cp):
            for key in tag_keys(t):
                existing[key].extend(split_items(d, "descriptors")[:1])
    props = pd.read_excel(WORLD_XLSX, sheet_name="property_keys")
    pvals = pd.read_excel(WORLD_XLSX, sheet_name="property_values")
    survey_map = data.get("survey", {})
    asked_keys = [k for k, v in sorted(demand.items(), key=lambda kv: -sum(n for _, n in kv[1]))
                  if sum(n for _, n in v) >= 3 and k not in MAIN_KEYS and str(k).lower() not in ("nan", "*", "")]
    keys = list(dict.fromkeys(list(PROPERTY_KEYS) + list(survey_map) + asked_keys))
    stats = {r["key"]: r for r in props.to_dict(orient="records")}
    survey = []
    for key in keys:
        s = stats.get(key)
        if s is None:
            ks = key_stats(world, key)
            s = {"count_all": ks.get("all", ""), "nodes": ks.get("nodes", ""), "ways": ks.get("ways", "")}
        uses = s.get("count_all")
        top = pvals[pvals["key"] == key].head(6)
        asked = sorted(demand.get(key, []), key=lambda x: -x[1])
        decision = survey_map.get(key, {}).get("decision", "")
        if rows_by_key.get(key):
            decision = "rows " + ", ".join(rows_by_key[key]) + (f"; {decision}" if decision else "")
        elif existing.get(key) and not decision:
            decision = "exists: " + ", ".join(dict.fromkeys(existing[key]))
        elif not decision:
            decision = "not proposed (no hand check)"
        survey.append({"key": key, "group": survey_map.get(key, {}).get("group", "other"), "world_uses": uses,
                       "nodes": s.get("nodes", ""), "ways": s.get("ways", ""),
                       "distinct_values": s.get("distinct_values", ""),
                       "top_values": ", ".join(f"{v} ({c:,})" for v, c in zip(top["value"], top["count"])),
                       "attribute_prompts": sum(n for _, n in asked),
                       "attribute_phrases": ", ".join(f"{p} {n}" for p, n in asked[:6]),
                       "existing_property_bundle": ", ".join(dict.fromkeys(existing.get(key, []))),
                       "import_class": world.import_class(key), "decision": decision})
    attribute_demand = []
    for r in attr.sort_values("prompts", ascending=False).to_dict(orient="records"):
        attribute_demand.append({"phrase": r["phrase"], "prompts": r["prompts"], "judge_tag": r["judge_tag"],
                                 "right_bundle": r["right_bundle"], "right_rank": r["right_rank"],
                                 "handled_by": answers.get(compare_key(r["phrase"]), "")})
    return {"survey": pd.DataFrame(survey), "attribute_demand": pd.DataFrame(attribute_demand),
            "query_needs": pd.DataFrame(data.get("query_needs", []))}


# ----- measure ------------------------------------------------------------------- #

def measure(groups: list[str] | None = None) -> dict:
    from . import retrieval
    from .gaps import ranks_of
    from .lint import rank_value

    entries = load_entries()["rows"]
    base = pd.read_excel(BASE_SHEET)
    changes = read_changes()
    gap_df = gap_candidate(base, changes)
    lint_df = apply_rows(base, changes[changes["source"].str.startswith("lint")].to_dict(orient="records"))
    props = changes[changes["source"].str.startswith(SOURCE)]
    testset = load_testset()
    tested = {compare_key(r["phrase"]) for r in testset if r["source"] != "prop"}
    _, relabel = prop_phrases(entries, gap_df, *id_fields(World(offline=True)), tested, set())
    also = gap_relabel_map(load_gap_entries()["rows"], lint_df, testset)
    for r in testset:
        if r["source"] != "prop" and norm(r["phrase"]) in relabel:
            also[(r["source"], r["phrase"])] = also.get((r["source"], r["phrase"]), []) + relabel[norm(r["phrase"])]
    CANDIDATES.mkdir(parents=True, exist_ok=True)
    gap_path = CANDIDATES / "props_gaps.xlsx"
    gap_df.to_excel(gap_path, index=False, sheet_name="SPOT_OSM-tag-bundles")
    s = retrieval.run(str(gap_path), "props_gaps", also_expected=also)
    results = {"props_gaps": {"strict": dev(s, "scores"), "relabelled": dev(s, "scores_relabelled")}}
    ref, ref_ranks = results["props_gaps"], ranks_of("props_gaps")
    todo = groups or [g for g in GROUPS if g in set(props["group"])] + ["all"]
    for g in todo:
        part = props if g == "all" else props[props["group"] == g]
        path = CANDIDATES / f"props_{g}.xlsx"
        apply_rows(gap_df, part.to_dict(orient="records")).to_excel(path, index=False,
                                                                    sheet_name="SPOT_OSM-tag-bundles")
        s = retrieval.run(str(path), f"props_{g}", also_expected=also)
        strict, rel = dev(s, "scores"), dev(s, "scores_relabelled")
        cand = ranks_of(f"props_{g}")
        new_ids = {new_id(r["id"]) for r in part.to_dict(orient="records") if r["kind"] == "new_property"}
        better = [k for k, r in cand.items() if k in ref_ranks and rank_value(r[0]) > rank_value(ref_ranks[k][0])]
        worse = [k for k, r in cand.items() if k in ref_ranks and rank_value(r[0]) < rank_value(ref_ranks[k][0])]
        to_new = sum(1 for k in worse if cand[k][1] in new_ids)
        text = describe_delta(ref["strict"], strict, (len(better), len(worse), to_new), keys=DEV_KEYS)
        rel_parts = [f"{k.split('/')[0]} hit@1 {ref['relabelled'][k]['hit@1']:.3f}->{rel[k]['hit@1']:.3f}, "
                     f"MRR {ref['relabelled'][k]['mrr']:.3f}->{rel[k]['mrr']:.3f}"
                     for k in ("user/dev", "wiki/dev", "gold/dev", "gap/dev") if k in rel and rel[k] != strict.get(k)]
        if rel_parts:
            text += "; relabelled: " + "; ".join(rel_parts)
        results[g] = {"rows": len(part), "strict": strict, "relabelled": rel, "better": len(better),
                      "worse": len(worse), "worse_to_new_bundle": to_new,
                      "better_phrases": sorted(f"{s_}:{p}" for s_, p in better)[:80],
                      "worse_phrases": sorted(f"{s_}:{p}" for s_, p in worse)[:80], "text": text}
        print(f"{g}: {len(part)} rows; {text}")
    all_text = results.get("all", {}).get("text", "")
    for n, r in changes.iterrows():
        if r["source"].startswith(SOURCE) and r["group"] in results:
            text = f"on the gap candidate, group {r['group']}: {results[r['group']]['text']}"
            if all_text and r["group"] != "all":
                text += f" | all property rows: {all_text}"
            changes.at[n, "trial_result"] = text
    write_changes(changes.to_dict(orient="records"), "", CHANGES_XLSX)
    (BUNDLES / "properties_measure.json").write_text(json.dumps(results, indent=1, ensure_ascii=False), "utf-8")
    return results


def dev(summary: dict, field: str) -> dict:
    return {k: v for k, v in summary.get(field, summary["scores"]).items() if k in DEV_KEYS}


# ----- import proposal --------------------------------------------------------------- #

def missing_alternatives(bundle, keep: set[str]) -> set[frozenset]:
    """The sets of keys missing from `keep` for each alternative of the bundle; empty set = matches today."""
    from .world import bundle_filters
    groups: dict[int, set[str]] = defaultdict(set)
    for f in bundle_filters(bundle):
        groups[f["group"]].add(f["key"])
    return {frozenset(keys - keep) for keys in groups.values()}


def import_proposal(offline: bool = False) -> dict:
    from .imports import LOCAL_2024_LIST, SCRIPT_LIST, read_keys
    from .sheet import bundles as sheet_bundles

    script, local = read_keys(SCRIPT_LIST), read_keys(LOCAL_2024_LIST)
    base = pd.read_excel(BASE_SHEET)
    changes = read_changes()
    candidate = apply_rows(base, changes.to_dict(orient="records"))
    world = World(offline=offline)
    path = CANDIDATES / "props_full.xlsx"
    CANDIDATES.mkdir(parents=True, exist_ok=True)
    candidate.to_excel(path, index=False, sheet_name="SPOT_OSM-tag-bundles")
    from .sheet import read_sheet
    bl = sheet_bundles(read_sheet(path))
    base_bl = sheet_bundles(read_sheet(BASE_SHEET))
    names = {b.id: (b.descriptors[0] if b.descriptors else b.id) for b in bl}
    kinds = {b.id: b.kind for b in bl}
    blocked, using = {}, defaultdict(set)
    for b in bl:
        alts = missing_alternatives(b, script)
        for alt in alts:
            for k in alt:
                using[k].add(b.id)
        if alts and frozenset() not in alts:
            blocked[b.id] = {a for a in alts}
    blocked_local = sum(1 for b in bl if (alts := missing_alternatives(b, local)) and frozenset() not in alts)
    blocked_base = sum(1 for b in base_bl if (alts := missing_alternatives(b, script)) and frozenset() not in alts)
    prop_rows = changes[changes["source"].str.startswith(SOURCE)]
    needed_by_rows = defaultdict(list)
    for r in prop_rows.to_dict(orient="records"):
        for part in str(r["needs_import"]).split(","):
            k = part.split("(")[0].strip()
            if k:
                needed_by_rows[k].append(r["id"])
    counts = {}
    for k in using:
        counts[k] = key_stats(world, k).get("all", 0)
    order = greedy_order(blocked, counts)
    pvals = pd.read_excel(WORLD_XLSX, sheet_name="property_values")
    rows = []
    for rank, (k, unblocked, cumulative) in enumerate(order, start=1):
        st = key_stats(world, k)
        combos = key_combinations(world, k)
        kept_share = max([c["to_fraction"] for c in combos if c["other_key"] in script] or [0.0])
        top = pvals[pvals["key"] == k]
        if len(top):
            vals = list(zip(top["value"].astype(str), top["count"]))
        else:
            vals = [(str(v["value"]), v["count"]) for v in key_values(world, k, 20)]
        vals = [(str(v), float(c)) for v, c in vals if not is_empty(c)]
        weight = sum(c for _, c in vals)
        mean_len = sum(len(v) * c for v, c in vals) / weight if weight else None
        uses = st.get("all", 0)
        size = stored_bytes(uses, k, mean_len)
        users = sorted(using[k], key=lambda i: names[i])
        rows.append({
            "rank": rank, "key": k, "class": "unclear" if k in local else "dropped", "on_2024_list": k in local,
            "unblocks": unblocked, "unblocked_cumulative": cumulative, "bundles_using": len(users),
            "property_rows": ", ".join(needed_by_rows.get(k, [])),
            "uses": uses, "nodes": st.get("nodes", 0), "ways": st.get("ways", 0), "relations": st.get("relations", 0),
            "share_with_kept_key_min": round(kept_share, 3),
            "new_rows_max": int(round(uses * (1 - kept_share))),
            "mean_value_len": round(mean_len, 1) if mean_len is not None else "",
            "stored_mb": round(size / 1e6, 1) if size is not None else "",
            "line_note": "mostly on ways: only closed ways (areas, buildings) get a row under filter.lua (create='area')"
            if st.get("ways", 0) > 0.6 * max(uses, 1) else
            "mostly on relations: only boundaries are imported as relations"
            if st.get("relations", 0) > 0.6 * max(uses, 1) else "",
            "bundles": ", ".join(f"{names[i]} ({kinds[i]})" for i in users[:12]) + (" ..." if len(users) > 12 else ""),
        })
    table = pd.DataFrame(rows)
    with pd.ExcelWriter(PROPOSAL_XLSX, engine="openpyxl") as xl:
        table.to_excel(xl, sheet_name="keys", index=False)
    summary = {"bundles_candidate": len(bl), "blocked_script_2023": len(blocked), "blocked_local_2024": blocked_local,
               "blocked_base_script_2023": blocked_base, "keys_missing": len(order),
               "keys_unblocking": sum(1 for r in rows if r["unblocks"] > 0), "taginfo_requests": world.fetch.requests}
    PROPOSAL_MD.write_text(proposal_text(table, summary, script, local), "utf-8")
    print(json.dumps(summary, indent=1))
    return summary


def proposal_text(table: pd.DataFrame, summary: dict, script: set[str], local: set[str]) -> str:
    def fmt(n) -> str:
        return f"{int(n):,}" if not is_empty(n) and n != "" else "?"

    def subtotal(part: pd.DataFrame, what: str) -> str:
        mb = part["stored_mb"].replace("", 0).astype(float).sum()
        return (f"{what} unblock {int(part['unblocks'].sum())} bundles for about {mb:,.0f} MB and at most "
                f"{int(part['new_rows_max'].sum()):,} new rows")

    top = table[(table["unblocks"] > 0) | (table["property_rows"] != "")].copy()
    top["stored_mb"] = top["stored_mb"].replace("", 0).astype(float)
    lines = [
        "# Import proposal: keys to add to SPOT's database import",
        "",
        "Proposal only: nothing in the import, the query API or the database was changed. Written by",
        "`python -m bundle_lab.properties import-proposal` from the candidate sheet (base + every row of",
        "`changes.xlsx`), the import's key lists and taginfo (planet-wide counts).",
        "",
        "## What the import keeps today",
        "",
        f"- The documented import (SPOT-osm2pgsql-docker, `filter.lua` + `allowed_tags.txt`) keeps {len(script)} keys:",
        "  a feature is imported only when it has one of them, and only those keys are stored in `tags`.",
        "  So a property key that is not on the list is never in the database, even on imported features.",
        f"- A longer list of {len(local)} keys (Sep 2024, a local scratch folder, provenance unknown) is a superset.",
        "  Which list the live import uses is open: the team has to say, or supply a query endpoint for",
        "  `python -m bundle_lab.imports probe --url ...`.",
        f"- Bundles of the candidate sheet that can never match: {summary['blocked_script_2023']} of "
        f"{summary['bundles_candidate']} under the documented list ({summary['blocked_base_script_2023']} on the "
        f"base sheet), {summary['blocked_local_2024']} under the 2024 list.",
        "- `filter.lua` builds every way as an area (`create = 'area'`): unclosed ways (most roads, paths,",
        "  rivers, railways) get no row under osm2pgsql 1.x, and the second `process_relation` replaces the",
        "  first, so only administrative boundaries are imported as relations. Keys mostly used on ways",
        "  (note `ways` below) help on closed ways (buildings, areas: building:levels, roof:colour) as soon",
        "  as they are added; on roads (maxspeed, oneway, lit, surface, width, bicycle) only once unclosed",
        "  ways are imported as lines; the same holds for the existing lanes and road bundles. Keys mostly on",
        "  relations (note `relations`: type, restriction, route) need relations imported as well.",
        "",
        "## Keys to add, ranked",
        "",
        "Order: greedily by the bundles each key unblocks once the keys above it are added (a bundle is",
        "blocked when none of its alternatives uses kept keys only), then by taginfo uses. `rows` are the",
        "property rows of session 6 that need the key. New rows: an upper bound, objects with the key that",
        "carry no single kept key of taginfo's top combinations. Size: uses x (key + mean value length +",
        "8 bytes of jsonb entry headers), mean value length from taginfo's top values, planet-wide.",
        "",
        "| # | key | class | unblocks (cum.) | bundles using | rows | uses | ways % | with a kept key >= "
        "| new rows <= | size MB | note |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in top.to_dict(orient="records"):
        ways = f"{100 * r['ways'] / r['uses']:.0f}" if r["uses"] else "?"
        lines.append(f"| {r['rank']} | `{r['key']}` | {r['class']} | {r['unblocks']} ({r['unblocked_cumulative']}) | "
                     f"{r['bundles_using']} | {r['property_rows']} | {fmt(r['uses'])} | {ways} | "
                     f"{r['share_with_kept_key_min']:.0%} | {fmt(r['new_rows_max'])} | {r['stored_mb']} | "
                     f"{r['line_note'].split(':')[0].replace('mostly on ', '')} |")
    rest = table[~table.index.isin(top.index)]
    lines += [
        "",
        f"The other {len(rest)} keys the candidate sheet uses unblock no bundle on their own (they sit in",
        "alternatives that also need another missing key, or in bundles that match through a kept key);",
        "they are listed in `import_proposal.xlsx`.",
        "",
        "## Totals for the keys above",
        "",
        f"- Keys: {len(top)}; bundles unblocked: {int(top['unblocks'].sum())} of {summary['blocked_script_2023']}.",
        f"- Stored tags: about {top['stored_mb'].sum():,.0f} MB planet-wide "
        "(jsonb, before indexes and TOAST compression).",
        f"- New rows: at most {int(top['new_rows_max'].sum()):,} planet-wide (an upper bound; most objects with a "
        "property key carry a kept key such as name, amenity, shop, building or highway).",
        "- The first keys are cheap and unblock the most: " + subtotal(top.head(15), "the first 15 keys") + ".",
        "- The keys the property rows need: " + subtotal(top[top["property_rows"] != ""], "these keys") + ".",
        "- The largest by size: " + ", ".join(f"`{r['key']}` {r['stored_mb']:,.0f} MB" for r in
                                              top.sort_values("stored_mb", ascending=False).head(5)
                                              .to_dict(orient="records")) + ".",
        "",
        "## How to apply (for the team)",
        "",
        "1. Append the accepted keys to `allowed_tags.txt` (one per line) of the import's repository.",
        "2. For the line keys: import unclosed ways as lines (`create = 'line'` when the way is not closed)",
        "   and keep the first `process_relation` (multipolygons) next to the boundaries.",
        "3. Re-run the import on a copy of the database, compare row counts and table sizes with the",
        "   figures above, then run `python -m bundle_lab.imports probe --url <query API>` for the keys.",
        "4. Only then accept the change rows that list the key in `needs_import`.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    r = sub.add_parser("report")
    r.add_argument("--offline", action="store_true", help="taginfo from the cache only")
    m = sub.add_parser("measure")
    m.add_argument("--group", nargs="*")
    p = sub.add_parser("import-proposal")
    p.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    if args.action == "report":
        report(offline=args.offline)
    elif args.action == "measure":
        measure(groups=args.group)
    else:
        import_proposal(offline=args.offline)


if __name__ == "__main__":
    main()
