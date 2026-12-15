#!/usr/bin/env python3
"""Import every SPOT repository into one repository (dw-innovation/SPOT), and keep it in sync until the old ones are
archived.

    python3 tools/monorepo/import.py import --dest DIR --readme FILE [--work DIR] [--spot-url URL]
    python3 tools/monorepo/import.py sync   [--repo DIR] [--work DIR] [--only NAME ...] [--dry-run]
    (both also take --source-base: GitHub's dw-innovation by default, or a folder of clones, for tests)
    python3 tools/monorepo/import.py verify [--repo DIR] [--rev REV]

import  clones SPOT's `main` into DIR on a branch `mono/00-import` and builds on it:
        1. one commit removes the submodules, `.gitmodules` and the umbrella's submodule sync workflow;
        2. for each repository in REPOS, its `main` is cloned, rewritten into its folder with
           `git filter-repo --to-subdirectory-filter` (every commit, author and date kept) and merged with
           `--allow-unrelated-histories`, one merge commit per repository;
        3. one commit moves the folders' workflows to `.github/workflows/<folder>-<name>.yml` with path filters and
           the folder as working directory, writes the root README (from --readme), an empty CODEOWNERS, this tool and
           `tools/monorepo/sources.json` (each repository's imported `main` and its tree).
sync    re-imports commits that landed in an old repository's `main` since. filter-repo is deterministic (same
        version, same options), so the commits already imported get the same ids and only new ones arrive, as one
        merge per repository; a repository with nothing new is left alone. A folder's own `.github/workflows/`
        never comes back (GitHub runs only the root's): a change to it that git carries into the root copy (rename
        detection) is named in the merge message, and one it cannot carry is left out and named, to port by hand.
verify  checks that each folder's tree equals its repository's imported `main` tree (from sources.json), apart from
        the workflows moved to the root.

Standard library only; needs git and uv (for `uvx git-filter-repo`, pinned below). Network: clones from GitHub.
To re-run `import` from scratch, pass the current root README.md as --readme.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

FILTER_REPO = ["uvx", "--from", "git-filter-repo==2.47.0", "git-filter-repo"]
SPOT_URL = "git@github.com:dw-innovation/SPOT.git"
BRANCH = "mono/00-import"
IDENTITY = ("dendelyne", "23077479+dendelyne@users.noreply.github.com")
ORG = "dw-innovation"

# name on GitHub -> folder in SPOT (decision 1 of the monorepo plan: the umbrella's submodule paths where they exist)
REPOS = [
    ("SPOT-frontend", "frontend"),
    ("SPOT-chat-api", "apis/chatapi"),
    ("SPOT-central-nlp-api", "apis/kid2-spot-central-nlp-api"),
    ("SPOT-osm-query-api", "apis/osmquery"),
    ("SPOT-osm-tag-search-api", "apis/osmtagsearch"),
    ("SPOT-data-generation", "data_and_training/datageneration"),
    ("unsloth-training", "data_and_training/unsloth-training"),
    ("SPOT-analytics", "analytics"),
    ("SPOT-osm-editor", "editor"),
    ("SPOT-benchmark", "benchmark"),
    ("SPOT-osm2pgsql-docker", "infra/osm2pgsql"),
]
UMBRELLA_DROPPED = [".github/workflows/sync-submodules.yml"]  # decision 5: submodule pointers no longer exist
SOURCES = "tools/monorepo/sources.json"
WORKFLOWS = ".github/workflows"


SOURCE_BASE = f"git@github.com:{ORG}"


def url_of(name: str, base: str = SOURCE_BASE) -> str:
    """Where a repository's main is cloned from: GitHub, or a folder of clones named like the repositories."""
    return f"{base}/{name}.git" if re.match(r"^(git@|https://|ssh://)", base) else str(Path(base) / name)


def git(*args: str, cwd: Path | str | None = None, check: bool = True, capture: bool = True) -> str:
    env = dict(os.environ, GIT_AUTHOR_NAME=IDENTITY[0], GIT_AUTHOR_EMAIL=IDENTITY[1],
               GIT_COMMITTER_NAME=IDENTITY[0], GIT_COMMITTER_EMAIL=IDENTITY[1])
    proc = subprocess.run(["git", *args], cwd=cwd, env=env, text=True,
                          stdout=subprocess.PIPE if capture else None, stderr=subprocess.PIPE if capture else None)
    if check and proc.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed in {cwd}:\n{proc.stderr or ''}{proc.stdout or ''}")
    return (proc.stdout or "").strip()


def log(msg: str) -> None:
    print(msg, flush=True)


# ---------------------------------------------------------------- the rewrite of one repository


def filtered_clone(name: str, folder: str, work: Path, base: str) -> tuple[Path, str, str]:
    """A fresh clone of `name`'s main, rewritten into `folder`. Returns (path, source main commit, source main tree)."""
    dest = work / name
    if dest.exists():
        shutil.rmtree(dest)
    git("clone", "--quiet", "--single-branch", "--branch", "main", "--no-tags", url_of(name, base), str(dest))
    commit = git("rev-parse", "main", cwd=dest)
    tree = git("rev-parse", "main^{tree}", cwd=dest)
    proc = subprocess.run([*FILTER_REPO, "--to-subdirectory-filter", folder, "--force", "--quiet"], cwd=dest,
                          text=True, capture_output=True)
    if proc.returncode != 0:
        raise SystemExit(f"filter-repo failed for {name}:\n{proc.stderr}{proc.stdout}")
    if git("rev-parse", f"main:{folder}", cwd=dest) != tree:
        raise SystemExit(f"{name}: the rewritten tree differs from main's tree")
    return dest, commit, tree


# ---------------------------------------------------------------- the workflows (decision 5)


def _once(text: str, old: str, new: str, what: str) -> str:
    if text.count(old) != 1:
        raise SystemExit(f"workflow {what}: expected exactly one {old!r}, found {text.count(old)}; port it by hand")
    return text.replace(old, new)


def root_workflow(name: str, folder: str, fname: str, text: str) -> tuple[str, str]:
    """The root copy of a folder's workflow: (root file name, text)."""
    slug = folder.replace("/", "-")
    target = f"{slug}-{fname}"
    what = f"{folder}/{WORKFLOWS}/{fname}"
    paths = f"    paths: ['{folder}/**', '{WORKFLOWS}/{target}']\n"
    # path filters under push and pull_request (tag pushes ignore path filters, as GitHub documents)
    out, in_on = [], False
    for line in text.splitlines(keepends=True):
        out.append(line)
        if re.match(r"^on:\s*$", line):
            in_on = True
            continue
        if in_on and re.match(r"^\S", line):
            in_on = False
        if in_on and re.match(r"^  (push|pull_request):\s*$", line):
            out.append(paths)
    text = "".join(out)
    if text.count(paths) == 0:
        raise SystemExit(f"workflow {what}: no push or pull_request trigger found; port it by hand")
    m = re.search(r"^name: (.+)$", text, re.M)
    if not m:
        raise SystemExit(f"workflow {what}: no name")
    text = text.replace(m.group(0), f"name: {m.group(1)} ({folder})", 1)
    defaults = f"defaults:\n  run:\n    working-directory: {folder}\n\n"
    text = _once(text, "\njobs:\n", f"\n{defaults}jobs:\n", what)

    if "docker/build-push-action" in text:
        # the same ghcr image name as before the move (metadata-action lowercases it)
        text = _once(text, "images: ghcr.io/${{ github.repository }}", f"images: ghcr.io/{ORG}/{name.lower()}", what)
        text = _once(text, "context: .\n", f"context: {folder}\n", what)
    if "pnpm/action-setup" in text:
        text = _once(text, "      - uses: pnpm/action-setup@v4\n",
                     f"      - uses: pnpm/action-setup@v4\n        with:\n"
                     f"          package_json_file: {folder}/package.json\n", what)
        text = _once(text, "node-version-file: .nvmrc\n", f"node-version-file: {folder}/.nvmrc\n", what)
        text = _once(text, "          cache: pnpm\n",
                     f"          cache: pnpm\n          cache-dependency-path: {folder}/pnpm-lock.yaml\n", what)
    if "path: kid2-spot-benchmark" in text:
        # the benchmark checked itself out into a folder of its own name; now the whole repository is checked out
        text = _once(text, "\n        with:\n          path: kid2-spot-benchmark\n", "\n", what)
        text = _once(text, "working-directory: kid2-spot-benchmark\n", f"working-directory: {folder}\n", what)
    if "      LODESTAR_WORK: ${{ runner.temp }}/work\n" in text:
        # GitHub refuses the runner context in a job's env (the job failed on SPOT-benchmark's main since 30 Nov,
        # as actionlint says): the same folder is set in a step instead
        text = _once(text, "      LODESTAR_WORK: ${{ runner.temp }}/work\n", "", what)
        # (after the checkout: before it, the working directory does not exist yet)
        text = _once(text, "      - name: uv (", "      - name: LODESTAR_WORK in the runner's temp folder\n"
                     "        run: echo \"LODESTAR_WORK=$RUNNER_TEMP/work\" >> \"$GITHUB_ENV\"\n\n      - name: uv (", what)
    return target, text


def move_workflows(repo: Path) -> list[str]:
    moved = []
    for name, folder in REPOS:
        wf = repo / folder / WORKFLOWS
        if not wf.is_dir():
            continue
        for f in sorted(wf.iterdir()):
            if f.suffix not in (".yml", ".yaml"):
                raise SystemExit(f"{f}: not a workflow; move it by hand")
            target, text = root_workflow(name, folder, f.name, f.read_text())
            if (repo / WORKFLOWS / target).exists():
                raise SystemExit(f"{WORKFLOWS}/{target} exists already")
            (repo / WORKFLOWS).mkdir(parents=True, exist_ok=True)
            (repo / WORKFLOWS / target).write_text(text)
            git("rm", "--quiet", str(f.relative_to(repo)), cwd=repo)
            git("add", f"{WORKFLOWS}/{target}", cwd=repo)
            moved.append(f"{folder}/{WORKFLOWS}/{f.name} -> {WORKFLOWS}/{target}")
        if (repo / folder / ".github").exists() and git("ls-files", f"{folder}/.github", cwd=repo):
            raise SystemExit(f"{folder}/.github holds more than workflows; decide by hand")
    return moved


CODEOWNERS = """\
# Who reviews which folder. Left empty for the team to fill, one line per folder, for example:
#   /frontend/        <owners>
#   /apis/chatapi/    <owners>
"""


# ---------------------------------------------------------------- import


def cmd_import(args: argparse.Namespace) -> None:
    dest, work = Path(args.dest).resolve(), Path(args.work).resolve()
    readme = Path(args.readme).read_text()
    if dest.exists():
        raise SystemExit(f"{dest} exists; remove it or pick another --dest")
    work.mkdir(parents=True, exist_ok=True)
    git("clone", "--quiet", "--single-branch", "--branch", "main", args.spot_url, str(dest))
    git("checkout", "--quiet", "-b", BRANCH, cwd=dest)
    git("config", "user.name", IDENTITY[0], cwd=dest)
    git("config", "user.email", IDENTITY[1], cwd=dest)
    git("config", "commit.gpgsign", "false", cwd=dest)

    # 1. the submodules out
    gitlinks = [line.split("\t", 1)[1] for line in git("ls-files", "--stage", cwd=dest).splitlines()
                if line.startswith("160000 ")]
    for path in gitlinks:
        git("rm", "--quiet", "--cached", path, cwd=dest)
        shutil.rmtree(dest / path, ignore_errors=True)
    git("rm", "--quiet", ".gitmodules", *UMBRELLA_DROPPED, cwd=dest)
    git("commit", "--quiet", "-m", "Remove the submodules, .gitmodules and the submodule sync workflow\n\n"
        "The repositories they pointed to are imported as folders with their full history in the next commits.",
        cwd=dest)
    log(f"removed {len(gitlinks)} submodules: {', '.join(gitlinks)}")

    # 2. one merge per repository
    sources = []
    for name, folder in REPOS:
        clone, commit, tree = filtered_clone(name, folder, work, args.source_base)
        head = git("rev-parse", "main", cwd=clone)
        git("fetch", "--quiet", "--no-tags", str(clone), "main", cwd=dest)
        git("merge", "--quiet", "--no-ff", "--allow-unrelated-histories", "-m",
            f"Import {name} (main at {commit[:7]}) into {folder}/", "FETCH_HEAD", cwd=dest)
        count = git("rev-list", "--count", head, cwd=dest)
        sources.append({"name": name, "url": f"https://github.com/{ORG}/{name}", "folder": folder,
                        "main": commit, "tree": tree, "imported": head})
        log(f"{name:26} {count:>5} commits -> {folder}/")

    # 3. workflows, README, CODEOWNERS, the tool
    moved = move_workflows(dest)
    (dest / "README.md").write_text(readme)
    (dest / ".github").mkdir(exist_ok=True)
    (dest / ".github/CODEOWNERS").write_text(CODEOWNERS)
    tool = dest / "tools/monorepo"
    tool.mkdir(parents=True, exist_ok=True)
    shutil.copy2(Path(__file__).resolve(), tool / "import.py")
    (dest / SOURCES).write_text(json.dumps(sources, indent=1) + "\n")
    git("add", "README.md", ".github", "tools/monorepo", cwd=dest)
    git("commit", "--quiet", "-m", "Move the folders' workflows to the root, the README on the layout, an empty "
        "CODEOWNERS and the import tool\n\nEach workflow runs only for changes in its folder and works in it; the "
        "images keep their ghcr names.\n" + "".join(f"\n{m}" for m in moved), cwd=dest)
    for m in moved:
        log(f"moved {m}")
    log(f"done: {dest} on {BRANCH} at {git('rev-parse', '--short', 'HEAD', cwd=dest)}")


# ---------------------------------------------------------------- sync


def repo_root(arg: str | None) -> Path:
    return Path(git("rev-parse", "--show-toplevel", cwd=arg or Path(__file__).resolve().parent))


def is_ancestor(a: str, b: str, repo: Path) -> bool:
    return subprocess.run(["git", "merge-base", "--is-ancestor", a, b], cwd=repo).returncode == 0


def cmd_sync(args: argparse.Namespace) -> None:
    repo, work = repo_root(args.repo), Path(args.work).resolve()
    if git("status", "--porcelain", "--untracked-files=no", cwd=repo):
        raise SystemExit("the working tree has changes; commit or stash them first")
    sources = json.loads((repo / SOURCES).read_text())
    work.mkdir(parents=True, exist_ok=True)
    changed = []
    for src in sources:
        name, folder = src["name"], src["folder"]
        if args.only and name not in args.only:
            continue
        clone, commit, tree = filtered_clone(name, folder, work, args.source_base)
        head = git("rev-parse", "main", cwd=clone)
        git("fetch", "--quiet", "--no-tags", str(clone), "main", cwd=repo)
        fetched = git("rev-parse", "FETCH_HEAD", cwd=repo)
        if fetched != head:
            raise SystemExit(f"{name}: fetched {fetched} but the rewrite's main is {head}")
        if is_ancestor(head, "HEAD", repo):
            log(f"{name:26} nothing new (main at {commit[:7]})")
            continue
        new = int(git("rev-list", "--count", head, "^HEAD", cwd=repo))
        if not is_ancestor(src["imported"], head, repo):
            log(f"{name:26} WARNING: its main no longer contains the imported {src['imported'][:7]} (history "
                "rewritten upstream?); merging anyway")
        log(f"{name:26} {new} new commit(s) (main at {commit[:7]})")
        if args.dry_run:
            continue
        msg = f"Sync {name} (main at {commit[:7]}) into {folder}/"
        proc = subprocess.run(["git", "merge", "--quiet", "--no-ff", "--no-commit", "FETCH_HEAD"], cwd=repo,
                              text=True, capture_output=True)
        unmerged = git("diff", "--name-only", "--diff-filter=U", cwd=repo).splitlines()
        own = (f"{folder}/{WORKFLOWS}/", f"{WORKFLOWS}/{folder.replace('/', '-')}-")
        if proc.returncode != 0 and any(not p.startswith(own) for p in unmerged):
            git("merge", "--abort", cwd=repo, check=False)
            raise SystemExit(f"{name}: the merge conflicts outside its workflows: {unmerged}")
        kept = [p for p in unmerged if p.startswith(own[1])]
        for p in kept:  # the root's copy stays as it was
            git("checkout", "HEAD", "--", p, cwd=repo)
        if kept:
            msg += "\n\nKept the root's version of (the upstream change to port by hand): " + ", ".join(kept)
            log(f"{name:26} conflicting workflow change, kept the root's {', '.join(kept)}; port by hand")
        unmerged = [p for p in unmerged if p not in kept]
        # the folder's own workflows stay out: GitHub runs only the root's
        stray = git("ls-files", f"{folder}/{WORKFLOWS}", cwd=repo).splitlines()
        stray = sorted(set(stray) | set(unmerged))
        if stray:
            git("rm", "--quiet", "-f", "--ignore-unmatch", *stray, cwd=repo)
            msg += ("\n\nNot taken (port to the root's workflows by hand): " + ", ".join(stray))
            log(f"{name:26} its workflows changed, not taken; port by hand: {', '.join(stray)}")
        # git's rename detection may carry a change of the folder's workflow into its root copy: say so
        carried = git("diff", "--cached", "--name-only", "HEAD", "--", WORKFLOWS, cwd=repo).splitlines()
        if carried:
            msg += ("\n\nCarried into the root's workflows by git's rename detection (check the paths): "
                    + ", ".join(carried))
            log(f"{name:26} its workflow change went into {', '.join(carried)}; check it by hand")
        src.update(main=commit, tree=tree, imported=head)
        (repo / SOURCES).write_text(json.dumps(sources, indent=1) + "\n")
        git("add", SOURCES, cwd=repo)
        git("commit", "--quiet", "-m", msg, cwd=repo)
        changed.append(name)
    log(f"sync: {len(changed)} repositories brought new commits" + (f": {', '.join(changed)}" if changed else ""))


# ---------------------------------------------------------------- verify


def cmd_verify(args: argparse.Namespace) -> None:
    repo = repo_root(args.repo)
    sources = json.loads(git("show", f"{args.rev}:{SOURCES}", cwd=repo))
    bad = 0
    for src in sources:
        folder, tree = src["folder"], src["tree"]
        want = {line for line in git("ls-tree", "-r", tree, cwd=repo).splitlines()
                if not line.split("\t", 1)[1].startswith(f"{WORKFLOWS}/")}
        have = {line.replace(f"\t{folder}/", "\t", 1)
                for line in git("ls-tree", "-r", args.rev, "--", f"{folder}/", cwd=repo).splitlines()}
        ok = want == have
        bad += not ok
        log(f"{'ok ' if ok else 'BAD'} {folder:36} {len(have):>5} files = {src['name']} main {src['main'][:7]}"
            + ("" if ok else f" (missing {len(want - have)}, extra {len(have - want)})"))
    if bad:
        raise SystemExit(f"{bad} folders differ")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    default_work = os.environ.get("MONOREPO_WORK", str(Path.home() / ".cache/spot-monorepo"))
    i = sub.add_parser("import", help="build the monorepo from SPOT's main and every repository's main")
    i.add_argument("--dest", required=True)
    i.add_argument("--readme", required=True, help="the root README.md to write")
    i.add_argument("--work", default=default_work, help="where the rewritten clones go")
    i.add_argument("--spot-url", default=SPOT_URL)
    i.add_argument("--source-base", default=SOURCE_BASE, help="where the repositories are cloned from")
    s = sub.add_parser("sync", help="bring in commits that landed in an old repository's main since")
    s.add_argument("--repo", help="the monorepo checkout (default: the one this tool is in)")
    s.add_argument("--work", default=default_work)
    s.add_argument("--only", nargs="*", help="only these repositories (GitHub names)")
    s.add_argument("--dry-run", action="store_true", help="only count the new commits")
    s.add_argument("--source-base", default=SOURCE_BASE, help="where the repositories are cloned from")
    v = sub.add_parser("verify", help="each folder's tree against its repository's imported main")
    v.add_argument("--repo")
    v.add_argument("--rev", default="HEAD")
    a = p.parse_args()
    {"import": cmd_import, "sync": cmd_sync, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
