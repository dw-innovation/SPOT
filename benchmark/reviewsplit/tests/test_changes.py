"""Tests of the change map on a small temporary git repository (invented files and commit subjects)."""
import os
import subprocess
import tempfile
import unittest

from reviewsplit import changes as C


def run(*a, cwd):
    subprocess.run(a, cwd=cwd, check=True, capture_output=True)


def write(d, path, text):
    os.makedirs(os.path.dirname(os.path.join(d, path)) or d, exist_ok=True)
    with open(os.path.join(d, path), "w") as fh:
        fh.write(text)


class ChangeMap(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.d = self.tmp.name
        run("git", "init", "-q", "-b", "main", cwd=d)
        run("git", "config", "user.email", "t@example.org", cwd=d)
        run("git", "config", "user.name", "t", cwd=d)
        write(d, "app/a.py", "def f(x):\n    return x\n\n\nOLD = 1\nKEEP = 2\n")
        run("git", "add", "-A", cwd=d)
        run("git", "commit", "-qm", "root", cwd=d)
        run("git", "branch", "base", cwd=d)
        write(d, "app/a.py", "def f(x):\n    return x + 1\n\n\nKEEP = 2\n")  # the first commit changes f and drops OLD
        run("git", "commit", "-qam", "QA1: f adds one", cwd=d)
        write(d, "app/a.py", "def f(x):\n    return x + 2  # tuned\n\n\nKEEP = 2\nNEW = 3\n")  # the second commit changes the same line
        write(d, "tests/test_a.py", "def test():\n    assert True\n")
        write(d, "docs/x-plan.md", "# plan\n")
        run("git", "add", "-A", cwd=d)
        run("git", "commit", "-qm", "FE1+QA5: the token", cwd=d)

    def tearDown(self):
        self.tmp.cleanup()

    def test_every_hunk_in_one_change(self):
        hunks, commits = C.hunks_for_repo(self.d, "base", "HEAD", "production")
        for c in commits:
            c["repo"] = os.path.basename(self.d)
        self.assertEqual(sorted(c["steps"][0] for c in commits), ["FE1", "QA1"])
        self.assertEqual([c["steps"] for c in commits if c["steps"][0] == "FE1"], [["FE1", "QA5"]])
        groups = {"changes": [{"id": "%s:token" % os.path.basename(self.d), "class": "critical", "match": ["^FE1"]}],
                  "classes": [{"match": "^QA", "class": "fix"}]}
        ch = C.build_map(hunks, commits, groups)
        self.assertEqual(C.check(ch, hunks), [])
        by = {c["id"].split(":", 1)[1]: c for c in ch}
        self.assertEqual(set(by), {"token", "QA1", "excluded"})
        self.assertEqual(by["token"]["class"], "critical")
        self.assertEqual(by["QA1"]["class"], "fix")
        self.assertEqual(by["excluded"]["files"], ["docs/x-plan.md"])
        # the removed OLD line was removed by the first commit (reverse blame), the test file came with the second
        old_hunk = [h for c in ch for h in c["hunks"] if h["path"] == "app/a.py" and h["new"][1] == 0]
        self.assertEqual(len(old_hunk), 1)
        self.assertIn(old_hunk[0], by["QA1"]["hunks"])
        self.assertIn("tests/test_a.py", by["token"]["files"])
        # f's line: removed base line (the first commit removed it) and the added line (the second): mixed code logic, so the second depends on the first
        self.assertIn(by["QA1"]["id"], by["token"]["depends_on"])
        self.assertEqual(by["QA1"]["depends_on"], [])

    def test_check_finds_a_missing_and_a_double_hunk(self):
        hunks, commits = C.hunks_for_repo(self.d, "base", "HEAD", "production")
        for c in commits:
            c["repo"] = os.path.basename(self.d)
        ch = C.build_map(hunks, commits, {"changes": []})
        self.assertEqual(C.check(ch, hunks), [])
        ch[0]["hunks"].append(dict(ch[-1]["hunks"][0]))  # one hunk twice
        lost = ch[1]["hunks"].pop()  # one hunk in no change
        problems = C.check(ch, hunks)
        self.assertTrue(any("in 2 changes" in p for p in problems))
        self.assertTrue(any(("#%d is in 0 changes" % lost["hunk"]) in p for p in problems))


if __name__ == "__main__":
    unittest.main()
