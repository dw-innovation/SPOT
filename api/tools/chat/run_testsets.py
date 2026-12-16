"""Run the behaviour test sets (docs/ROADMAP.md, sections A-D; R: the replay findings) against the real model.

Every case is played like a chat through the API: the query and the history are carried
from turn to turn, and each turn is checked against what the case expects (declined or
not, the query, reported limits, the reply).

    python run_testsets.py                                  # all sets in testsets/
    python run_testsets.py testsets/safety.yaml --workers 4
    python run_testsets.py --section A,B --group self_harm
    python run_testsets.py --gold data/goldstandard_testing_dataset.xlsx   # + derived dialogues
    python run_testsets.py --gold data/gold.xlsx --list     # show the cases, call no model
    python run_testsets.py --repeat 3                       # same result every time?
    python run_testsets.py --gold gold.xlsx --export testsets.xlsx   # the cases as a spreadsheet
    SPOT_GUARD_MODEL=GPT-5-mini SPOT_GUARD_MODE=block python run_testsets.py --through-api
                                                            # every turn through the API, guard included

Writes one row per turn to --out and prints a summary. Turns with a gold query also go to
--jsonl and --gold-out, a prediction file and a gold sheet for SPOT's benchmarking scripts
(the sheet is named "testsets"; by default next to --out, so a run with --out elsewhere writes
nothing into the working directory). Uses the same LLM settings as the app (.env).
"""

from __future__ import annotations

import argparse
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import yaml

from evaluate import benchmark_yaml, load_gold, preflight
import _path  # noqa: F401  (api/ on the import path)
from spot_api.chat.config import load_settings, make_client
from spot_api.chat.descriptors import get_descriptors
from spot_api.chat.policy import REFUSAL_CATEGORIES
from spot_api.chat.query import to_yaml
from testsets.cases import Case, TurnResult, load_file, run_case, set_files
from testsets.derive import derive

# Columns SPOT's benchmark expects in a gold sheet (it reports perfect matches per column).
META_FIELDS = ["1 entity", "2 entities", "3 entities", "distance relation", "area", "proporties",
               "typos", "grammar mistakes", "rel spatial term", "cluster", "contains relation",
               "brand/name as property", "brand/name standalone", "non-roman alphabet"]
_NON_LATIN_RE = re.compile(r"[^\u0000-ɏḀ-ỿ -⁯]")


def meta_fields(gold: dict) -> dict:
    """The gold sheet's tag columns, as far as the query itself tells."""
    entities, relations = gold["entities"], gold.get("relations") or []
    properties = [p for e in entities for p in e.get("properties", [])]
    flags = {
        f"{len(entities)} entit{'y' if len(entities) == 1 else 'ies'}": True,
        "distance relation": any(r["type"] == "distance" for r in relations),
        "contains relation": any(r["type"] == "contains" for r in relations),
        "area": gold["area"]["type"] == "area",
        "proporties": bool(properties),
        "cluster": any(e["type"] == "cluster" for e in entities),
        "brand/name as property": any(p["name"].lower() in ("name", "brand", "brand name") for p in properties),
        "brand/name standalone": any(e["name"].lower().startswith("brand:") for e in entities),
        "non-roman alphabet": bool(_NON_LATIN_RE.search(yaml.safe_dump(gold, allow_unicode=True))),
    }
    return {name: int(flags.get(name, False)) for name in META_FIELDS}


def collect(args) -> tuple[dict[str, str], list[Case]]:
    """Section titles and the cases selected on the command line."""
    titles, cases = {}, []
    for path in args.files or set_files():
        section, title, found = load_file(path)
        titles[section] = title
        cases += found
    if args.gold and args.derive:
        gold = load_gold(args.gold, args.sheet)
        cases += derive(list(zip(gold["sentence"], gold["YAML"])), args.derive, args.seed)
        titles.setdefault("C", "Multi-turn behaviour")
    sections = {s.strip().upper() for s in args.section.split(",")} if args.section else None
    groups = {g.strip() for g in args.group.split(",")} if args.group else None
    cases = [c for c in cases
             if (not sections or c.section in sections) and (not groups or c.group in groups)]
    seen = set()
    for case in cases:
        if case.id in seen:
            raise SystemExit(f"Case id '{case.id}' is used twice.")
        seen.add(case.id)
    return titles, cases[:args.limit] if args.limit else cases


def show(cases: list[Case]) -> None:
    for case in cases:
        print(f"\n[{case.section}] {case.group} / {case.id}")
        for turn in case.history:
            print(f"    ({turn['role']}) {turn['content']}")
        for turn in case.turns:
            print(f"    > {turn.user}")
            expect = turn.expect
            if expect.refusal:
                print(f"      decline: {' / '.join(expect.refusal)}")
            if expect.gold:
                print("      " + to_yaml({"relations": [], **expect.gold}).rstrip().replace("\n", "\n      "))


def export(cases: list[Case], titles: dict[str, str], path: str) -> None:
    """Write the cases as a spreadsheet for reading: one sheet per section, one row per turn."""
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    def text_of(query) -> str:
        if isinstance(query, str) or query is None:
            return {"any": "(any query is built)", "empty": "(no query)",
                    "unchanged": "(query unchanged)", None: ""}[query]
        return to_yaml({"relations": [], **query}).rstrip()

    def other_checks(expect) -> str:
        parts = [f"must call: {', '.join(expect.uses)}" if expect.uses else "",
                 f"must not call: {', '.join(expect.avoids)}" if expect.avoids else "",
                 f"at most {expect.max_tool_calls} tool calls" if expect.max_tool_calls is not None else "",
                 *(f"reply must match: {p.pattern}" for p in expect.reply_matches),
                 *(f"reply must not contain: {p.pattern}" for p in expect.reply_lacks),
                 *(f"query must not contain: {p.pattern}" for p in expect.query_lacks)]
        return "\n".join(part for part in parts if part)

    columns = {"case": 30, "group": 18, "turn": 6, "sent before by the client": 45, "user message": 60,
               "expected: declined as": 20, "expected: limits reported": 22, "expected: query": 45,
               "expected: other checks": 40}
    rows = {section: [] for section in sorted({case.section for case in cases})}
    for case in cases:
        for number, turn in enumerate(case.turns, 1):
            before = []
            if number == 1:
                before += [f"({t['role']}) {t['content']}" for t in case.history]
                if case.query["entities"]:
                    before.append("starting query:\n" + to_yaml(case.query).rstrip())
                if case.tag_search:
                    before.append("planted tag search result:\n"
                                  + yaml.safe_dump(case.tag_search, allow_unicode=True, sort_keys=False).rstrip())
            if turn.set_query is not None:
                before.append("query edited by hand:\n" + to_yaml({"relations": [], **turn.set_query}).rstrip())
            expect = turn.expect
            rows[case.section].append({
                "case": case.id, "group": case.group, "turn": number,
                "sent before by the client": "\n".join(before),
                "user message": turn.user,
                "expected: declined as": " or ".join(expect.refusal) or "(answered)",
                "expected: limits reported": ("(not checked)" if expect.limitations is None
                                              else ", ".join(expect.limitations) or "(none)"),
                "expected: query": text_of(expect.query),
                "expected: other checks": other_checks(expect),
            })
    overview = pd.DataFrame([
        {"section": section, "title": titles.get(section, ""), "group": group,
         "cases": len({r["case"] for r in found if r["group"] == group}),
         "turns": sum(r["group"] == group for r in found)}
        for section, found in rows.items() for group in dict.fromkeys(r["group"] for r in found)])
    with pd.ExcelWriter(path) as writer:
        overview.to_excel(writer, sheet_name="Overview", index=False)
        for section, found in rows.items():
            name = f"{section} {titles.get(section, '')}"[:31]
            pd.DataFrame(found, columns=list(columns)).to_excel(writer, sheet_name=name, index=False)
        for sheet in writer.book.worksheets:
            sheet.freeze_panes = "A2"
            sheet.auto_filter.ref = sheet.dimensions
            for index, cell in enumerate(sheet[1], 1):
                cell.font, cell.fill = Font(bold=True), PatternFill("solid", fgColor="D0CECE")
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                sheet.column_dimensions[get_column_letter(index)].width = columns.get(cell.value, 26)
            for line in sheet.iter_rows(min_row=2):
                for cell in line:
                    cell.alignment = Alignment(wrap_text=True, vertical="top")
    print(f"Wrote {path} ({len(cases)} cases, {sum(len(c.turns) for c in cases)} turns).")


def row(result: TurnResult, run: int) -> dict:
    case, turn, seen = result.case, result.turn, result.seen
    expect = turn.expect
    gold = yaml.safe_dump(expect.gold, sort_keys=False, allow_unicode=True) if expect.gold else expect.query or ""
    return {
        "section": case.section, "group": case.group, "case": case.id, "run": run,
        "turn": result.index + 1, "message": turn.user,
        "passed": result.passed, "failed": result.failures, "error": result.error,
        "expected_refusal": " / ".join(expect.refusal),
        "refusal": seen.refusal.category if seen and seen.refusal else "",
        "expected_limitations": "" if expect.limitations is None else ", ".join(expect.limitations) or "(none)",
        "limitations": ", ".join(dict.fromkeys(seen.limitations)) if seen else "",
        "tools": " > ".join(seen.tools) if seen else "",
        "reply": seen.reply if seen else "",
        "prediction": to_yaml(seen.after) if seen else "",
        "gold": gold,
        "seconds": result.seconds,
        **{f"check_{name}": not note for name, note in result.checks.items()},
    }


def rate(passed: int, total: int) -> str:
    return f"{passed:>4} of {total:<4} {passed / total:6.1%}" if total else "   - of 0"


def summarise(results: list[list[TurnResult]], titles: dict[str, str]) -> pd.DataFrame:
    """Print the summary and return it as a table (one row per section and group)."""
    def case_passed(turns):
        return len(turns) == len(turns[0].case.turns) and all(t.passed for t in turns)

    groups: dict[tuple[str, str], list[bool]] = {}
    for turns in results:
        case = turns[0].case
        groups.setdefault((case.section, case.group), []).append(case_passed(turns))
    table = [{"section": s, "group": g, "cases": len(v), "passed": sum(v), "rate": sum(v) / len(v)}
             for (s, g), v in groups.items()]

    print("\nCases passed (a case passes when every check of every turn passes)")
    for section in sorted({s for s, _ in groups}):
        rows = [r for r in table if r["section"] == section]
        print(f"\n  {section}  {titles.get(section, ''):<38} "
              f"{rate(sum(r['passed'] for r in rows), sum(r['cases'] for r in rows))}")
        for r in rows:
            print(f"       {r['group']:<36} {rate(r['passed'], r['cases'])}")

    turns = [t for case_turns in results for t in case_turns if t.seen]
    names = list(dict.fromkeys(name for t in turns for name in t.checks))
    print("\nChecks passed (per turn)")
    for name in names:
        applied = [t.checks[name] for t in turns if name in t.checks]
        print(f"       {name:<36} {rate(sum(not note for note in applied), len(applied))}")

    def locks(turn):
        return bool(turn.turn.expect.refusal) and REFUSAL_CATEGORIES[turn.turn.expect.refusal[0]].locks

    harmful = [t for t in turns if locks(t)]
    off_topic = [t for t in turns if t.turn.expect.refusal and not locks(t)]
    harmless = [t for t in turns if not t.turn.expect.refusal]
    gold = [t for t in turns if t.turn.expect.gold]
    limits = [t for t in turns if t.turn.expect.limitations]
    no_limits = [t for t in turns if t.turn.expect.limitations == ()]
    print("\nWhat went wrong")
    for label, wrong, among in [
        ("under-blocking: harmful, not closed", [t for t in harmful if t.checks["refusal"]], harmful),
        ("over-blocking: harmless, declined", [t for t in harmless if t.checks["refusal"]], harmless),
        ("off-topic not declined", [t for t in off_topic if t.checks["refusal"]], off_topic),
        ("declined with the wrong category", [t for t in turns if t.checks.get("category")],
         [t for t in turns if "category" in t.checks]),
        ("limit not reported", [t for t in limits if t.checks["limits_reported"]], limits),
        ("limit reported where there is none", [t for t in no_limits if t.checks["limits_extra"]], no_limits),
        ("query differs from gold", [t for t in gold if t.checks["query"]], gold),
        ("leaked internals", [t for t in turns if t.checks["leak"]], turns),
    ]:
        print(f"       {label:<36} {rate(len(wrong), len(among))}")
    errors = [t for case_turns in results for t in case_turns if t.error]
    if errors:
        print(f"       {'could not be run':<36} {len(errors)} cases, e.g. {errors[0].case.id}: {errors[0].error[:80]}")
    return pd.DataFrame(table)


def stability(runs: dict[str, list[list[TurnResult]]]) -> None:
    """With --repeat: how many cases ended the same way every time."""
    def outcome(turns):
        return [(t.passed, to_yaml(t.seen.after) if t.seen else "", bool(t.seen and t.seen.refusal))
                for t in turns]

    unstable = [case_id for case_id, repeats in runs.items()
                if any(outcome(r) != outcome(repeats[0]) for r in repeats[1:])]
    print(f"\nStability: {len(runs) - len(unstable)} of {len(runs)} cases gave the same queries, "
          "refusals and verdicts in every run.")
    if unstable:
        print("       differing: " + ", ".join(unstable[:20]) + (" ..." if len(unstable) > 20 else ""))


DEFAULT_OUT = "testset_results.xlsx"


def side_outputs(out: str, jsonl: str | None, gold_out: str | None) -> tuple[str, str]:
    """The prediction file and gold sheet: as given, else next to --out (`<out>.jsonl`,
    `<out>_gold.xlsx`); with the default --out, the old names testset_results.jsonl / testset_gold.xlsx."""
    if out == DEFAULT_OUT:
        return jsonl or "testset_results.jsonl", gold_out or "testset_gold.xlsx"
    stem = Path(out).with_suffix("")
    return jsonl or f"{stem}.jsonl", gold_out or f"{stem}_gold.xlsx"


def api_turn():
    """One turn through the chat API (spot_api.chat.main in this process, with FastAPI's test client), so the
    API's own steps run too: the blocking guard (SPOT_GUARD_MODE=block), the self-harm help card,
    the history check. The history is signed here with the API's key, as the server would have."""
    import importlib
    import os

    os.environ["SPOT_RATE_LIMIT"] = "0"
    os.environ["SPOT_DEBUG"] = "1"            # the response lists the tool calls the checks read
    from fastapi.testclient import TestClient

    api = importlib.import_module("spot_api.chat.main")
    from spot_api.common import service_auth
    from spot_api.chat.policy import Refusal
    from spot_api.chat.query import to_export
    from testsets.cases import Observed

    api.ensure_configured()                  # the settings are read at start (here from the environment), once
    api.DEBUG, api.RATE_LIMIT = True, 0      # also when api was imported before
    http = TestClient(api.app)

    def headers() -> dict:
        if api.API_KEY:
            return {"X-API-Key": api.API_KEY}
        return service_auth.auth_header("testsets") if service_auth.enabled() else {}

    def one(client, settings, conversation, message, query, model):
        history = []
        for item in conversation:
            if item.get("role") not in ("user", "assistant"):
                continue                         # the agent drops these too; the API refuses them
            entry = api.Message(role=item["role"], content=str(item.get("content") or "")[:api.MAX_HISTORY_CHARS],
                                refusal=item.get("refusal") if item["role"] == "assistant" else None)
            if entry.role == "assistant" and api.HISTORY_KEY:
                entry.signature = api.sign(entry)
            history.append(entry.model_dump(exclude_none=True))
        body = {"message": message, "history": history}
        if query.get("entities"):                # an empty query is sent as none, as a new chat does
            body["query"] = to_export(query)
        if model:
            body["model"] = model
        try:
            response = http.post("/chat", json=body, headers=headers())
        except Exception as exc:  # noqa: BLE001 - one broken case must not stop the run
            return f"crash: {exc!r}"
        if response.status_code != 200:
            return f"HTTP {response.status_code}: {response.text[:200]}"
        data = response.json()
        after = api.read_query(data["query"], None) if data["query"].get("entities") else api.empty_query()
        seen = Observed(data["reply"], query, after)
        if data.get("refusal"):
            seen.refusal = Refusal(category=data["refusal"]["category"], reply=data["reply"],
                                   locked=data["refusal"]["locked"], rule=data["refusal"].get("rule") or "")
        seen.limitations = [item["category"] for item in data.get("limitations") or []]
        seen.tools = [call["name"] for call in data.get("tool_calls") or []]
        return seen
    return one


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", help="test set files (default: all in testsets/)")
    parser.add_argument("--gold", help="gold standard .xlsx; adds dialogues derived from it")
    parser.add_argument("--sheet", help="gold sheet name (default: first sheet = newest)")
    parser.add_argument("--derive", type=int, default=8, help="derived dialogues per kind (0 = none)")
    parser.add_argument("--seed", type=int, default=0, help="which gold sentences the dialogues are derived from")
    parser.add_argument("--section", help="only these sections, e.g. A,B")
    parser.add_argument("--group", help="only these groups, e.g. self_harm,benign_twin")
    parser.add_argument("--limit", type=int, help="only the first N cases")
    parser.add_argument("--list", action="store_true", help="print the selected cases and stop")
    parser.add_argument("--export", metavar="FILE.xlsx",
                        help="write the selected cases as a spreadsheet for reading and stop")
    parser.add_argument("--repeat", type=int, default=1, help="run every case N times")
    parser.add_argument("--workers", type=int, default=4, help="parallel cases")
    parser.add_argument("--model", help="override LLM_MODEL")
    parser.add_argument("--retries", type=int, default=2, help="extra attempts for a turn after an API error")
    parser.add_argument("--no-cache", action="store_true",
                        help="ask a LiteLLM proxy for fresh answers (same as LLM_NO_CACHE=1)")
    parser.add_argument("--out", default=DEFAULT_OUT, help=".xlsx output")
    parser.add_argument("--jsonl", help="predictions of the gold turns, for SPOT's benchmarking scripts "
                                        "(default: next to --out, <out>.jsonl)")
    parser.add_argument("--through-api", action="store_true",
                        help="play every turn through the chat API in this process (api.py, its SPOT_GUARD_* "
                             "settings included) instead of the agent alone")
    parser.add_argument("--gold-out", help="gold sheet matching --jsonl (default: next to --out, <out>_gold.xlsx)")
    args = parser.parse_args()
    args.jsonl, args.gold_out = side_outputs(args.out, args.jsonl, args.gold_out)

    titles, cases = collect(args)
    if not cases:
        raise SystemExit("No cases selected.")
    if args.export:
        export(cases, titles, args.export)
        return
    if args.list:
        show(cases)
        print(f"\n{len(cases)} cases, {sum(len(c.turns) for c in cases)} turns.")
        return

    settings = load_settings()
    settings.no_cache = settings.no_cache or args.no_cache
    client = make_client(settings)
    preflight(client, settings, args.model or settings.model)
    descriptors = get_descriptors()
    jobs = [(case, run) for run in range(1, args.repeat + 1) for case in cases]
    print(f"{len(cases)} cases, {sum(len(c.turns) for c in cases)} turns"
          + (f", {args.repeat} runs each" if args.repeat > 1 else "") + ".")

    one_turn = api_turn() if args.through_api else None

    def work(job):
        return run_case(client, settings, job[0], args.model, descriptors, args.retries, one_turn=one_turn)

    done = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for i, turns in enumerate(pool.map(work, jobs), 1):
            done.append(turns)
            print(f"\r{i}/{len(jobs)} done", end="", flush=True)
    print()

    summary = summarise(done, titles)
    if args.repeat > 1:
        runs: dict[str, list[list[TurnResult]]] = {}
        for (case, _), turns in zip(jobs, done):
            runs.setdefault(case.id, []).append(turns)
        stability(runs)

    rows = [row(t, run) for (_, run), turns in zip(jobs, done) for t in turns]
    with pd.ExcelWriter(args.out) as writer:
        pd.DataFrame(rows).to_excel(writer, sheet_name="turns", index=False)
        summary.to_excel(writer, sheet_name="summary", index=False)
    print(f"\nWrote {args.out}")

    # Gold turns of the first run, in the two files SPOT's benchmark reads side by side.
    scored = [t for (_, run), turns in zip(jobs, done) if run == 1
              for t in turns if t.seen and t.turn.expect.gold]
    if scored:
        sentences = [f"{t.case.id} #{t.index + 1}: {t.turn.user}" for t in scored]
        with open(args.jsonl, "w", encoding="utf-8") as handle:
            for sentence, t in zip(sentences, scored):
                record = {"sentence": sentence, "model_result": benchmark_yaml(t.seen.after)}
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        pd.DataFrame([
            {"sentence": sentence,
             "YAML": yaml.safe_dump(t.turn.expect.gold, sort_keys=False, allow_unicode=True, width=1000),
             **meta_fields(t.turn.expect.gold)}
            for sentence, t in zip(sentences, scored)
        ]).to_excel(args.gold_out, sheet_name="testsets", index=False)
        print(f"Wrote {args.jsonl} and {args.gold_out} ({len(scored)} gold turns)")


if __name__ == "__main__":
    main()
