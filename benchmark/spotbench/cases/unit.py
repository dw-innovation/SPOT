"""The regression cases whose cheapest check is a unit test that already exists: each fix's own test,
which failed before the fix (the editor's ids, the error records, the scorer, the chat's replay
patterns, ...). `unit_tests.json` names, per fix, the IDs, the repository, the test file and the test
functions the fix added (none: the whole file); `commits` is the fix in the repository it was made
in. Each repository's files run once, in its own environment, with a JUnit report; a fix whose
tests fail (or have gone) is named by its IDs, like the benchmark's own cases.

A repository that is not checked out next to this one (LODESTAR_ROOT) is skipped with the reason,
so the same command runs in the CI of a single repository. Tests that need a service skip
themselves unless the stack is up (the query API's database tests, the NLP's MongoDB tests, the
tag search's live tests).
"""

from __future__ import annotations

from e2e import net

import json
import os
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from ..config import REPO
from . import Result

REGISTRY = Path(__file__).with_name("unit_tests.json")
PG_TEST = "postgresql://postgres:lodestar@127.0.0.1:55433/postgres"


def entries() -> list[dict]:
    return json.loads(REGISTRY.read_text(encoding="utf-8"))


def checkout(ctx, repo: str) -> Path:
    if repo == "kid2-spot-benchmark":
        return REPO
    if repo == "Spot-Chatbot":
        return ctx.settings.chatbot
    return Path(ctx.e2e.root) / repo


def layer_of(entry: dict) -> int:
    if entry["repo"] == "kid2-spot-benchmark":
        return 3 if entry["file"].startswith("benchmarking/") else 5
    return 4


def uv(python: str, *withs: str, reqs: tuple[str, ...] = ()) -> list[str]:
    cmd = ["uv", "run", "--no-project", "--python", python]
    for w in withs:
        cmd += ["--with", w]
    for r in reqs:
        cmd += ["--with-requirements", r]
    return cmd + ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]


def pytest_run(ctx, repo: str, files: list[str]):
    """(cwd, command, env, the files as the command names them) for one repository's Python tests."""
    root = checkout(ctx, repo)
    env = {"PYTHONDONTWRITEBYTECODE": "1"}
    stack_up = not ctx.missing("stack")
    if repo == "kid2-spot-osm-query-api":
        reqs = Path(tempfile.mkdtemp(prefix="bench-qa-")) / "requirements.txt"
        reqs.write_text("".join(line + "\n" for line in (root / "app" / "requirements.txt").read_text().splitlines()
                                if not line.startswith("psycopg2==")))
        if not ctx.missing("db"):
            env["QUERY_API_TEST_DB"] = PG_TEST
        return root / "app", uv("3.11", "pytest", "psycopg2-binary==2.9.7", reqs=(str(reqs),)), env, \
            [f.removeprefix("app/") for f in files]
    if repo == "kid2-spot-central-nlp-api":
        index = Path(ctx.e2e.root) / "kid2-spot-osm-tag-search-api" / "datasets" / "imr-tag-search-indices.jsonl"
        if index.exists():
            env["TAG_INDEX_FILE"] = str(index)
        env["E2E_CASES"] = str(REPO / "e2e" / "gold" / "cases.jsonl")
        if ctx.settings.gold.exists():
            env["GOLD_FILE"] = str(ctx.settings.gold)
        if stack_up:
            env["MONGO_TEST_URI"] = "mongodb://127.0.0.1:27018/"
        # pandas reads GOLD_FILE in the four-word test (RM-pkg3); without it that test skipped itself (N1 review)
        return root, uv("3.12", "pytest", "openpyxl", "pandas", reqs=("requirements.txt",)), env, files
    if repo == "kid2-spot-osm-tag-search-api":
        if stack_up:
            env["TAG_SEARCH_TEST_URL"] = ctx.e2e.tagsearch
            env["TAG_SEARCH_TEST_SECRET"] = net.service_secret()
        return root, uv("3.11", "pytest", "httpx<0.28", "openpyxl", reqs=("requirements.txt",)), env, files
    if repo == "Spot-Chatbot":
        return root, uv("3.13", "pytest", "httpx", reqs=("requirements.txt", "requirements-api.txt")), env, files
    if repo == "SPOT-osm2pgsql-docker":
        # its import tests run the image built from the worktree (the stack's import-prod) on a
        # throw-away database of the stack's PostGIS; without either they skip
        image = os.getenv("IMPORT_TEST_IMAGE", "spot-lodestar-import-prod")
        if not ctx.missing("db") and subprocess.run(["docker", "image", "inspect", image],
                                                    capture_output=True).returncode == 0:
            env["IMPORT_TEST_DB"], env["IMPORT_TEST_IMAGE"] = PG_TEST, image
        return root, uv("3.13", "pytest", "psycopg2-binary==2.9.10"), env, files
    if repo == "kid2-spot":
        return root, uv("3.13", "pytest"), env, files
    if repo == "kid2-spot-datageneration":   # run from a scratch folder: its code writes caches into the cwd
        scratch = Path(tempfile.mkdtemp(prefix="bench-datagen-"))
        return scratch, uv("3.11", "pytest", reqs=(str(root / "datageneration" / "requirements.txt"),)), \
            {**env, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PYTHONPATH": str(root)}, \
            [str(root / f) for f in files] + ["--rootdir", str(root)]
    raise KeyError(repo)


def node_run(ctx, repo: str, files: list[str], report: Path) -> tuple[Path, list[str]]:
    """The frontend's, the dashboard's or the tag editor's vitest, in the Node image they pin (or a local pnpm)."""
    root = checkout(ctx, repo)
    # no packageManager field in these two: pnpm is pinned here
    prepare = "corepack prepare pnpm@10.34.5 --activate && " if repo in ("kid2-spot-analytics", "SPOT-osm-editor") else ""
    tests = " ".join(files)
    # no terminal here: with CI set, pnpm replaces a node_modules made by another pnpm or store instead of stopping
    # to ask (ERR_PNPM_ABORTED_REMOVE_MODULES_DIR_NO_TTY, and then no test ran)
    script = (f"export CI=true && {prepare}pnpm install --frozen-lockfile --reporter=silent && "
              f"pnpm exec vitest run {tests} --reporter=junit --outputFile={{out}}")
    if ctx.e2e.node != "docker":
        return root, ["bash", "-c", script.format(out=report)]
    cache = ctx.settings.work / "node"
    cmd = ["docker", "run", "--rm", "--network", "host", "--user", f"{os.getuid()}:{os.getgid()}",
           "-e", "HOME=/cache/home", "-e", "COREPACK_HOME=/cache/corepack", "-e", "npm_config_store_dir=/cache/pnpm-store",
           "-e", "NEXT_TELEMETRY_DISABLED=1", "-e", "COREPACK_ENABLE_DOWNLOAD_PROMPT=0",
           "-v", f"{cache}:/cache", "-v", f"{root}:/src", "-v", f"{report.parent}:/out", "-w", "/src"]
    query_api = Path(ctx.e2e.root) / "kid2-spot-osm-query-api"
    if query_api.exists():   # the drift test of the length vectors reads the query API's copy
        cmd += ["-v", f"{query_api}:/kid2-spot-osm-query-api:ro"]
    cmd += [ctx.e2e.node_image, "bash", "-c", "mkdir -p /cache/bin /cache/home && corepack enable --install-directory "
            "/cache/bin && export PATH=/cache/bin:$PATH && " + script.format(out=f"/out/{report.name}")]
    cache.mkdir(parents=True, exist_ok=True)
    return root, cmd


def junit(path: Path) -> list[dict]:
    """Test cases of a JUnit report: file (classname or file attribute), name, outcome."""
    if not path.exists() or path.stat().st_size == 0:
        return []
    cases = []
    for item in ET.parse(path).getroot().iter("testcase"):
        outcome = "pass"
        if item.find("failure") is not None or item.find("error") is not None:
            outcome = "fail"
        elif item.find("skipped") is not None:
            outcome = "skip"
        cases.append({"file": item.get("file") or item.get("classname") or "", "name": item.get("name") or "",
                      "outcome": outcome})
    return cases


def belongs(case: dict, file: str) -> bool:
    stem = file.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    where = case["file"] or case["name"]   # a file skipped at collection: no class, the module as the name
    text = where.replace(".", "/")
    return file in where or stem in text.split("/")


def verdict(entry: dict, cases: list[dict], ran: bool, why: str) -> tuple[str, str]:
    if not ran:
        return "skip", why
    mine = [c for c in cases if belongs(c, entry["file"])]
    if mine and all(c["outcome"] == "skip" for c in mine):   # also a whole file skipped at collection
        return "skip", f"{entry['file']}: its tests skip here (they need a service or a file)"
    if not cases and why:   # the suite did not start: say so, not "test gone"
        return "fail", f"{entry['file']}: {why}"
    if entry["tests"]:
        mine = [c for c in mine if any(c["name"] == t or c["name"].startswith(t + "[") or c["name"].endswith(t)
                                       or t in c["name"] for t in entry["tests"])]
        found = {t for t in entry["tests"] if any(t in c["name"] for c in mine)}
        lost = [t for t in entry["tests"] if t not in found]
        if lost:
            return "fail", f"{entry['file']}: test gone ({', '.join(lost[:2])})"
    if not mine:
        return "fail", f"{entry['file']}: no test ran ({why})" if why else f"{entry['file']}: no test ran"
    failed = [c["name"] for c in mine if c["outcome"] == "fail"]
    if failed:
        return "fail", f"{entry['file']}: {len(failed)} of {len(mine)} failed ({failed[0][:80]})"
    if all(c["outcome"] == "skip" for c in mine):
        return "skip", f"{entry['file']}: its tests skip here (they need a service or a file)"
    return "pass", f"{entry['file']}: {sum(c['outcome'] == 'pass' for c in mine)} passed"


def run_repo(ctx, repo: str, group: list[dict], folder: Path, reports: list[Path] | None = None) -> list[Result]:
    root = checkout(ctx, repo)
    files = sorted({e["file"] for e in group})
    missing = [f for f in files if not (root / f).exists()]
    ran, why, cases = False, "", []
    if reports is not None:   # this repository's own suites, already run by ./bench offline (layers 3, 5)
        cases = [c for report in reports for c in junit(report)]
        ran, why = True, "" if cases else "the suite did not run"
    elif not root.exists():
        why = f"no checkout of {repo} at {root}"
    elif missing and len(missing) == len(files):
        why = f"{repo} at {root} has none of the test files"
    else:
        present = [f for f in files if f not in missing]
        report = folder / f"{repo}.xml"
        report.unlink(missing_ok=True)
        try:
            if repo in ("kid2-spot-frontend", "kid2-spot-analytics", "SPOT-osm-editor"):
                cwd, cmd = node_run(ctx, repo, present, report)
                env = {}
            else:
                cwd, cmd, env, named = pytest_run(ctx, repo, present)
                cmd = cmd + named + [f"--junitxml={report}"]
            done = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=1800, env={**os.environ, **env})
            cases = junit(report)
            ran = bool(cases)
            if not ran:
                why = f"the tests did not run (exit {done.returncode}): {(done.stdout + done.stderr).strip()[-200:]}"
                ran = True   # a suite that cannot even start is a failure of every fix it guards
        except (OSError, subprocess.TimeoutExpired, KeyError) as error:
            why = f"{type(error).__name__}: {error}"
    out = []
    for entry in group:
        status, detail = verdict(entry, cases, ran, why) if entry["file"] not in missing else \
            ("fail", f"{entry['file']} is gone from {repo}")
        title = f"{repo} {entry['file']}" + (f" ({len(entry['tests'])} tests)" if entry["tests"] else "")
        out.append(Result(f"unit {repo} {entry['file'].rsplit('/', 1)[-1]} {'/'.join(entry['bugs'])}", layer_of(entry),
                          repo, title, tuple(entry["bugs"]), status, detail))
    return out


def run(ctx, repos: list[str] | None = None, log=None, own_reports: list[Path] | None = None,
        bugs: list[str] | None = None) -> list[Result]:
    """The registry's fixes, repository by repository. `own_reports`: the JUnit reports of this
    repository's suites (./bench offline runs them for layers 3, 5 and 6); without them this
    repository's entries are left out."""
    folder = ctx.settings.work / "bench" / "_units"
    folder.mkdir(parents=True, exist_ok=True)
    groups: dict[str, list[dict]] = {}
    for entry in entries():
        if repos and entry["repo"] not in repos:
            continue
        if bugs and not set(bugs) & set(entry["bugs"]):
            continue
        groups.setdefault(entry["repo"], []).append(entry)
    results = []
    for repo, group in groups.items():
        if repo == "kid2-spot-benchmark":
            if own_reports is not None:
                results += run_repo(ctx, repo, group, folder, reports=own_reports)
            continue
        if log:
            log(f"unit tests of {repo} ({len({e['file'] for e in group})} files, "
                f"{len({b for e in group for b in e['bugs']})} IDs) ...")
        results += run_repo(ctx, repo, group, folder)
    return results
