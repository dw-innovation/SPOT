"""python -m e2e run | report | real | geocode | diff | gold   (from the kid2-spot-benchmark checkout, with the stack up)

    python -m e2e run --path oneshot|chat|both --set quick --db osm_full --runs 3
    python -m e2e report <run folder> [--vs <run folder>] [--categories] [--json]
    python -m e2e conversations --runs 3 --split dev --name X   # the conversation suite (e2e/conversations.py)
    python -m e2e real-conversations prepare|run|measure|labelled   # logged conversations (e2e/realconv.py)
    python -m e2e real --sample 300              # logged prompts, privately: failure rates and latency
    python -m e2e geocode "Bonn" "Skopje"        # or --set NAME, or --from-run <run folder>
    python -m e2e diff <run A> <run B>
    python -m e2e gold build                     # gold IMRs, reference SQL, gold ids, the sets
    python -m e2e gold check --db osm_full       # validate, re-check sampled ids, the query API's view
    python -m e2e schema                         # every copy of the IMR schema and the length vectors equals the query API's

A run writes $LODESTAR_WORK/e2e/runs/<run id>/rows.jsonl (one row per case and run: every hop's
input, output, status, error and time, under one request id), meta.json (settings, the stack's
database and models, the commit of every checkout) and node.log (the frontend code's stderr).
The gold set's source is e2e/gold/cases.jsonl (see e2e/gold.py).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import cases as case_sets
from . import conversations
from . import persona, realconv
from . import gold
from . import speed
from . import real
from . import schema as imr_schema
from . import score
from .compare import diff_runs
from .config import REPO_DIR, Settings, load_settings
from .frontend import BridgeError, FrontendBridge
from .geocode import GeocodeCache, record
from .hops import LiveHops
from .runner import PATHS, run_cases

CONTAINERS = {"osmquery": "spot-lodestar-osmquery", "nlp": "spot-lodestar-nlp", "chat": "spot-lodestar-chat"}
ENV_KEYS = {"osmquery": ("DATABASE_NAME", "TIMEOUT", "AUTH_ENABLED"),
            "nlp": ("LLMHUB_MODEL", "LLMHUB_NO_CACHE", "PROMPT_FILE"),
            "chat": ("LLM_MODEL", "LLM_NO_CACHE", "SPOT_RATE_LIMIT", "LLM_TURN_TIMEOUT")}
REPOSITORIES = ("kid2-spot-benchmark", "kid2-spot-central-nlp-api", "kid2-spot-osm-query-api",
                "kid2-spot-osm-tag-search-api", "kid2-spot-frontend", "SPOT-osm2pgsql-docker")


def stack_env() -> dict:
    """The settings the running containers were started with (only the keys above)."""
    info = {}
    for service, name in CONTAINERS.items():
        try:
            out = subprocess.run(["docker", "inspect", "-f", "{{json .Config.Env}}", name],
                                 capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if out.returncode != 0:
            continue
        env = dict(item.split("=", 1) for item in json.loads(out.stdout) if "=" in item)
        info[service] = {key: env.get(key) for key in ENV_KEYS[service]}
    return info


def commits(settings: Settings) -> dict:
    heads = {}
    folders = {name: settings.root / name for name in REPOSITORIES}
    folders["kid2-spot-benchmark"] = REPO_DIR
    folders["Spot-Chatbot"] = settings.work.parent.parent
    for name, folder in folders.items():
        head = subprocess.run(["git", "-C", str(folder), "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True)
        if head.returncode != 0:
            continue
        dirty = subprocess.run(["git", "-C", str(folder), "status", "--porcelain", "--untracked-files=no"],
                               capture_output=True, text=True).stdout.strip()
        heads[name] = head.stdout.strip() + (" (modified)" if dirty else "")
    return heads


def resolve_cases(args) -> tuple[str, list]:
    if args.cases:
        path = Path(args.cases)
        name = path.stem
    else:
        path = case_sets.set_path(args.set)
        name = args.set
        if not path.exists():
            raise SystemExit(f"no case set '{args.set}' (have: {', '.join(case_sets.available_sets())})")
    cases = case_sets.load_cases(path)
    if args.case:
        wanted = set(args.case)
        cases = [c for c in cases if c.id in wanted]
    if args.limit:
        cases = cases[: args.limit]
    return name, cases


def cmd_run(args, settings: Settings) -> int:
    set_name, cases = resolve_cases(args)
    paths = PATHS if args.path == "both" else (args.path,)
    env = stack_env()
    db = (env.get("osmquery") or {}).get("DATABASE_NAME")
    if db is None:
        raise SystemExit("the query API container is not running: start the stack with e2e/stack.sh up")
    if args.db and args.db != db:
        raise SystemExit(f"the query API reads {db}, not {args.db}: restart it with "
                         f"LODESTAR_DB={args.db} e2e/stack.sh up")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    run_id = args.name or f"{stamp}-{args.path}-{set_name}-{db}"
    folder = Path(args.out) if args.out else settings.runs_dir / run_id
    folder.mkdir(parents=True, exist_ok=True)
    rows = folder / "rows.jsonl"
    if rows.exists():
        raise SystemExit(f"{rows} exists already; pick another --name")
    meta = {"run_id": run_id, "set": set_name, "paths": list(paths), "runs": args.runs, "db": db,
            "cases": [c.id for c in cases], "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "stack": env, "commits": commits(settings),
            "settings": {"hop_timeout": settings.hop_timeout, "nlp_model": settings.nlp_model,
                         "node": settings.node, "node_image": settings.node_image,
                         "geocode_cache": str(settings.geocode_dir)}}
    geocoder = GeocodeCache(settings.geocode_dir)
    bridge = None
    if "chat" in paths:
        bridge = FrontendBridge(settings, log_file=folder / "node.log")
        try:
            meta["frontend_code"] = bridge.start()
        except BridgeError as error:
            raise SystemExit(f"the frontend code could not start: {error}")
    hops = LiveHops(settings, bridge, geocoder)
    totals = {}
    clock = time.monotonic()
    try:
        for path in paths:
            totals[path] = run_cases(cases, path, hops, rows, runs=args.runs,
                                     extra={"run_id": run_id, "set": set_name, "db": db})
    finally:
        if bridge:
            bridge.close()
        meta["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        meta["seconds"] = round(time.monotonic() - clock, 1)
        meta["totals"] = totals
        (folder / "meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False))
    for path, total in totals.items():
        print(f"{path}: {total['rows']} rows, {total['ok']} ok, {total['failed']} failed, "
              f"{total['harness_error']} harness errors")
    print(f"written to {folder}")
    misses = missing_areas(rows)
    if misses:
        print(f"HARNESS ERRORS: {len(misses)} area names are not in the geocode cache: "
              f"{', '.join(repr(m) for m in misses)}\n  record them: python -m e2e geocode --from-run {folder}",
              file=sys.stderr)
    return 2 if any(t["harness_error"] for t in totals.values()) else 0


def missing_areas(rows: Path) -> list[str]:
    names = []
    for line in rows.read_text(encoding="utf-8").splitlines():
        for hop in json.loads(line)["hops"]:
            if hop["hop"] == "geocode" and hop.get("harness_error"):
                # the name the cache missed (one of several areas, CAP-c3), else the area's name
                missed = re.search(r"area '(.+?)' is not in the geocode cache", hop.get("error") or "")
                names.append(missed.group(1) if missed else (hop["input"].get("area") or {}).get("value") or "")
    return list(dict.fromkeys(n for n in names if n))


def cmd_geocode(args, settings: Settings) -> int:
    names = list(args.names)
    if args.set:
        names += case_sets.area_names(case_sets.load_cases(case_sets.set_path(args.set)))
    if args.from_run:
        folder = Path(args.from_run)
        names += missing_areas(folder / "rows.jsonl" if folder.is_dir() else folder)
    if not names:
        print("no names to record")
        return 0
    outcome = record(GeocodeCache(settings.geocode_dir), names, refresh=args.refresh)
    failed = {n: o for n, o in outcome.items() if o.startswith("error")}
    print(f"{len(outcome)} names: {sum(o == 'cached' for o in outcome.values())} cached already, "
          f"{sum(o == 'recorded' for o in outcome.values())} recorded, {len(failed)} failed")
    return 1 if failed else 0


def tag_index_path(settings: Settings) -> Path:
    import os
    default = settings.root / "kid2-spot-osm-tag-search-api" / "datasets" / "imr-tag-search-indices.jsonl"
    return Path(os.getenv("LODESTAR_TAG_INDEX", default))


def colours_path(settings: Settings) -> Path:
    return settings.root / "kid2-spot-osm-tag-search-api" / "datasets" / "colour_bundles.csv"


def run_folder(text: str, settings: Settings) -> Path:
    """A run folder, a rows.jsonl, or a run id under $LODESTAR_WORK/e2e/runs/."""
    path = Path(text)
    if path.exists():
        return path
    if (settings.runs_dir / text).exists():
        return settings.runs_dir / text
    raise SystemExit(f"no run at {text} (nor {settings.runs_dir / text})")


def cmd_report(args, settings: Settings) -> int:
    return score.report_command(run_folder(args.run, settings),
                                run_folder(args.vs, settings) if args.vs else None,
                                settings, tag_index_path(settings), as_json=args.json, categories=args.categories)


def cmd_real(args, settings: Settings) -> int:
    def make_hops(folder: Path):
        env = stack_env()
        db = (env.get("osmquery") or {}).get("DATABASE_NAME")
        if db is None:
            raise SystemExit("the query API container is not running: start the stack with e2e/stack.sh up")
        bridge = None
        meta = {"db": db, "stack": env, "commits": commits(settings)}
        paths = PATHS if args.path == "both" else (args.path,)
        if "chat" in paths:
            bridge = FrontendBridge(settings, log_file=folder / "node.log")
            try:
                meta["frontend_code"] = bridge.start()
            except BridgeError as error:
                raise SystemExit(f"the frontend code could not start: {error}")
        return LiveHops(settings, bridge, GeocodeCache(settings.geocode_dir)), (bridge.close if bridge else (lambda: None)), meta

    return real.real_command(args, settings, make_hops)


def cmd_gold(args, settings: Settings) -> int:
    if args.action == "build":
        return gold.build(settings, tag_index_path(settings), colours_path(settings), only=args.case,
                          databases=tuple(args.db or gold.DATABASES))
    out = Path(args.out) if args.out else settings.work / "e2e" / "gold" / f"check.{args.db[0] if args.db else 'osm_full'}.jsonl"
    return gold.check(settings, tag_index_path(settings), colours_path(settings),
                      (args.db or ["osm_full"])[0], out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m e2e", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run a case set through the stack")
    run.add_argument("--path", choices=["oneshot", "chat", "both"], default="both")
    group = run.add_mutually_exclusive_group(required=True)
    group.add_argument("--set", help="a set in e2e/cases/ (" + ", ".join(case_sets.available_sets()) + ")")
    group.add_argument("--cases", help="a JSONL file of cases")
    run.add_argument("--db", choices=["osm_prod", "osm_full"],
                     help="fail unless the query API reads this database")
    run.add_argument("--runs", type=int, default=1)
    run.add_argument("--case", action="append", help="only this case id (repeatable)")
    run.add_argument("--limit", type=int, help="only the first N cases")
    run.add_argument("--name", help="run id (default: time, path, set, database)")
    run.add_argument("--out", help="output folder (default: $LODESTAR_WORK/e2e/runs/<run id>)")

    report = sub.add_parser("report", help="score a run against the gold set")
    report.add_argument("run", help="run folder, its rows.jsonl, or a run id")
    report.add_argument("--vs", help="a second run to compare with (same forms)")
    report.add_argument("--categories", action="store_true", help="also print the figures per category")
    report.add_argument("--json", action="store_true", help="print the report as JSON")

    real_cmd = sub.add_parser("real", help="logged prompts through the stack, privately (counts and latency only)")
    real_cmd.add_argument("--sample", type=int, default=300)
    real_cmd.add_argument("--seed", type=int, default=real.SEED)
    real_cmd.add_argument("--path", choices=["oneshot", "chat", "both"], default="both")
    real_cmd.add_argument("--prompts", help="prompt file (.parquet, .jsonl or .txt; default: the prompt logs)")
    real_cmd.add_argument("--name", help="run id (default: time, path, size)")

    geocode = sub.add_parser("geocode", help="record area names in the geocode cache (Nominatim, 1/s)")
    geocode.add_argument("names", nargs="*")
    geocode.add_argument("--set", help="the area names a case set lists")
    geocode.add_argument("--from-run", help="the names a run found missing")
    geocode.add_argument("--refresh", action="store_true", help="look up names that are cached already")

    diff = sub.add_parser("diff", help="the first differing hop per case between two runs")
    diff.add_argument("run_a")
    diff.add_argument("run_b")

    gold_cmd = sub.add_parser("gold", help="build or check the gold set (e2e/gold/cases.jsonl)")
    gold_cmd.add_argument("action", choices=["build", "check"])
    gold_cmd.add_argument("--db", action="append", choices=list(gold.DATABASES),
                          help="database (repeatable for build; default: both; check: osm_full)")
    gold_cmd.add_argument("--case", action="append", help="build: only recompute the ids of this case")
    gold_cmd.add_argument("--out", help="check: report file (default: $LODESTAR_WORK/e2e/gold/check.<db>.jsonl)")

    speed_cmd = sub.add_parser("speed", help="the query API's speed on the gold IMRs (median, p95, timeouts, ids)")
    speed_cmd.add_argument("action", choices=["run", "compare"])
    speed_cmd.add_argument("names", nargs="*", help="compare: the two run names")
    speed_cmd.add_argument("--name", default="speed", help="run: the name of the result file")
    speed_cmd.add_argument("--area", choices=["city", "mid", "large"], default="city",
                           help="city: each case's own area; mid: one box of about 3,750 km2 for all; large: one of about 41,000 km2 (counted first)")
    speed_cmd.add_argument("--runs", type=int, default=2)
    speed_cmd.add_argument("--limit", type=int, help="only the first N cases")

    conversations.add_arguments(sub)
    realconv.add_arguments(sub)
    persona.add_arguments(sub)

    sub.add_parser("schema", help="compare every copy of the IMR schema imr.v2 and of the length vectors with the query API's")

    browser_cmd = sub.add_parser("browser", help="the real frontend in headless Chromium against the stack")
    browser_cmd.add_argument("rest", nargs=argparse.REMAINDER, help="--keep, --headed, --no-start")

    args = parser.parse_args(argv)
    if args.command == "browser":
        from . import browser  # needs Playwright, only for this command
        return browser.main(args.rest)
    settings = load_settings()
    if args.command == "persona":
        return persona.command(args, settings, stack_env, commits)
    if args.command == "real-conversations":
        return realconv.command(args, settings, stack_env, commits)
    if args.command == "conversations":
        return conversations.command(args, settings, stack_env, commits)
    if args.command == "run":
        return cmd_run(args, settings)
    if args.command == "geocode":
        return cmd_geocode(args, settings)
    if args.command == "gold":
        return cmd_gold(args, settings)
    if args.command == "report":
        return cmd_report(args, settings)
    if args.command == "real":
        return cmd_real(args, settings)
    if args.command == "speed":
        return speed.main(args, settings, tag_index_path(settings), colours_path(settings))
    if args.command == "schema":
        return imr_schema.main(settings)
    return diff_runs(run_folder(args.run_a, settings), run_folder(args.run_b, settings))
