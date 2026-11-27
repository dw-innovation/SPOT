"""./bench quick | full | offline | compare | summary | baseline | stack

    ./bench quick                  start the stack, the quick set on both paths (1 run), the summary
    ./bench full                   dev, held-out and dialogues (3 runs), the official benchmark (3 runs, both paths)
    ./bench full --real            ... and 300 logged prompts (layer 7, private: counts and seconds only)
    ./bench offline                no hub, free: the tests of every layer's code and the contract copies
    ./bench compare <run> <run>    two bench runs (or two e2e runs) side by side
    ./bench summary <run>          print a bench run's summary again (and rewrite its files)
    ./bench baseline <run>         make a bench run the baseline the others are compared with
    ./bench stack up|down|status|counts

A bench run is a folder `$LODESTAR_WORK/bench/<name>/` with `bench.json` (what ran), `summary.md`
(one page: ✅/⚠️/❌ per layer, headline figures against the baseline with the noise band, the failing
cases with the hop where they broke), `tables.md` (by kind of question, by hop, by area and script,
the official benchmark by part of the query, one row per failing case) and `failures.jsonl` (the
failing cases with both IMRs). The e2e runs it makes are ordinary harness runs under
`$LODESTAR_WORK/e2e/runs/<name>-<set>/`. A step whose output exists is not run again, so `./bench
full --name X` carries on after an interruption.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import official
from .config import BASELINE_FILE, DATABASES, DEFAULT_DB, REPO, BenchSettings
from .e2e_layer import Scorer
from .summary import Report

STACK = REPO / "e2e" / "stack.sh"
HEALTH = {"tagsearch": "http://127.0.0.1:5810/health", "osmquery": "http://127.0.0.1:5811/health",
          "nlp": "http://127.0.0.1:5812/docs", "chat": "http://127.0.0.1:5813/health"}
FULL_SETS = (("dev", "both"), ("heldout", "both"), ("dialogues", "chat"))


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def say(text: str) -> None:
    print(f"[bench] {text}", file=sys.stderr, flush=True)


# -- the stack ----------------------------------------------------------------------------------

def stack_db() -> str | None:
    out = subprocess.run(["docker", "inspect", "-f", "{{json .Config.Env}}", "spot-lodestar-osmquery"],
                         capture_output=True, text=True)
    if out.returncode != 0:
        return None
    env = dict(item.split("=", 1) for item in json.loads(out.stdout) if "=" in item)
    return env.get("DATABASE_NAME")


def stack_healthy() -> bool:
    for url in HEALTH.values():
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                if response.status != 200:
                    return False
        except OSError:
            return False
    return True


def ensure_stack(db: str) -> None:
    if stack_db() == db and stack_healthy():
        say(f"the stack is up on {db}")
        return
    say(f"starting the stack on {db} (e2e/stack.sh up) ...")
    code = subprocess.run([str(STACK), "up"], env={**os.environ, "LODESTAR_DB": db}).returncode
    if code != 0:
        raise SystemExit(f"e2e/stack.sh up failed (exit {code})")


# -- e2e runs -----------------------------------------------------------------------------------

def complete(folder: Path) -> bool:
    meta = folder / "meta.json"
    if not meta.exists():
        return False
    data = json.loads(meta.read_text())
    expected = len(data.get("cases") or []) * (data.get("runs") or 1)
    totals = data.get("totals") or {}
    return bool(totals) and set(totals) == set(data.get("paths") or []) and \
        all(t.get("rows") == expected for t in totals.values())


def e2e_run(settings: BenchSettings, run_id: str, set_name: str, path: str, db: str, runs: int) -> str:
    folder = settings.runs_dir / run_id
    if folder.exists() and complete(folder):
        say(f"{run_id}: done already")
        return run_id
    if folder.exists():
        aside = folder.with_name(f"{run_id}.partial-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
        folder.rename(aside)
        say(f"{run_id}: an unfinished run moved to {aside.name}; running it again")
    say(f"{run_id}: {set_name}, {path}, {runs} run(s) on {db} ...")
    code = subprocess.run([sys.executable, "-m", "e2e", "run", "--path", path, "--set", set_name, "--db", db,
                           "--runs", str(runs), "--name", run_id], cwd=REPO,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}).returncode
    if code not in (0, 2):   # 2: some rows were harness errors; they are reported, not fatal
        raise SystemExit(f"e2e run {run_id} failed (exit {code})")
    return run_id


def real_run(settings: BenchSettings, run_id: str) -> dict:
    folder = settings.work / "e2e" / "real" / run_id
    if not (folder / "summary.json").exists():
        code = subprocess.run(["uv", "run", "--no-project", "--python", "3.13", "--with", "pyarrow", "python", "-m",
                               "e2e", "real", "--sample", "300", "--path", "both", "--name", run_id], cwd=REPO).returncode
        if code != 0:
            raise SystemExit(f"e2e real failed (exit {code})")
    data = json.loads((folder / "summary.json").read_text())
    text = "; ".join(f"{p}: failure rate {100 * d['failure_rate']:.1f}% of the rows with recorded "
                     f"areas, {d['timeouts']} timeouts, median {d['latency_median']:.1f} s"
                     for p, d in data.items())
    return {"run": run_id, "text": text, "timeouts": sum(d.get("timeouts", 0) for d in data.values())}


# -- records and reports ------------------------------------------------------------------------

def load_baseline() -> dict | None:
    return json.loads(BASELINE_FILE.read_text()) if BASELINE_FILE.exists() else None


def write_record(settings: BenchSettings, record: dict) -> Path:
    folder = settings.run_dir(record["name"])
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "bench.json").write_text(json.dumps(record, ensure_ascii=False, indent=1))
    return folder


def read_record(settings: BenchSettings, name: str) -> dict:
    path = settings.run_dir(name) / "bench.json"
    if not path.exists():
        raise SystemExit(f"no bench run {name} (no {path})")
    return json.loads(path.read_text())


def build_report(settings: BenchSettings, record: dict, base_record: dict | None, scorer: Scorer) -> Report:
    sets, bases = {}, {}
    same_db = base_record is not None and base_record.get("db") == record.get("db")
    for name, run_id in (record.get("sets") or {}).items():
        sets[name] = scorer.load(name, settings.runs_dir / run_id)
        bases[name] = None
        if same_db:
            base_sets = base_record.get("sets") or {}
            if name in base_sets:
                bases[name] = scorer.load(name, settings.runs_dir / base_sets[name])
            elif name == "quick" and "dev" in base_sets:   # the quick set is a part of dev
                bases[name] = scorer.load("dev", settings.runs_dir / base_sets["dev"], only=sets[name].case_ids())
    off, off_base = None, None
    if record.get("official"):
        off = json.loads((settings.work / record["official"] / "official.json").read_text())
    if same_db and base_record.get("official"):
        path = settings.work / base_record["official"] / "official.json"
        off_base = json.loads(path.read_text()) if path.exists() else None
    return Report(record["name"], record["kind"], record.get("db"), sets, bases, off, off_base,
                  (base_record or {}).get("name"), offline=record.get("offline"), real=record.get("real"),
                  scorer=scorer)


def publish(settings: BenchSettings, record: dict, base_record: dict | None = None) -> Report:
    scorer = Scorer()
    if base_record is None:
        baseline = load_baseline()
        base_record = baseline if baseline and baseline.get("name") != record["name"] else None
    report = build_report(settings, record, base_record, scorer)
    folder = settings.run_dir(record["name"])
    folder.mkdir(parents=True, exist_ok=True)
    summary = report.summary()
    (folder / "summary.md").write_text(summary, encoding="utf-8")
    (folder / "tables.md").write_text(report.tables(), encoding="utf-8")
    with (folder / "failures.jsonl").open("w", encoding="utf-8") as out:
        for entry in report.failing():
            out.write(json.dumps(entry, ensure_ascii=False) + "\n")
    print(summary)
    say(f"written to {folder} (summary.md, tables.md, failures.jsonl)")
    return report


# -- commands -----------------------------------------------------------------------------------

def default_name(kind: str) -> str:
    return f"{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{kind}"


def cmd_quick(args, settings: BenchSettings) -> int:
    name = args.name or default_name("quick")
    if not args.no_stack:
        ensure_stack(args.db)
    record = {"name": name, "kind": "quick", "db": args.db, "started": now(), "sets": {}}
    record["sets"]["quick"] = e2e_run(settings, f"{name}-quick", "quick", "both", args.db, args.runs)
    record["finished"] = now()
    write_record(settings, record)
    report = publish(settings, record)
    say("the stack stays up: ./bench stack down")
    return 1 if any(s == "fail" for s, _ in report.layer_status().values()) else 0


def cmd_full(args, settings: BenchSettings) -> int:
    name = args.name or default_name("full")
    if not args.no_stack:
        ensure_stack(args.db)
    path = settings.run_dir(name) / "bench.json"
    record = json.loads(path.read_text()) if path.exists() else \
        {"name": name, "kind": "full", "db": args.db, "started": now(), "sets": {}}
    for set_name, paths in FULL_SETS:
        record["sets"][set_name] = e2e_run(settings, f"{name}-{set_name}", set_name, paths, args.db, args.runs)
        write_record(settings, record)
    if not args.no_official:
        folder = settings.run_dir(name) / "official"
        result = official.run_layer(settings, folder, args.runs, log=say)
        record["official"] = str(folder.relative_to(settings.work))
        record["official_spend"] = result.get("spend")
    if args.real:
        record["real"] = real_run(settings, f"{name}-real")
    record["finished"] = now()
    write_record(settings, record)
    report = publish(settings, record)
    say("the stack stays up: ./bench stack down")
    return 1 if any(s == "fail" for s, _ in report.layer_status().values()) else 0


def _pytest(cmd: list[str], env: dict | None = None) -> tuple[bool, str]:
    done = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **(env or {})})
    tail = [line for line in done.stdout.splitlines() if " passed" in line or " failed" in line or " error" in line]
    return done.returncode == 0, (tail[-1].strip("= ") if tail else (done.stdout + done.stderr)[-300:].strip())


def offline_checks() -> dict:
    """{layer: (status, text)} of the checks that need no hub and no stack."""
    hf = Path(os.getenv("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub" / "models--cross-encoder--nli-deberta-v3-base"
    hf_env = {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"} if hf.exists() else {}
    say("the scorer's tests (layer 3) ...")
    ok3, text3 = _pytest(["uv", "run", "--no-project", "--python", "3.11", "--with", "pytest==8.0.0", "--with-requirements",
                          "benchmarking/requirements.txt", "python", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                          "benchmarking/tests"], hf_env)
    say("the harness's, the e2e scorer's and the bench's own tests (layers 5 and 6) ...")
    ok5, text5 = _pytest(["uv", "run", "--no-project", "--python", "3.13", "--with", "pytest", "--with", "jsonschema",
                          "python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "e2e/tests", "spotbench/tests"])
    say("the copies of the IMR schema and the length vectors (layer 4) ...")
    done = subprocess.run([sys.executable, "-m", "e2e", "schema"], cwd=REPO, capture_output=True, text=True,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    lines = [l for l in done.stdout.splitlines() if l.startswith(("all ", "1 ", "2 ", "3 ", "4 ", "5 "))]
    return {"3": ("ok" if ok3 else "fail", f"scorer tests: {text3}"),
            "4": ("ok" if done.returncode == 0 else "fail",
                  "contract copies: " + ("; ".join(lines) or done.stdout[-200:]) + " (services alone: session 18e)"),
            "5": ("ok" if ok5 else "fail", f"harness and scorer tests: {text5}"),
            "6": ("ok" if ok5 else "fail", "the dialogue code is in the same tests")}


def cmd_offline(args, settings: BenchSettings) -> int:
    name = args.name or default_name("offline")
    record = {"name": name, "kind": "offline", "db": None, "started": now(), "sets": {}}
    record["offline"] = offline_checks()
    record["finished"] = now()
    write_record(settings, record)
    report = publish(settings, record, base_record={})
    return 1 if any(s == "fail" for s, _ in report.layer_status().values()) else 0


def cmd_compare(args, settings: BenchSettings) -> int:
    a, b = args.run_a, args.run_b
    if (settings.run_dir(a) / "bench.json").exists() and (settings.run_dir(b) / "bench.json").exists():
        record, base = read_record(settings, a), read_record(settings, b)
        scorer = Scorer()
        report = build_report(settings, record, base, scorer)
        print(report.summary())
        if args.tables:
            print(report.tables())
        return 0
    # two e2e harness runs: the harness's own side-by-side report
    return subprocess.run([sys.executable, "-m", "e2e", "report", a, "--vs", b, "--categories"], cwd=REPO).returncode


def cmd_summary(args, settings: BenchSettings) -> int:
    publish(settings, read_record(settings, args.run))
    return 0


def cmd_baseline(args, settings: BenchSettings) -> int:
    record = read_record(settings, args.run)
    if not record.get("sets"):
        raise SystemExit("a baseline needs e2e sets (a quick or full bench run)")
    baseline = {"name": record["name"], "db": record["db"], "sets": record["sets"],
                "official": record.get("official"), "set_on": now(),
                "note": "Runs and official files live under $LODESTAR_WORK (see README); later runs compare with these."}
    BASELINE_FILE.write_text(json.dumps(baseline, ensure_ascii=False, indent=1) + "\n")
    print(f"baseline: {record['name']} ({record['db']}) in {BASELINE_FILE}")
    return 0


def cmd_stack(args, settings: BenchSettings) -> int:
    env = {**os.environ}
    if args.db:
        env["LODESTAR_DB"] = args.db
    return subprocess.run([str(STACK), args.action], env=env).returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="./bench", description=__doc__.splitlines()[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog="\n".join(__doc__.splitlines()[1:]))
    sub = parser.add_subparsers(dest="command", required=True)
    quick = sub.add_parser("quick", help="the quick set on both paths, 1 run")
    full = sub.add_parser("full", help="dev, held-out, dialogues and the official benchmark, 3 runs")
    for p in (quick, full):
        p.add_argument("--name", help="the bench run's name (default: time and kind)")
        p.add_argument("--db", choices=DATABASES, default=DEFAULT_DB)
        p.add_argument("--no-stack", action="store_true", help="do not start the stack (it must be up)")
    quick.add_argument("--runs", type=int, default=1)
    full.add_argument("--runs", type=int, default=3)
    full.add_argument("--no-official", action="store_true", help="leave out layer 3")
    full.add_argument("--real", action="store_true", help="also layer 7: 300 logged prompts, privately")
    offline = sub.add_parser("offline", help="no hub, free: tests and contract copies")
    offline.add_argument("--name")
    compare = sub.add_parser("compare", help="two bench runs (or two e2e runs) side by side")
    compare.add_argument("run_a")
    compare.add_argument("run_b", help="the run to compare with (the 'before')")
    compare.add_argument("--tables", action="store_true", help="also print the detail tables")
    summary = sub.add_parser("summary", help="write and print a bench run's summary again")
    summary.add_argument("run")
    baseline = sub.add_parser("baseline", help="make a bench run the baseline")
    baseline.add_argument("run")
    stack = sub.add_parser("stack", help="the local stack (e2e/stack.sh)")
    stack.add_argument("action", choices=["up", "down", "status", "counts", "build"])
    stack.add_argument("--db", choices=DATABASES)
    args = parser.parse_args(argv)
    settings = BenchSettings()
    return {"quick": cmd_quick, "full": cmd_full, "offline": cmd_offline, "compare": cmd_compare,
            "summary": cmd_summary, "baseline": cmd_baseline, "stack": cmd_stack}[args.command](args, settings)
