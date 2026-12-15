"""Tests of the line classifier on small invented sources and on a temporary git repository."""
import json
import os
import subprocess
import tempfile
import unittest

from reviewsplit import lines as L


def kinds(src, path="app/x.py"):
    return L.classify_python(src, path)


class PythonKinds(unittest.TestCase):
    def test_logic_comment_blank_docstring(self):
        src = 'def f(a):\n    """Return a doubled.\n\n    More text.\n    """\n    # note\n    return a * 2  # inline\n\n'
        k = kinds(src)
        self.assertEqual(k[0], "logic")
        self.assertEqual(k[1:5], ["comment", "blank", "comment", "comment"])
        self.assertEqual(k[5], "comment")
        self.assertEqual(k[6], "logic")  # code with a trailing comment is logic
        self.assertEqual(k[7], "blank")

    def test_sentence_string_is_text_not_logic(self):
        src = 'MSG = (\n    "Sorry, I can only search the map for places and things in them."\n)\nx = 1\n'
        k = kinds(src, "app/errors.py")
        self.assertEqual(k, ["logic", "ui_copy", "logic", "logic", "blank"])

    def test_prompt_file_text_is_prompt(self):
        src = 'PROMPT = """\nRecord what the user asked for. Leave out politeness and remarks.\nNever invent a place.\n"""\n'
        k = kinds(src, "spot_chat/prompts.py")
        self.assertEqual(k[1], "prompt")
        self.assertEqual(k[2], "prompt")

    def test_sql_is_logic(self):
        src = 'Q = """\nSELECT id FROM planet_osm_point WHERE name = %s\n"""\n'
        self.assertEqual(kinds(src)[1], "logic")

    def test_regex_and_word_list(self):
        src = 'RE = (\n    r"\\b(?:park|garden|square)s?\\b|\\bplaza\\b"\n)\nWORDS = [\n    "park, garden, square",\n]\n'
        k = kinds(src)
        self.assertEqual(k[1], "wordlist")
        self.assertEqual(k[4], "wordlist")

    def test_broken_source_falls_back(self):
        k = kinds("def f(:\n    x = 1\n")
        self.assertEqual(len(k), 3)
        self.assertIn("logic", k)


class OtherLanguages(unittest.TestCase):
    def test_typescript(self):
        src = "// a comment\nconst a = 1;\n/* block\n   more */\n\nexport const x = 2;\n"
        k = L.classify_generic(src, "src/a.ts")
        self.assertEqual(k, ["comment", "logic", "comment", "comment", "blank", "logic", "blank"])

    def test_jsx_copy(self):
        src = "return (\n  <p>\n    Your search has no results yet, try a wider area.\n  </p>\n);\n"
        k = L.classify_generic(src, "src/a.tsx")
        self.assertEqual(k[2], "ui_copy")
        self.assertEqual(k[1], "logic")


class FileClasses(unittest.TestCase):
    def test_paths(self):
        c = L.file_class
        self.assertEqual(c("tests/test_a.py"), "tests")
        self.assertEqual(c("src/a.test.ts"), "tests")
        self.assertEqual(c("docs/lodestar-plan.md"), "plans")
        self.assertEqual(c("docs/API.md"), "docs")
        self.assertEqual(c("README.md"), "docs")
        self.assertEqual(c("data/work/x.md"), "plans")
        self.assertEqual(c("datasets/SPOT_OSM-tag-bundles.csv"), "data")
        self.assertEqual(c("package-lock.json"), "data")
        self.assertEqual(c("data/example_bank.yaml"), "prompt")
        self.assertEqual(c("bundle_lab/lint.py"), "tooling")
        self.assertEqual(c("release_gate.py"), "tooling")
        self.assertEqual(c("app/main.py"), "code")
        self.assertEqual(c("e2e/runner.py", "tooling"), "tooling")
        self.assertEqual(c("data/filter.lua"), "code")  # the osm2pgsql import style is code, not data
        self.assertEqual(c("src/routes/bundles/+page.svelte"), "code")

    def test_lua_comments(self):
        k = L.classify_generic("-- the style\nlocal t = {}\n", "data/filter.lua")
        self.assertEqual(k, ["comment", "logic", "blank"])


def run(*a, cwd):
    subprocess.run(a, cwd=cwd, check=True, capture_output=True, env={**os.environ, "GIT_AUTHOR_NAME": "t",
                   "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org"})


class GitDiff(unittest.TestCase):
    def test_counts_per_kind_and_deleted_file(self):
        with tempfile.TemporaryDirectory() as d:
            run("git", "init", "-q", "-b", "main", cwd=d)
            os.makedirs(d + "/app")
            open(d + "/app/a.py", "w").write("x = 1\n# old\n")
            open(d + "/app/gone.py", "w").write("a = 1\nb = 2\n")
            run("git", "add", "-A", cwd=d)
            run("git", "commit", "-qm", "base", cwd=d)
            run("git", "branch", "base", cwd=d)
            open(d + "/app/a.py", "w").write("x = 1\n# new comment\n\ny = 2\n")
            open(d + "/app/gone.py", "w").write("")
            os.remove(d + "/app/gone.py")
            os.makedirs(d + "/tests")
            open(d + "/tests/test_a.py", "w").write("def test():\n    assert 1\n")
            run("git", "add", "-A", cwd=d)
            run("git", "commit", "-qm", "RL9-demo: a change", cwd=d)
            rows, mb = L.classify_repo(d, "base", "HEAD")
            by = {r["path"]: r for r in rows}
            a = by["app/a.py"]
            self.assertEqual(a["class"], "code")
            self.assertEqual(a["kinds"]["logic"], 1 + 0)  # y = 2 added; "# old" removed is a comment
            self.assertEqual(a["kinds"]["comment"], 2)  # '# old' removed, '# new comment' added
            self.assertEqual(a["kinds"]["blank"], 1)
            self.assertEqual(by["app/gone.py"]["kinds"]["deleted_logic"], 2)
            self.assertEqual(by["app/gone.py"]["kinds"]["logic"], 0)
            self.assertEqual(by["tests/test_a.py"]["class"], "tests")
            self.assertEqual(by["tests/test_a.py"]["added"], 2)
            inv = L.inventory_rows(d, "base", "HEAD")
            self.assertEqual([r["steps"] for r in inv], [["RL9-demo", "RL9"]] * len(inv))
            self.assertEqual(json.loads(json.dumps(inv))[0]["merge_base"], mb)

    def test_composite_and_non_ancestor_base(self):
        """'A+B' diffs against both merged (a conflict takes A's side); a base off head's history is diffed as is."""
        def run(*a, cwd):
            subprocess.run(a, cwd=cwd, check=True, capture_output=True)
        with tempfile.TemporaryDirectory() as d:
            run("git", "init", "-q", "-b", "main", cwd=d)
            run("git", "config", "user.email", "t@example.org", cwd=d)
            run("git", "config", "user.name", "t", cwd=d)
            open(d + "/lock.yaml", "w").write("v: 0\n")
            run("git", "add", "-A", cwd=d)
            run("git", "commit", "-qm", "root", cwd=d)
            run("git", "checkout", "-qb", "side", cwd=d)
            open(d + "/s.py", "w").write("s = 1\n")
            open(d + "/lock.yaml", "w").write("v: side\n")
            run("git", "add", "-A", cwd=d)
            run("git", "commit", "-qm", "side work", cwd=d)
            run("git", "checkout", "-q", "main", cwd=d)
            open(d + "/m.py", "w").write("m = 1\n")
            open(d + "/lock.yaml", "w").write("v: main\n")
            run("git", "add", "-A", cwd=d)
            run("git", "commit", "-qm", "main work", cwd=d)
            run("git", "checkout", "-qb", "head", cwd=d)
            run("git", "merge", "-q", "-X", "ours", "--no-edit", "side", cwd=d)
            open(d + "/h.py", "w").write("h = 1\n")
            run("git", "add", "-A", cwd=d)
            run("git", "commit", "-qm", "QA7: ours", cwd=d)
            rows, _ = L.classify_repo(d, "main+side", "head")
            self.assertEqual(sorted(r["path"] for r in rows), ["h.py"])
            self.assertEqual(L.commits_for(d, "main+side", "head", "h.py")[1], ["QA7"])
            self.assertEqual(L.commits_for(d, "main+side", "head", "s.py")[0], [])
            run("git", "checkout", "-q", "-b", "rewritten", "main", cwd=d)
            open(d + "/h.py", "w").write("h = 1\n")
            run("git", "add", "-A", cwd=d)
            run("git", "commit", "-qm", "a copy of QA7", cwd=d)
            rows, base = L.classify_repo(d, "rewritten", "head")
            self.assertEqual(sorted(r["path"] for r in rows), ["s.py"])  # h.py is on the base already
            self.assertEqual(base, subprocess.run(["git", "-C", d, "rev-parse", "rewritten"], capture_output=True,
                                                  text=True).stdout.strip())

    def test_summary_sums_rows(self):
        rows = [{"class": "code", "added": 3, "removed": 1, "kinds": {**L.new_counter(), "logic": 4}},
                {"class": "data", "added": 10, "removed": 0, "kinds": L.new_counter()}]
        s = L.summarize(rows)
        self.assertEqual(s["code_kinds"]["logic"], 4)
        self.assertEqual(s["by_class"]["data"]["lines"], 10)


if __name__ == "__main__":
    unittest.main()
