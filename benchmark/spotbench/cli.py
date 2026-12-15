"""./bench quick | full | offline | compare | summary | baseline | stack

    ./bench quick                  start the stack, the quick set on both paths (1 run), the summary
    ./bench full                   dev, held-out and dialogues (3 runs), the official benchmark (3 runs, both paths)
    ./bench full --real            ... and 300 logged prompts (layer 7, private: counts and seconds only)
    ./bench official [--path oneshot|chat|both] [--runs 3] [--name X] [--nlp DIR]
                                   the official benchmark alone (layer 3), its mean, range, dev and held-out;
                                   --nlp: the central NLP checkout (or ab-export folder) the one-shot is run on
    ./bench ab-export <ref> [--out DIR]   the central NLP's app/ and data/ at a commit, read-only, for
                                   `official --nlp` (a same-hour before/after; no worktree, no checkout)
    ./bench offline [--stack]      no hub, free: the tests of every layer's code, the contract copies, the
                                   checks of layers 1, 2 and 4 (with the stack up; --stack starts it) and
                                   every fixed bug's regression case, named by its ID when it comes back
    ./bench offline --repo <repo>  only one repository's part (its CI job: its fixes and its contract copies)
    ./bench cases [--bug ID] ...   run some of those checks and regression cases, one line each
    ./bench compare <run> <run>    two bench runs (or two e2e runs) side by side
    ./bench summary <run>          print a bench run's summary again (and rewrite its files)
    ./bench baseline <run>         make a bench run the baseline the others are compared with
    ./bench stack up|down|status|counts
    ./bench monitor [--env FILE]   the monitor and dashboard (README "The monitor"): availability, the hourly
                                   canary, the nightly offline run, alerts (off) and a password-protected page
    ./bench monitor --once check|canary|offline|quick|render   one round, then exit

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
          "nlp": "http://127.0.0.1:5812/health", "chat": "http://127.0.0.1:5813/health"}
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
    offline = record.get("offline")
    if offline is None and record.get("regressions"):
        from .cases import layer_verdict
        offline = {str(layer): layer_verdict(record["regressions"], layer) for layer in (1, 2, 4)}
    return Report(record["name"], record["kind"], record.get("db"), sets, bases, off, off_base,
                  (base_record or {}).get("name"), offline=offline, real=record.get("real"),
                  scorer=scorer, regressions=record.get("regressions"))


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
    if not args.no_cases:
        record["regressions"] = run_cases(settings, layers=[1, 2, 4])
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
    if not args.no_cases:
        record["regressions"] = run_cases(settings, layers=[1, 2, 4])
    record["finished"] = now()
    write_record(settings, record)
    report = publish(settings, record)
    say("the stack stays up: ./bench stack down")
    return 1 if any(s == "fail" for s, _ in report.layer_status().values()) else 0


OFFICIAL_PATHS = {"oneshot": ("oneshot",), "chat": ("chat",), "both": ("chat", "oneshot")}


def official_lines(result: dict) -> list[str]:
    """One line per path: perfect match mean (range), dev and held-out, and the spend."""
    lines = []
    for path, report in (result.get("paths") or {}).items():
        parts = report.get("parts") or {}
        pm = {part: (parts.get(part) or {}).get("perfect match") or {} for part in ("all", "dev", "holdout")}
        if not pm["all"]:
            continue
        lines.append(f"official {path}: {pm['all']['mean']:.1f} ({pm['all']['min']:.1f}-{pm['all']['max']:.1f}; "
                     f"dev {pm['dev'].get('mean', float('nan')):.1f}, held-out {pm['holdout'].get('mean', float('nan')):.1f}),"
                     f" {report.get('runs')} runs")
    spend = result.get("spend") or {}
    if spend:
        per_run = result.get("usd_per_oneshot_run")
        lines.append(f"spend USD {spend.get('usd', 0):.2f} (list prices)"
                     + (f"; one-shot per run {', '.join(f'{u:.2f}' for u in per_run)}" if per_run else ""))
    if result.get("nlp"):
        lines.append(f"one-shot NLP: {result['nlp']}")
    return lines


def cmd_official(args, settings: BenchSettings) -> int:
    name = args.name or default_name("official")
    paths = OFFICIAL_PATHS[args.path]
    nlp = Path(args.nlp).resolve() if args.nlp else None
    if nlp is not None and not (nlp / "data" / "prompt.txt").exists():
        raise SystemExit(f"--nlp {nlp}: no data/prompt.txt there (a central NLP checkout or a ./bench ab-export folder)")
    if "chat" in paths and not stack_healthy():
        raise SystemExit("the official chat needs the stack's tag search: ./bench stack up (or --path oneshot)")
    folder = settings.run_dir(name) / "official"
    result = official.run_layer(settings, folder, args.runs, paths=paths, log=say, nlp=nlp)
    result["usd_per_oneshot_run"] = official.usd_per_oneshot_run(folder)
    (folder / "official.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))
    record = {"name": name, "kind": "official", "db": None, "started": now(), "sets": {},
              "official": str(folder.relative_to(settings.work)), "official_spend": result.get("spend"),
              "nlp": result.get("nlp"), "finished": now()}
    write_record(settings, record)
    for line in official_lines(result):
        print(line)
    say(f"written to {folder}")
    return 0


def ab_export(nlp: Path, ref: str, out: Path) -> str:
    """`git archive <ref> app data | tar -x -C <out>` of the central NLP checkout: its code and prompt at
    that commit, without a worktree or a checkout. Returns the full commit id (written to
    `<out>/EXPORTED_FROM`). An existing folder is used again only when it holds the same commit."""
    import io
    import tarfile
    sha = subprocess.run(["git", "-C", str(nlp), "rev-parse", "--verify", f"{ref}^{{commit}}"],
                         capture_output=True, text=True)
    if sha.returncode != 0:
        raise SystemExit(f"ab-export: {ref!r} is no commit of {nlp}: {sha.stderr.strip()}")
    sha = sha.stdout.strip()
    stamp = out / "EXPORTED_FROM"
    if out.exists() and any(out.iterdir()):
        if stamp.exists() and stamp.read_text().split()[0] == sha:
            return sha
        raise SystemExit(f"ab-export: {out} is not empty and not an export of {sha[:12]}")
    archive = subprocess.run(["git", "-C", str(nlp), "archive", sha, "app", "data"], capture_output=True)
    if archive.returncode != 0:
        raise SystemExit(f"ab-export: git archive failed: {archive.stderr.decode(errors='replace').strip()}")
    out.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        tar.extractall(out, filter="data")
    stamp.write_text(f"{sha} {ref} {nlp}\n")
    return sha


def cmd_ab_export(args, settings: BenchSettings) -> int:
    nlp = Path(args.nlp).resolve() if args.nlp else settings.nlp_dir
    out = Path(args.out) if args.out else settings.work / "oneshot" / "ab" / args.ref.replace("/", "_")
    sha = ab_export(nlp, args.ref, out.resolve())
    print(f"{out}: {nlp.name} at {sha[:12]} (app/, data/); ./bench official --path oneshot --nlp {out}")
    return 0


def _has_docker() -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _pytest(cmd: list[str], env: dict | None = None, report: Path | None = None) -> tuple[bool, str]:
    if report is not None:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.unlink(missing_ok=True)
        cmd = cmd + [f"--junitxml={report}"]
    done = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **(env or {})})
    tail = [line for line in done.stdout.splitlines() if " passed" in line or " failed" in line or " error" in line]
    return done.returncode == 0, (tail[-1].strip("= ") if tail else (done.stdout + done.stderr)[-300:].strip())


# What `./bench offline --repo <repository>` checks for one repository (its CI job): the cases of
# these targets and the unit tests of the bugs fixed there.
REPO_TARGETS = {"kid2-spot-osm-query-api": ["query API"], "kid2-spot-central-nlp-api": ["NLP"],
                "kid2-spot-osm-tag-search-api": ["tag search", "tag list"], "kid2-spot-frontend": ["frontend"],
                "Spot-Chatbot": ["chat"], "SPOT-osm2pgsql-docker": ["data"], "kid2-spot": [],
                "kid2-spot-analytics": [], "kid2-spot-datageneration": [], "SPOT-osm-editor": []}


def run_cases(settings: BenchSettings, layers=None, repos: bool = False, own_reports=None,
              unit_repos: list[str] | None = None, cases: bool = True, **select) -> list[dict]:
    """The checks of layers 1, 2 and 4 and the regression cases (spotbench/cases), as dicts; with
    `repos` also the fixed bugs' unit tests in the sibling repositories (spotbench/cases/unit.py),
    with `unit_repos` only those of these repositories."""
    from .cases import all_cases, run as run_checks, select as pick, unit
    from .cases.ctx import Ctx
    ctx = Ctx(settings, log=say)
    try:
        chosen = pick(all_cases(), layers=layers, **select) if cases else []
        if chosen:
            say(f"{len(chosen)} checks and regression cases (layers {', '.join(sorted({str(c.layer) for c in chosen}))}) ...")
        results = run_checks(chosen, ctx, log=say)
        if repos or own_reports is not None or unit_repos:
            names = unit_repos or (None if repos else ["kid2-spot-benchmark"])
            results += unit.run(ctx, repos=names, log=say, own_reports=own_reports, bugs=select.get("bugs"))
    finally:
        ctx.close()
    return [r.as_dict() for r in results]


def contract_copies(output: str, code: int, settings: BenchSettings | None = None) -> tuple[str, str]:
    """(status, text) of `python -m e2e schema`: a copy that differs fails; a copy in a repository
    that is not checked out here (the CI of one repository) is not counted, and without the query
    API's checkout (the source) nothing is compared."""
    rows = [line.split(None, 2) for line in output.splitlines() if line.split(None, 1)[:1] and
            line.split(None, 1)[0] in ("source", "same", "differs", "missing")]
    if not rows:
        return ("fail" if code else "ok"), "contract copies: " + output.strip()[-200:]
    if any(r[0] == "missing" and r[1] == "kid2-spot-osm-query-api" for r in rows):
        return "none", "contract copies: not compared (no query API checkout, the source)"
    settings = settings or BenchSettings()

    def checked_out(repository: str) -> bool:
        folder = {"Spot-Chatbot": settings.chatbot, "kid2-spot-benchmark": REPO}.get(repository, settings.root / repository)
        return Path(folder).exists()

    bad = [r for r in rows if r[0] == "differs" or (r[0] == "missing" and checked_out(r[1]))]
    absent = sorted({r[1] for r in rows if r[0] == "missing"} - {r[1] for r in bad})
    same = sum(r[0] == "same" for r in rows)
    if bad:
        return "fail", "contract copies: " + ", ".join(f"{r[1]} {r[0]}" for r in bad) + " (copy the query API's files over them)"
    return "ok", f"contract copies: {same} equal the query API's" + (f" ({', '.join(absent)} not checked out)" if absent else "")


KNOWN_FAILURES = REPO / "known-failures.txt"


def known_failures(path: Path | None = None) -> set[str]:
    """The names of the cases that fail today and are listed in known-failures.txt (one per line, # for a
    comment). `./bench offline` fails on a case that is not in the list, not on one that is."""
    path = path or KNOWN_FAILURES
    if not path.exists():
        return set()
    return {line.strip() for line in path.read_text().splitlines() if line.strip() and not line.startswith("#")}


def offline_checks(settings: BenchSettings | None = None, repos: bool = True) -> tuple[dict, list[dict]]:
    """({layer: (status, text)}, regression results) of everything that needs no hub; layers 1, 2 and
    the services of layer 4 run when the stack is up and are shown as not run otherwise."""
    from .cases import layer_verdict
    settings = settings or BenchSettings()
    known = known_failures()
    units = settings.work / "bench" / "_units"
    hf = Path(os.getenv("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub" / "models--cross-encoder--nli-deberta-v3-base"
    hf_env = {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"} if hf.exists() else {}
    say("the scorer's tests (layer 3) ...")
    ok3, text3 = _pytest(["uv", "run", "--no-project", "--python", "3.11", "--with", "pytest==8.0.0", "--with-requirements",
                          "benchmarking/requirements.txt", "python", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                          "benchmarking/tests"], hf_env, units / "bench-scorer.xml")
    say("the harness's, the e2e scorer's, the loader's and the bench's own tests (layers 5 and 6) ...")
    # the loader's tests load an invented extract into throw-away databases of the stack's PostGIS
    db_up = subprocess.run(["docker", "exec", "spot-lodestar-db", "pg_isready", "-h", "127.0.0.1", "-p", "55433"],
                           capture_output=True).returncode == 0 if _has_docker() else False
    loader_env = {"LOADER_TEST_DB": "postgresql://postgres:lodestar@127.0.0.1:55433/postgres"} if db_up else None
    ok5, text5 = _pytest(["uv", "run", "--no-project", "--python", "3.13", "--with", "pytest", "--with", "jsonschema",
                          "--with", "psycopg2-binary==2.9.10", "--with", "pyyaml", "--with", "openai", "--with", "python-dotenv",
                          "python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "e2e/tests", "spotbench/tests", "stack/loader/tests"],
                         loader_env, units / "bench-harness.xml")
    say("the copies of the IMR schema and the length vectors (layer 4) ...")
    done = subprocess.run([sys.executable, "-m", "e2e", "schema"], cwd=REPO, capture_output=True, text=True,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    copies_status, copies = contract_copies(done.stdout, done.returncode, settings)
    results = run_cases(settings, repos=repos, own_reports=[units / "bench-scorer.xml", units / "bench-harness.xml"])

    def merged(layer: int, ok: bool, text: str) -> tuple[str, str]:
        status, cases = layer_verdict(results, layer, known)
        if not ok:
            return "fail", f"{text}; {cases}"
        return (status if status != "none" else "ok"), f"{text}; regression cases: {cases}"

    four_status, four_text = layer_verdict(results, 4, known)
    four = ("fail" if "fail" in (copies_status, four_status) else
            "ok" if "ok" in (copies_status, four_status) else "none",
            f"{copies}; services alone and regression cases: {four_text}")
    return {"1": layer_verdict(results, 1, known), "2": layer_verdict(results, 2, known),
            "3": merged(3, ok3, f"scorer tests: {text3}"), "4": four,
            "5": merged(5, ok5, f"harness and scorer tests: {text5}"),
            "6": ("ok" if ok5 else "fail", "the dialogue code is in the same tests")}, results


def repo_checks(settings: BenchSettings, repo: str) -> tuple[dict, list[dict]]:
    """./bench offline --repo: what one repository's CI checks, its fixes and its contract copies."""
    from .cases import layer_verdict
    if repo not in REPO_TARGETS:
        raise SystemExit(f"--repo: one of {', '.join(REPO_TARGETS)}")
    done = subprocess.run([sys.executable, "-m", "e2e", "schema"], cwd=REPO, capture_output=True, text=True,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    copies_status, copies = contract_copies(done.stdout, done.returncode, settings)
    targets = REPO_TARGETS[repo]
    results = run_cases(settings, targets=targets, cases=bool(targets), unit_repos=[repo])
    out = {str(layer): layer_verdict(results, layer) for layer in (1, 2, 4)}
    status, text = out["4"]
    out["4"] = ("fail" if "fail" in (copies_status, status) else "ok" if "ok" in (copies_status, status) else "none",
                f"{copies}; {repo}: {text}")
    for layer in ("3", "5", "6"):
        out[layer] = ("none", f"not run (--repo {repo})")
    return out, results


def cmd_offline(args, settings: BenchSettings) -> int:
    name = args.name or default_name("offline")
    if args.stack:
        ensure_stack(args.db)
    record = {"name": name, "kind": "offline", "db": stack_db(), "started": now(), "sets": {}}
    if args.repo:
        record["repo"] = args.repo
        record["offline"], record["regressions"] = repo_checks(settings, args.repo)
    else:
        record["offline"], record["regressions"] = offline_checks(settings, repos=not args.no_repos)
    record["finished"] = now()
    write_record(settings, record)
    report = publish(settings, record, base_record={})
    return 1 if any(s == "fail" for s, _ in report.layer_status().values()) else 0


def cmd_cases(args, settings: BenchSettings) -> int:
    """Some checks and regression cases, one line each (for a fix, or to see a case fail on old code)."""
    results = run_cases(settings, layers=args.layer or None, repos=args.units, bugs=args.bug or None,
                        targets=args.target or None, names=args.name or None)
    mark = {"pass": "✅", "fail": "❌", "skip": "➖"}
    for r in results:
        print(f"{mark[r['status']]} {r['layer']} {r['name']}" + (f" [{', '.join(r['bugs'])}]" if r["bugs"] else "")
              + (f": {r['detail']}" if r["detail"] else ""))
    failed = [r for r in results if r["status"] == "fail"]
    print(f"{len(results) - len(failed)} of {len(results)} pass or were not run; {len(failed)} fail")
    return 1 if failed else 0


def cmd_compare(args, settings: BenchSettings) -> int:
    a, b = args.run_a, args.run_b
    if (settings.run_dir(a) / "bench.json").exists() and (settings.run_dir(b) / "bench.json").exists():
        record, base = read_record(settings, a), read_record(settings, b)
        scorer = Scorer()
        report = build_report(settings, record, base, scorer)
        print(report.summary())
        if args.tables:
            print(report.tables())
        return 1 if any(s == "fail" for s, _ in report.layer_status().values()) else 0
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


def cmd_monitor(args, settings: BenchSettings) -> int:
    from .monitor import config as mconfig
    from .monitor import server
    from .monitor.loop import Monitor
    cfg = mconfig.load(Path(args.env) if args.env else None, bench=settings)
    monitor = Monitor(cfg, settings, log=say)
    if args.once:
        what = args.once
        if what in ("check", "all"):
            for p in monitor.check():
                print(f"{'up  ' if p.ok else 'DOWN'} {p.service:10s} {p.status:>3} {p.ms:7.0f} ms {p.detail}")
        if what in ("canary", "all"):
            print(monitor.canary())
        if what in ("offline", "quick"):
            print(monitor.nightly(what))
        if what == "render":
            monitor.render()
        print(f"dashboard: {cfg.dashboard_dir / 'index.html'}")
        return 0
    httpd = server.serve(cfg)   # without a password it answers every request with a 503 (closed)
    if cfg.dashboard_password:
        say(f"dashboard on http://{cfg.dashboard_bind}:{cfg.dashboard_port}/ (user {cfg.dashboard_user})")
    else:
        say("the dashboard is closed (503): set MONITOR_DASHBOARD_PASSWORD (the file is still written)")
    try:
        monitor.run_forever()
    except KeyboardInterrupt:
        return 0
    return 0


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
        p.add_argument("--no-cases", action="store_true", help="leave out the checks of layers 1, 2 and 4")
    quick.add_argument("--runs", type=int, default=1)
    full.add_argument("--runs", type=int, default=3)
    full.add_argument("--no-official", action="store_true", help="leave out layer 3")
    full.add_argument("--real", action="store_true", help="also layer 7: 300 logged prompts, privately")
    off = sub.add_parser("official", help="the official benchmark alone (layer 3), 3 runs")
    off.add_argument("--path", choices=sorted(OFFICIAL_PATHS), default="oneshot")
    off.add_argument("--runs", type=int, default=3)
    off.add_argument("--name", help="the bench run's name (default: time and kind)")
    off.add_argument("--nlp", help="the central NLP checkout or ab-export folder the one-shot runs on")
    abx = sub.add_parser("ab-export", help="the central NLP's app/ and data/ at a commit, for official --nlp")
    abx.add_argument("ref", help="a commit, branch or tag of the central NLP checkout")
    abx.add_argument("--out", help="the folder (default: $LODESTAR_WORK/oneshot/ab/<ref>)")
    abx.add_argument("--nlp", help="the central NLP checkout (default: the one next to this repository)")
    offline = sub.add_parser("offline", help="no hub, free: tests, contract copies, layers 1, 2 and 4, regression cases")
    offline.add_argument("--name")
    offline.add_argument("--stack", action="store_true", help="start the stack first (layers 1, 2 and 4 need it)")
    offline.add_argument("--db", choices=DATABASES, default=DEFAULT_DB, help="with --stack: the database to start on")
    offline.add_argument("--no-repos", action="store_true",
                         help="leave out the fixed bugs' unit tests in the other repositories")
    offline.add_argument("--repo", help="only what concerns this repository (its CI job): its fixes' cases and tests")
    cases = sub.add_parser("cases", help="some checks and regression cases, one line each")
    cases.add_argument("--bug", action="append", help="cases that guard this ID (QA1, NLP1, ...); repeatable")
    cases.add_argument("--layer", type=int, action="append", help="1, 2 or 4; repeatable")
    cases.add_argument("--target", action="append", help="data, tag list, query API, tag search, NLP, chat, frontend")
    cases.add_argument("--name", action="append", help="a part of the case's name; repeatable")
    cases.add_argument("--units", action="store_true", help="also the fixed bugs' unit tests in the repositories")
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
    monitor = sub.add_parser("monitor", help="the monitor and dashboard (availability, canary, nightly offline run, alerts)")
    monitor.add_argument("--env", help="the settings file (default: monitor.env in this repository)")
    monitor.add_argument("--once", choices=["check", "canary", "offline", "quick", "render", "all"],
                         help="run one round and exit (all = check and canary)")
    args = parser.parse_args(argv)
    settings = BenchSettings()
    return {"quick": cmd_quick, "full": cmd_full, "offline": cmd_offline, "compare": cmd_compare,
            "summary": cmd_summary, "baseline": cmd_baseline, "stack": cmd_stack,
            "cases": cmd_cases, "monitor": cmd_monitor, "official": cmd_official,
            "ab-export": cmd_ab_export}[args.command](args, settings)
