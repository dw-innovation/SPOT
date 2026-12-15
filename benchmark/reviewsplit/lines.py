"""The line classifier: what a reviewer has to read in a diff, and how much of it is code logic.

    python -m reviewsplit lines --base <ref> [--repo R] [--head <ref>] [--json] [--hunks] [--inventory FILE]

Every added and removed line of `git diff -U0 -M <base> <head>` gets one class (the base: see `resolve_base`):

    file classes (by path):  tests, data, docs, plans, tooling, prompt, pointer, binary, code
    line kinds inside code:  logic, comment, blank, prompt (sentences that instruct a model), ui_copy (sentences for
                             people), wordlist (regex tables and bare word lists)
    deleted_logic:           logic lines of a file that is deleted as a whole (unused code; not counted as logic)

"Lines" are added plus removed lines. Python files are read with `tokenize` (the base version for removed lines, the
head version for added ones); TypeScript, JavaScript and CSS with a line heuristic (JSX copy is found only roughly).
SQL inside Python strings counts as logic. A repository is "production" or "tooling" (see REPOS); the headline of the
plan is the `logic` lines of the production repositories.
"""
import argparse
import io
import json
import os
import re
import subprocess
import sys
import tokenize
from collections import Counter, defaultdict

KINDS = ("logic", "comment", "blank", "prompt", "ui_copy", "wordlist")
CLASSES = ("code", "tests", "data", "docs", "plans", "tooling", "prompt", "pointer", "binary")
# repository folder -> (GitHub-side name, role, base ref)
REPOS = {
    "Spot-Chatbot": ("production", "origin/main"),
    # Tilman's chat branch lacks main's 5 newer commits (his own): the base is both merged (see resolve_base)
    "kid2-spot-frontend": ("production", "origin/main+origin/feat/spot-chat-api"),
    "kid2-spot-osm-query-api": ("production", "origin/main"),
    "kid2-spot-central-nlp-api": ("production", "origin/main"),
    "kid2-spot-osm-tag-search-api": ("production", "origin/main"),
    "SPOT-osm-editor": ("production", "origin/main"),
    "SPOT-osm2pgsql-docker": ("production", "origin/main"),
    "kid2-spot": ("production", "origin/main"),
    "kid2-spot-benchmark": ("tooling", "origin/main"),
    "kid2-spot-analytics": ("tooling", "origin/main"),
    "kid2-spot-datageneration": ("tooling", "origin/main"),
}

# .lua: the osm2pgsql import style (data/filter.lua); .svelte: the editor's pages
CODE_EXT = {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".css", ".scss", ".sql", ".sh", ".html",
            ".lua", ".svelte"}
DATA_EXT = {".json", ".jsonl", ".csv", ".tsv", ".xlsx", ".xls", ".parquet", ".geojson", ".gz", ".png", ".jpg", ".jpeg",
            ".svg", ".ico", ".woff", ".woff2", ".pdf", ".lock", ".sha256", ".pbf", ".webp", ".gif"}
DATA_NAMES = {"package-lock.json", "pnpm-lock.yaml", "uv.lock", "yarn.lock", "poetry.lock"}
PROMPT_FILES = {"example_bank.yaml", "prompt.txt"}
# scripts at the root of a production repository that measure or release, not serve (the chat's)
ROOT_TOOLING = {"release_gate.py", "run_testsets.py", "evaluate.py", "guard_eval.py", "log_summary.py",
                "benchmark_report.py"}
PROMPT_PY = re.compile(r"(prompt|descriptor|tools?|hint|nudge|examples?|policy|safeguard)", re.I)


def file_class(path, repo_role="production"):
    """The class of a whole file from its path alone."""
    p = path.replace("\\", "/")
    name = p.rsplit("/", 1)[-1]
    ext = os.path.splitext(name)[1].lower()
    parts = p.split("/")
    if p.startswith("data/work/"):
        return "plans"
    if name in PROMPT_FILES or name.endswith(".prompt"):
        return "prompt"
    if name in DATA_NAMES:
        return "data"
    if re.search(r"(^|/)(tests?|__tests__|spec)(/|$)", p) or re.match(r"(test_.*|.*_test|conftest)\.py$", name) \
            or re.search(r"\.(test|spec)\.[jt]sx?$", name):
        if ext in CODE_EXT or ext == ".py":
            return "tests"
        return "data"  # fixtures under tests/
    if "fixtures" in parts or "testsets" in parts or "fixture" in name:
        return "data"
    if ext == ".md" or ext == ".rst" or (parts[0] == "docs" and ext in (".txt", ".md")):
        if re.search(r"(^|/)docs/[^/]*plan[^/]*\.md$", p) or re.search(r"(^|/)docs/.*(plan|notes?)/", p):
            return "plans"
        return "docs"
    if parts[0] == "docs":
        return "docs"
    if ext in DATA_EXT:
        return "data"
    if parts[0] == "data" and ext not in CODE_EXT:
        return "data"
    if repo_role == "tooling":
        return "tooling"
    if len(parts) == 1 and name in ROOT_TOOLING:
        return "tooling"
    if parts[0] in ("bundle_lab", "scripts", ".github", "deploy") or name in ("Dockerfile", "docker-compose.yml",
                                                                             "bench.yml") \
            or ext in (".yml", ".yaml", ".toml", ".cfg", ".ini", ".txt", ".env", ".example") or name.startswith(".") \
            or name.startswith("Dockerfile") or name.startswith("docker-compose"):
        # yaml in production is config: tooling unless it is a code-free setting file read by the service
        return "tooling"
    if ext in CODE_EXT or ext == "":
        return "code"
    return "data"


# ---------------------------------------------------------------- Python

_SENTENCE = re.compile(r"[A-Za-zÀ-ɏ]{2,}[ ,.;:!?'’-]+[A-Za-zÀ-ɏ]{2,}[ ,.;:!?'’-]+[A-Za-zÀ-ɏ]{2,}")
_REGEXY = re.compile(r"[|\\]|\(\?|\[\^|\]\+|\.\*|\\b|\\s|\\d")
_SQL = re.compile(r"\b(select\b.+\bfrom|insert\s+into|create\s+(unique\s+)?(table|index|extension|temp)|"
                  r"update\s+\w+\s+set|delete\s+from|alter\s+table|drop\s+(table|index)|\bjoin\s+\w+\s+on\b)", re.I | re.S)


def _string_value(tok):
    s = tok.string
    m = re.match(r"^[rRbBuUfF]*('''|\"\"\"|'|\")", s)
    if not m:
        return s
    q = m.group(1)
    return s[m.end():-len(q)] if len(s) >= m.end() + len(q) else ""


def _text_kind(val, path):
    """A string's kind: 'logic' (SQL, identifiers), 'wordlist', 'prompt' or 'ui_copy' (a sentence)."""
    v = val.strip()
    if not v:
        return "blank"
    if _SQL.search(v):
        return "logic"
    if _REGEXY.search(v) and not _SENTENCE.search(v):
        return "wordlist"
    if re.fullmatch(r"\s*[^,.!?]{1,30}(,\s*[^,.!?]{1,30}){2,}\s*", v) and all(len(x.split()) <= 2 for x in v.split(",")):
        return "wordlist"
    if _SENTENCE.search(v):
        name = path.rsplit("/", 1)[-1]
        return "prompt" if PROMPT_PY.search(name) else "ui_copy"
    if re.fullmatch(r"[\wÀ-ɏ '’|,/.-]{2,}", v) and (" " in v or "|" in v or "," in v):
        return "wordlist"
    return "logic"


def classify_python(text, path=""):
    """One kind per line (index 0 = line 1)."""
    lines = text.split("\n")
    n = len(lines)
    kinds = [None] * n
    for i, ln in enumerate(lines):
        if not ln.strip():
            kinds[i] = "blank"
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return classify_generic(text, path, hash_comments=True)
    per_line = defaultdict(list)  # line -> [(kind, tok)]
    skip = {tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER, tokenize.ENCODING}
    prev_sig = None  # the previous significant token type/string to spot docstrings
    stmt_start = True
    for tok in toks:
        if tok.type in skip:
            if tok.type in (tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT):
                stmt_start = True
            continue
        if tok.type == tokenize.COMMENT:
            for ln in range(tok.start[0], tok.end[0] + 1):
                per_line[ln].append(("comment", tok))
            continue
        if tok.type == tokenize.STRING:
            if stmt_start and _is_alone(tok, toks):
                kind = "comment"  # a docstring or a bare string statement
            else:
                kind = ("str", _string_value(tok))
            for ln in range(tok.start[0], tok.end[0] + 1):
                per_line[ln].append((kind, tok))
            stmt_start = False
            continue
        if tok.type == tokenize.OP and tok.string in "([{,:)]}" and not stmt_start:
            per_line[tok.start[0]].append(("punct", tok))
        else:
            per_line[tok.start[0]].append(("code", tok))
        stmt_start = False
    for ln, items in per_line.items():
        if kinds[ln - 1] == "blank":
            continue
        kinds_here = [k for k, _ in items]
        if any(k == "code" for k in kinds_here):
            kinds[ln - 1] = "logic"
        elif all(k == "comment" for k in kinds_here):
            kinds[ln - 1] = "comment"
        else:
            strs = [t for k, t in items if isinstance(k, tuple)]
            if not strs:
                kinds[ln - 1] = "logic" if "punct" in kinds_here else "comment"
            else:
                # a line with only strings (and punctuation): its text decides; a continuation line of a
                # multi-line string takes the whole string's kind
                tk = [_text_kind(_whole(t, ln), path) for t in strs]
                pick = Counter(tk).most_common(1)[0][0]
                kinds[ln - 1] = pick if pick != "blank" else "blank"
    for i in range(n):
        if kinds[i] is None:
            kinds[i] = "logic"
    return kinds


def _whole(tok, ln):
    """The text of the string token seen on line ln (a triple-quoted one has many lines)."""
    if tok.start[0] == tok.end[0]:
        return _string_value(tok)
    return _string_value(tok)


def _is_alone(tok, toks):
    """True when the string token is a whole statement (a docstring), not an operand or an argument."""
    idx = None
    for i, t in enumerate(toks):
        if t is tok:
            idx = i
            break
    if idx is None:
        return False
    j = idx + 1
    while j < len(toks) and toks[j].type == tokenize.STRING:
        j += 1  # implicit concatenation
    nxt = toks[j] if j < len(toks) else None
    return nxt is None or nxt.type in (tokenize.NEWLINE, tokenize.NL, tokenize.COMMENT, tokenize.ENDMARKER)


# ---------------------------------------------------------------- TypeScript, JavaScript, CSS, shell, SQL, others

_JSX_TEXT = re.compile(r"^[A-Za-zÀ-ɏ][^<>{}=;`$]*[A-Za-zÀ-ɏ.!?:,)]$")
_STR_ONLY = re.compile(r"""^\s*(?:[A-Za-z_$][\w$]*\s*:\s*)?(['"`])(.+)\1[,;]?\s*$""")
_REGEX_LITERAL = re.compile(r"/(?:[^/\\\n]|\\.)+/[gimsuy]*")


def classify_generic(text, path="", hash_comments=False):
    ext = os.path.splitext(path)[1].lower()
    tsx = ext in (".tsx", ".jsx", ".svelte")
    sqlish = ext in (".sql", ".lua")  # both comment with --
    shellish = ext in (".sh",) or hash_comments
    kinds = []
    in_block = False
    for raw in text.split("\n"):
        s = raw.strip()
        if not s:
            kinds.append("blank")
            continue
        if in_block:
            kinds.append("comment")
            if "*/" in s:
                in_block = False
            continue
        if s.startswith("/*"):
            kinds.append("comment")
            if "*/" not in s:
                in_block = True
            continue
        if s.startswith("//") or s.startswith("*") and not s.startswith("*/ ") and tsx is not None and s[:2] in ("* ", "*/") \
                or (shellish and s.startswith("#")) or (sqlish and s.startswith("--")) or s.startswith("{/*") \
                or (s.startswith("<!--") and s.endswith("-->")):
            kinds.append("comment")
            continue
        m = _STR_ONLY.match(s)
        if m:
            kinds.append(_text_kind(m.group(2), path) if " " in m.group(2) or "|" in m.group(2) else "logic")
            continue
        if _REGEX_LITERAL.search(s) and s.count("|") >= 3:
            kinds.append("wordlist")
            continue
        if tsx and _JSX_TEXT.match(s) and len(s.split()) >= 3 and not re.match(
                r"^(import|export|return|const|let|var|function|if|else|for|while|case|type|interface)\b", s):
            kinds.append("ui_copy")
            continue
        kinds.append("logic")
    return kinds


def classify_text(text, path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".py":
        return classify_python(text, path)
    return classify_generic(text, path)


# ---------------------------------------------------------------- git

def git(repo, *args, check=True):
    r = subprocess.run(["git", "-c", "core.quotePath=false", "-C", repo, *args], capture_output=True)
    if check and r.returncode != 0:
        raise RuntimeError("git %s: %s" % (" ".join(args), r.stderr.decode("utf-8", "replace")[:300]))
    return r.stdout.decode("utf-8", "replace")


def show(repo, ref, path):
    r = subprocess.run(["git", "-C", repo, "show", "%s:%s" % (ref, path)], capture_output=True)
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""


_HDR = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_diff(patch):
    """Yield dicts per file: old, new, status, binary, hunks [(old_start, old_n, new_start, new_n)]."""
    files, cur = [], None
    for ln in patch.split("\n"):
        if ln.startswith("diff --git "):
            cur = {"old": None, "new": None, "status": "M", "binary": False, "hunks": [], "gitlink": False}
            files.append(cur)
        elif cur is None:
            continue
        elif ln.startswith("new file mode"):
            cur["status"] = "A"
            if ln.endswith("160000"):
                cur["gitlink"] = True
        elif ln.startswith("deleted file mode"):
            cur["status"] = "D"
            if ln.endswith("160000"):
                cur["gitlink"] = True
        elif ln.startswith("rename from "):
            cur["old"] = ln[12:]
            cur["status"] = "R"
        elif ln.startswith("rename to "):
            cur["new"] = ln[10:]
        elif ln.startswith("--- "):
            p = ln[4:].split("\t")[0]
            if p != "/dev/null":
                cur["old"] = p[2:] if p.startswith("a/") else p
        elif ln.startswith("+++ "):
            p = ln[4:].split("\t")[0]
            if p != "/dev/null":
                cur["new"] = p[2:] if p.startswith("b/") else p
        elif ln.startswith("Binary files") or ln.startswith("GIT binary patch"):
            cur["binary"] = True
        elif ln.startswith("index ") and ln.rstrip().endswith(" 160000"):
            cur["gitlink"] = True
        elif ln.startswith("old mode") or ln.startswith("new mode"):
            pass
        elif ln.startswith("@@"):
            m = _HDR.match(ln)
            if m:
                cur["hunks"].append((int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1),
                                     int(m.group(3)), int(m.group(4) if m.group(4) is not None else 1)))
    return files


def new_counter():
    return {k: 0 for k in KINDS + ("deleted_logic",)}


def resolve_base(repo, base, head="HEAD"):
    """The tree or commit the change set is diffed against, and the refs it holds (for `git log`/`blame` ranges).

    "A+B": both refs merged (`git merge-tree`; a conflicted path takes A's version), e.g. the frontend's main plus
    Tilman's chat branch. A ref that is an ancestor of head: that commit (the merge base). A ref that is not (the
    benchmark's main holds rewritten copies of the work): the ref itself, so lines already on it are not ours.
    """
    refs = [r for r in base.split("+") if r]
    if len(refs) == 1:
        if subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", refs[0], head]).returncode == 0:
            return git(repo, "rev-parse", refs[0] + "^{commit}").strip(), refs
        if subprocess.run(["git", "-C", repo, "rev-parse", "-q", "--verify", refs[0] + "^{commit}"],
                          capture_output=True).returncode != 0:
            raise RuntimeError("no such base: " + refs[0])
        return git(repo, "rev-parse", refs[0] + "^{commit}").strip(), refs
    tree = refs[0]
    for other in refs[1:]:
        r = subprocess.run(["git", "-C", repo, "merge-tree", "--write-tree", "--name-only", tree, other],
                           capture_output=True, text=True)
        out = r.stdout.split("\n")
        merged = out[0].strip()
        if r.returncode == 1:  # conflicts: the listed paths take the first ref's version
            conflicted = []
            for ln in out[1:]:
                if not ln.strip():
                    break
                conflicted.append(ln.strip())
            env = dict(os.environ, GIT_INDEX_FILE=os.path.join(git(repo, "rev-parse", "--absolute-git-dir").strip(),
                                                              "reviewsplit-base.index"))
            subprocess.run(["git", "-C", repo, "read-tree", merged], check=True, env=env)
            for path in conflicted:
                ls = git(repo, "ls-tree", refs[0], "--", path).split()
                if ls:
                    subprocess.run(["git", "-C", repo, "update-index", "--cacheinfo", "%s,%s,%s" % (ls[0], ls[2], path)],
                                   check=True, env=env)
            merged = subprocess.run(["git", "-C", repo, "write-tree"], check=True, env=env, capture_output=True,
                                    text=True).stdout.strip()
            os.unlink(env["GIT_INDEX_FILE"])
        elif r.returncode != 0:
            raise RuntimeError("merge-tree %s %s: %s" % (tree, other, r.stderr[:300]))
        tree = merged
    return tree, refs


def classify_repo(repo, base, head="HEAD", role=None, hunks=False):
    """Return (rows, base id). One row per changed file: path, class, counts per kind, hunks (optional)."""
    name = os.path.basename(os.path.abspath(repo))
    role = role or REPOS.get(name, ("production", ""))[0]
    mb, _refs = resolve_base(repo, base, head)
    patch = git(repo, "diff", "-U0", "-M", "--no-color", "--no-ext-diff", mb, head)
    rows = []
    for f in parse_diff(patch):
        path = f["new"] or f["old"]
        if path is None:
            continue
        cls = "pointer" if f["gitlink"] else file_class(path, role)
        if f["binary"]:
            cls = cls if cls != "code" else "binary"
        row = {"repo": name, "path": path, "old_path": f["old"] if f["old"] != path else None, "status": f["status"],
               "class": cls, "added": 0, "removed": 0, "kinds": new_counter(), "hunks": []}
        old_text = new_text = None
        classify_lines = cls in ("code", "tooling", "tests") and not f["binary"]
        if classify_lines:
            if f["status"] != "A" and f["old"]:
                old_text = show(repo, mb, f["old"])
            if f["status"] != "D":
                new_text = show(repo, head, path)
        old_k = classify_text(old_text, f["old"] or path) if old_text is not None else None
        new_k = classify_text(new_text, path) if new_text is not None else None
        # re-read the hunk bodies so each line is counted at its own version
        for (os_, on, ns, nn) in f["hunks"]:
            h = {"old": [os_, on], "new": [ns, nn], "kinds": new_counter()}
            for off in range(on):
                _count(h["kinds"], cls, old_k, os_ - 1 + off if on else None, f, removed=True)
            for off in range(nn):
                _count(h["kinds"], cls, new_k, ns - 1 + off, f, removed=False)
            row["added"] += nn
            row["removed"] += on
            for k, v in h["kinds"].items():
                row["kinds"][k] += v
            if hunks:
                row["hunks"].append(h)
        if f["binary"] and not f["hunks"]:
            row["binary"] = True
        rows.append(row)
    return rows, mb


def _count(into, cls, kinds, idx, f, removed):
    if cls not in ("code", "tooling", "tests"):
        return  # other classes: lines are counted only as added and removed
    if kinds is None or idx is None or idx >= len(kinds) or idx < 0:
        k = "logic"
    else:
        k = kinds[idx]
    if cls == "code" and k == "logic" and f["status"] == "D":
        k = "deleted_logic"
    into[k] += 1


def summarize(rows):
    """Totals per class and, for code files, per kind."""
    out = {"by_class": defaultdict(lambda: {"added": 0, "removed": 0, "lines": 0}), "code_kinds": new_counter(),
           "tooling_kinds": new_counter(), "tests_kinds": new_counter(), "files": len(rows)}
    for r in rows:
        c = out["by_class"][r["class"]]
        c["added"] += r["added"]
        c["removed"] += r["removed"]
        c["lines"] += r["added"] + r["removed"]
        target = {"code": "code_kinds", "tooling": "tooling_kinds", "tests": "tests_kinds"}.get(r["class"])
        if target:
            for k, v in r["kinds"].items():
                out[target][k] += v
    out["by_class"] = dict(out["by_class"])
    return out


STEP_RE = re.compile(r"\b(?:[A-Z]{2,5}\d+[a-z]?|CAP-c\d+[a-z]?|RL\d+-[A-Za-z0-9-]+|R\d-[A-Za-z0-9-]+|[A-Z]{1,3}\d+-[A-Za-z0-9-]+)\b")


def commits_for(repo, base, head, *paths):
    """The commits on head and not on the base refs ("A+B" or one ref) that touch the paths, and their step ids."""
    nots = ["^" + r for r in base.split("+") if r]
    out = git(repo, "log", "--no-merges", "--format=%h%x09%s", head, *nots, "--", *paths, check=False)
    commits, steps = [], []
    for ln in out.splitlines():
        h, _, s = ln.partition("\t")
        commits.append(h)
        lead = re.match(r"^([A-Za-z0-9._-]+)(?:\s+to\s+([A-Za-z0-9._-]+))?\s*[:(]", s)
        found = []
        if lead:
            found += [g for g in lead.groups() if g]
        found += STEP_RE.findall(s[:160])
        for x in found:
            if x not in steps:
                steps.append(x)
    return commits, steps


def inventory_rows(repo, base, head="HEAD", role=None):
    rows, mb = classify_repo(repo, base, head, role, hunks=False)
    for r in rows:
        r["commits"], r["steps"] = commits_for(repo, base, head, *[p for p in (r["path"], r["old_path"]) if p])
        r.pop("hunks", None)
        r["lines"] = r["added"] + r["removed"]
        r["base"] = base
        r["merge_base"] = mb
    return rows


def default_root():
    here = os.path.dirname(os.path.abspath(__file__))
    return os.environ.get("LODESTAR_ROOT") or os.path.dirname(os.path.dirname(here))  # the folder beside the benchmark


def repo_path(name, root):
    if name == "Spot-Chatbot":
        cand = os.path.join(os.path.dirname(root), "Spot-Chatbot")
        return cand if os.path.isdir(cand) else os.path.join(root, name)
    return os.path.join(root, name)


def main(argv):
    ap = argparse.ArgumentParser(prog="reviewsplit lines", description=__doc__.split("\n")[0])
    ap.add_argument("--base", help="base ref (default: the repository's base of REPOS)")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--repo", action="append", help="repository folder name (repeatable; default all of REPOS)")
    ap.add_argument("--path", help="a repository path (with --repo given once; default: next to the benchmark)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--hunks", action="store_true", help="per-hunk kinds in the JSON rows")
    ap.add_argument("--inventory", help="write one JSON row per changed file to this file")
    a = ap.parse_args(argv)
    root = default_root()
    names = a.repo or list(REPOS)
    all_rows, report = [], {}
    for name in names:
        path = a.path if (a.path and len(names) == 1) else repo_path(name, root)
        role, dbase = REPOS.get(name, ("production", "origin/main"))
        base = a.base or dbase
        if a.inventory:
            rows = inventory_rows(path, base, a.head, role)
            mb = rows[0]["merge_base"] if rows else ""
        else:
            rows, mb = classify_repo(path, base, a.head, role, hunks=a.hunks)
        all_rows += rows
        report[name] = {"role": role, "base": base, "merge_base": mb, **summarize(rows)}
    if a.inventory:
        with open(a.inventory, "w") as fh:
            for r in all_rows:
                fh.write(json.dumps(r, sort_keys=True) + "\n")
    if a.json:
        print(json.dumps({"repos": report, "rows": all_rows if a.hunks else None}, indent=1, default=dict))
        return 0
    print("%-30s %-10s %8s %8s %8s %8s %8s %8s %8s" % ("repository", "role", "logic", "comment", "prompt", "uicopy",
                                                         "wordlist", "tests", "data"))
    for name, r in report.items():
        ck = r["code_kinds"]
        bc = r["by_class"]
        print("%-30s %-10s %8d %8d %8d %8d %8d %8d %8d" % (
            name, r["role"], ck["logic"] + (r["tooling_kinds"]["logic"] if r["role"] == "tooling" else 0),
            ck["comment"], ck["prompt"], ck["ui_copy"], ck["wordlist"], bc.get("tests", {}).get("lines", 0),
            bc.get("data", {}).get("lines", 0)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
