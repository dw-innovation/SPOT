"""The change map: every hunk of the change set in exactly one change.

    python -m reviewsplit changes hunks [--repo R] --out HUNKS.jsonl [--commits COMMITS.jsonl]
    python -m reviewsplit changes map --hunks HUNKS.jsonl --commits COMMITS.jsonl --groups GROUPS.yaml --out CHANGES.yaml
    python -m reviewsplit changes check CHANGES.yaml --hunks HUNKS.jsonl

`hunks` lists every hunk of `git diff -U0 -M <base> HEAD` per repository (the bases of `lines.REPOS`, resolved by
`lines.resolve_base`) with its line kinds and the commits its lines come from: an added line from `git blame` on head
(the base refs excluded), a removed line from `git blame --reverse` (the last commit that still had it, then the next
commit on the way to head that touched the file). `--commits` writes the commits on head and not on the base: hash,
date, subject, the step ids it names.

`map` puts each hunk into one change. A commit belongs to the change whose `match` rule in GROUPS.yaml (a regex on the
commit subject, first match wins, per repository or for all) fits; a hunk goes to the change most of its lines come
from; the other changes of a mixed hunk are recorded on the hunk (`also`) and become dependencies (the later change
depends on the earlier one, in history order): `depends_on` when the shared hunk holds code logic, `soft_after` when it
holds only comments, tests, docs, data or tooling (a builder can take such a hunk apart). A hunk whose lines have no commit (a merge's resolution) takes its file's
main change. Plans and the other excluded paths go to the change `<repo>:excluded`.

`check` proves that every hunk of HUNKS.jsonl is in exactly one change of CHANGES.yaml and that every dependency
names an existing change.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict

from . import lines as L

BLAME_MAX_LINES = 30000  # bigger files take their commits from `git log` (data files)


def _commit_rows(repo, refs, head):
    nots = ["^" + r for r in refs]
    out = L.git(repo, "log", "--format=%H%x09%h%x09%P%x09%aI%x09%s", head, *nots)
    rows = []
    lines_ = out.splitlines()
    for n, ln in enumerate(lines_):
        full, short, parents, date, subj = ln.split("\t", 4)
        lead = re.match(r"^([A-Za-z0-9._+-]+)(?:\s+to\s+([A-Za-z0-9._-]+))?(?:\s*\([^)]*\))?\s*[:(,]", subj)
        steps = [x for g in (lead.groups() if lead else ()) if g for x in g.split("+") if x]
        for x in L.STEP_RE.findall(subj[:160]):
            if x not in steps:
                steps.append(x)
        rows.append({"commit": full, "short": short, "merge": len(parents.split()) > 1, "date": date,
                     "seq": len(lines_) - n, "subject": subj, "steps": steps})  # seq: 1 = the oldest (git log order)
    return rows


def _blame(repo, refs, head, path, reverse_from=None):
    """Line number (1-based) -> full commit hash, from porcelain blame (None for boundary lines)."""
    if reverse_from:
        args = ["blame", "--porcelain", "--reverse", "%s..%s" % (reverse_from, head), "--", path]
    else:
        args = ["blame", "--porcelain", *["^" + r for r in refs], head, "--", path]
    out = L.git(repo, *args, check=False)
    res, boundary, cur = {}, set(), None
    for ln in out.split("\n"):
        m = re.match(r"^([0-9a-f]{40}) (\d+) (\d+)", ln)
        if m:
            cur = (m.group(1), int(m.group(3)))  # the line in the annotated file (START with --reverse)
            res[cur[1]] = cur[0]
        elif ln == "boundary" and cur:
            boundary.add(cur[0])
    if reverse_from:  # the start itself is the boundary there: the line was last seen in it
        return res
    return {k: (None if v in boundary else v) for k, v in res.items()}


def _start_for(repo, refs, base_id, head, old_path):
    """A commit on head's history that holds the base's version of old_path (for the reverse blame), or None."""
    want = L.git(repo, "rev-parse", "-q", "--verify", "%s:%s" % (base_id, old_path), check=False).strip()
    if not want:
        return None
    for r in refs:
        mb = L.git(repo, "merge-base", r, head, check=False).strip()
        for cand in (r, mb):
            if not cand:
                continue
            if subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", cand, head]).returncode != 0:
                continue
            if L.git(repo, "rev-parse", "-q", "--verify", "%s:%s" % (cand, old_path), check=False).strip() == want:
                return cand
    return None


_next_cache = {}


def _remover(repo, head, last, path):
    """The first commit after `last` on the way to head that touches path (the one that removed the line)."""
    key = (repo, last, path)
    if key not in _next_cache:
        out = L.git(repo, "rev-list", "--reverse", "--ancestry-path", "%s..%s" % (last, head), "--", path,
                    check=False).split()
        _next_cache[key] = out[0] if out else None
    return _next_cache[key]


def hunks_for_repo(repo, base, head="HEAD", role=None):
    name = os.path.basename(os.path.abspath(repo))
    base_id, refs = L.resolve_base(repo, base, head)
    rows, _ = L.classify_repo(repo, base, head, role, hunks=True)
    head_full = L.git(repo, "rev-parse", head).strip()
    out = []
    for r in rows:
        path, old = r["path"], r["old_path"] or r["path"]
        file_commits = L.git(repo, "log", "--format=%H", head, *["^" + x for x in refs], "--",
                             *{path, old}, check=False).split()
        add_blame = rem_blame = {}
        nlines = sum(h["new"][1] for h in r["hunks"]) + sum(h["old"][1] for h in r["hunks"])
        big = nlines > BLAME_MAX_LINES or r["class"] in ("binary", "pointer")
        if not big and r["status"] != "D" and any(h["new"][1] for h in r["hunks"]):
            add_blame = _blame(repo, refs, head, path)
        if not big and r["status"] != "A" and any(h["old"][1] for h in r["hunks"]):
            start = _start_for(repo, refs, base_id, head, old)
            if start:
                rem_blame = _blame(repo, refs, head, old, reverse_from=start)
        for i, h in enumerate(r["hunks"]):
            os_, on = h["old"]
            ns, nn = h["new"]
            votes = Counter()
            for ln in range(ns, ns + nn):
                c = add_blame.get(ln)
                votes[c or "?"] += 1
            for ln in range(os_, os_ + on):
                last = rem_blame.get(ln)
                c = None
                if last and last != head_full:
                    c = _remover(repo, head, last, old)
                votes[c or "?"] += 1
            out.append({"repo": name, "path": path, "old_path": r["old_path"], "status": r["status"],
                        "class": r["class"], "hunk": i, "old": h["old"], "new": h["new"],
                        "kinds": {k: v for k, v in h["kinds"].items() if v}, "lines": on + nn,
                        "votes": dict(votes), "file_commits": file_commits})
        if not r["hunks"]:  # a binary file or a mode change: one pseudo hunk
            out.append({"repo": name, "path": path, "old_path": r["old_path"], "status": r["status"],
                        "class": r["class"], "hunk": 0, "old": [0, 0], "new": [0, 0], "kinds": {}, "lines": 0,
                        "votes": {}, "file_commits": file_commits})
    return out, _commit_rows(repo, refs, head)


def hunk_key(h):
    return "%s:%s#%d" % (h["repo"], h["path"], h["hunk"])


# ---------------------------------------------------------------- map

def load_yaml(path):
    import yaml
    with open(path) as fh:
        return yaml.safe_load(fh)


EXCLUDED = re.compile(r"^(data/work/|docs/[^/]*plan[^/]*\.md$|docs/.*(plan|notes?)/)")


def _title(subject):
    """A commit subject without its leading step ids, cut at about 100 characters."""
    t = re.sub(r"^[A-Za-z0-9._+-]+(?:\s+to\s+[A-Za-z0-9._-]+)?(?:\s*\([^)]*\))?\s*:\s*", "", subject)
    return t if len(t) <= 100 else t[:97].rsplit(" ", 1)[0] + " ..."


def build_map(hunks, commits, groups):
    """Return the change list (dicts) for changes.yaml.

    groups: {"changes": [{id: "repo:slug", title, class, match: [subject regex], paths: [path regex], depends_on}],
             "classes": [{repo (optional), match: regex on the change's slug, class}]}. Commits take the first change whose `match`
    fits (else `repo:<first step id>`); hunks whose path fits a change's `paths` go there whatever their commits.
    """
    rules, path_rules, gmeta = [], [], {}
    for g in groups.get("changes", []):
        gmeta[g["id"]] = g
        repo = g["id"].split(":", 1)[0]
        for pat in g.get("match", []):
            rules.append((repo, re.compile(pat), g["id"]))
        for pat in g.get("paths", []):
            path_rules.append((repo, re.compile(pat), g["id"]))
    class_rules = [(r.get("repo"), re.compile(r["match"]), r["class"]) for r in groups.get("classes", [])]
    by_commit, meta = {}, {}
    for c in commits:
        meta[(c["repo"], c["commit"])] = c
        cid = None
        for repo, rx, gid in rules:
            if repo == c["repo"] and rx.search(c["subject"]):
                cid = gid
                break
        if cid is None:
            cid = "%s:%s" % (c["repo"], (c["steps"][0] if c["steps"] else "unnamed"))
        by_commit[(c["repo"], c["commit"])] = cid

    def own(repo, c):
        return c != "?" and (repo, c) in by_commit and not meta[(repo, c)]["merge"]

    changes = {}

    def ch(cid, repo):
        if cid not in changes:
            short = cid.split(":", 1)[1]
            g = gmeta.get(cid, {})
            cls = g.get("class")
            if cls is None:
                cls = next((k for r, rx, k in class_rules if r in (None, repo) and rx.search(short)), "?")
            changes[cid] = {"id": cid, "repo": repo, "title": g.get("title"), "class": cls, "note": g.get("note"),
                            "steps": set(), "commits": set(), "hunks": [], "depends_on": set(g.get("depends_on", [])),
                            "lines": Counter(), "files": set(), "first": None, "last": None, "size": Counter(),
                            "seq": None, "soft_after": set()}
        return changes[cid]

    file_main = defaultdict(Counter)
    for h in hunks:
        for c, n in h["votes"].items():
            if own(h["repo"], c):
                file_main[(h["repo"], h["path"])][by_commit[(h["repo"], c)]] += n
    for h in hunks:
        repo = h["repo"]
        also = []
        forced = next((gid for r, rx, gid in path_rules if r == repo and rx.search(h["path"])), None)
        if forced:
            cid = forced
        elif EXCLUDED.search(h["path"]) or h["class"] == "plans":
            cid = "%s:excluded" % repo
        else:
            votes = Counter()
            for c, n in h["votes"].items():
                if own(repo, c):  # a merge's resolution ("ours" over the base's lines) is no change of its own
                    votes[by_commit[(repo, c)]] += n
            if votes:
                cid = votes.most_common(1)[0][0]
                also = sorted(x for x in votes if x != cid)
            elif file_main.get((repo, h["path"])):
                cid = file_main[(repo, h["path"])].most_common(1)[0][0]
            else:  # no line has a commit: the file's own commits
                fc = [by_commit[(repo, c)] for c in h["file_commits"] if own(repo, c)]
                cid = Counter(fc).most_common(1)[0][0] if fc else "%s:merge" % repo
        c = ch(cid, repo)
        entry = {"path": h["path"], "hunk": h["hunk"], "old": h["old"], "new": h["new"], "class": h["class"],
                 "lines": h["lines"]}
        if h["kinds"]:
            entry["kinds"] = h["kinds"]
        if also:
            entry["also"] = also
        c["hunks"].append(entry)
        c["files"].add(h["path"])
        if h["class"] == "code":
            c["lines"].update(h["kinds"])
        else:
            c["lines"][h["class"]] += h["lines"]
            if h["class"] == "tooling":
                c["lines"]["tooling_logic"] += h["kinds"].get("logic", 0)
        for c_hash, n in h["votes"].items():
            if own(repo, c_hash):
                changes[cid]["size"][c_hash] += n
        for a in also:
            ch(a, repo)
    for (repo, c_hash), cid in by_commit.items():
        if cid in changes and not meta[(repo, c_hash)]["merge"]:
            m = meta[(repo, c_hash)]
            x = changes[cid]
            x["commits"].add(c_hash)
            x["steps"].update(m["steps"])
            x["first"] = min(filter(None, [x["first"], m["date"]]))
            x["last"] = max(filter(None, [x["last"], m["date"]]))
            x["seq"] = min(filter(None, [x["seq"], m.get("seq")])) if m.get("seq") else x["seq"]
    for c in changes.values():
        if not c["title"]:
            big = [h for h, _ in c["size"].most_common()] or sorted(c["commits"])
            c["title"] = _title(meta[(c["repo"], big[0])]["subject"]) if big else c["id"]
        for e in c["hunks"]:
            for a in e.get("also", []):
                if a == c["id"] or a not in changes:
                    continue
                # the later change (by its oldest commit in history order) builds on the earlier one
                first, second = sorted([c["id"], a], key=lambda x: (changes[x]["seq"] or 0, changes[x]["first"] or ""))
                hard = e["class"] == "code" and e.get("kinds", {}).get("logic", 0) > 0
                (changes[second]["depends_on"] if hard else changes[second]["soft_after"]).add(first)
    result = []
    for c in sorted(changes.values(), key=lambda x: (x["repo"], x["seq"] or 10 ** 9, x["id"])):
        row = {"id": c["id"], "repo": c["repo"], "class": c["class"], "title": c["title"]}
        if c["note"]:
            row["note"] = c["note"]
        row.update({
            "steps": sorted(c["steps"]), "depends_on": sorted(c["depends_on"] - {c["id"]}),
            "soft_after": sorted(c["soft_after"] - c["depends_on"] - {c["id"]}),
            "logic": c["lines"].get("logic", 0), "lines": dict(sorted(c["lines"].items())),
            "files": sorted(c["files"]),
            "commits": sorted(meta[(c["repo"], x)]["short"] for x in (set(c["size"]) or c["commits"])),
            "first": c["first"], "last": c["last"],
            "hunks": sorted(c["hunks"], key=lambda e: (e["path"], e["hunk"])),
        })
        result.append(row)
    return result


def check(changes, hunks):
    seen = Counter()
    ids = {c["id"] for c in changes}
    problems = []
    for c in changes:
        for e in c["hunks"]:
            seen["%s:%s#%d" % (c["repo"], e["path"], e["hunk"])] += 1
        for d in c.get("depends_on", []):
            if d not in ids:
                problems.append("%s depends on unknown %s" % (c["id"], d))
    want = Counter(hunk_key(h) for h in hunks)
    for k in want:
        if seen[k] != 1:
            problems.append("hunk %s is in %d changes" % (k, seen[k]))
    for k in seen:
        if k not in want:
            problems.append("hunk %s is not in the diff" % k)
    return problems


def main(argv):
    ap = argparse.ArgumentParser(prog="reviewsplit changes", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a1 = sub.add_parser("hunks")
    a1.add_argument("--repo", action="append")
    a1.add_argument("--head", default="HEAD")
    a1.add_argument("--out", required=True)
    a1.add_argument("--commits", required=True)
    a2 = sub.add_parser("map")
    a2.add_argument("--hunks", required=True)
    a2.add_argument("--commits", required=True)
    a2.add_argument("--groups", required=True)
    a2.add_argument("--out", required=True)
    a3 = sub.add_parser("check")
    a3.add_argument("changes")
    a3.add_argument("--hunks", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "hunks":
        root = L.default_root()
        with open(a.out, "w") as fh, open(a.commits, "w") as fc:
            for name in a.repo or list(L.REPOS):
                role, base = L.REPOS.get(name, ("production", "origin/main"))
                hs, cs = hunks_for_repo(L.repo_path(name, root), base, a.head, role)
                for h in hs:
                    fh.write(json.dumps(h, sort_keys=True) + "\n")
                for c in cs:
                    c["repo"] = name
                    fc.write(json.dumps(c, sort_keys=True) + "\n")
                unknown = sum(h["votes"].get("?", 0) for h in hs)
                print("%-30s hunks %5d  lines %6d  without a commit %5d  commits %4d" % (
                    name, len(hs), sum(h["lines"] for h in hs), unknown, len(cs)))
        return 0
    if a.cmd == "map":
        hunks = [json.loads(x) for x in open(a.hunks)]
        commits = [json.loads(x) for x in open(a.commits)]
        changes = build_map(hunks, commits, load_yaml(a.groups))
        import yaml
        with open(a.out, "w") as fh:
            yaml.safe_dump({"changes": changes}, fh, sort_keys=False, width=120, allow_unicode=True)
        problems = check(changes, hunks)
        print("changes %d, hunks %d, problems %d" % (len(changes), sum(len(c["hunks"]) for c in changes),
                                                     len(problems)))
        for p in problems[:20]:
            print("  " + p)
        return 1 if problems else 0
    if a.cmd == "check":
        hunks = [json.loads(x) for x in open(a.hunks)]
        changes = load_yaml(a.changes)["changes"]
        problems = check(changes, hunks)
        for p in problems[:50]:
            print(p)
        print("problems: %d" % len(problems))
        return 1 if problems else 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
