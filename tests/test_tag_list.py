"""TagList-umbrella-copy (decision B): `SPOT_OSM-tag-bundles.csv` here is a copy, byte for byte, of the
one tag list in the tag search repository (`datasets/SPOT_OSM-tag-bundles.csv`), made by
`scripts/tag_list.py`, with a drift check that CI runs. Before, it was edited here on its own and had
drifted (in November 2026: 1 bundle missing, 3 only here, 551 altered, most of them without
`area/point`). Standard library only: python3 -m unittest discover -s tests"""

import contextlib
import io
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import tag_list  # noqa: E402

LIST = (b"index,descriptors,area/point,core/prop,tags\n"
        b"5af6d756-4294-4c76-879d-50fc559dcb8c,cafe,point,core,amenity=cafe\n")


def run(*argv):
    err = io.StringIO()
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
        code = tag_list.main(list(argv))
    return code, err.getvalue()


class GeneratedCopy(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.master = self.dir / "master.csv"
        self.master.write_bytes(LIST)
        self.copy = self.dir / "copy.csv"

    def test_a_drifted_copy_fails_the_check_and_says_how_to_fix_it(self):
        self.copy.write_bytes(LIST.replace(b"amenity=cafe", b"amenity=cafe, shop=coffee"))
        code, err = run("--from", str(self.master), "--out", str(self.copy), "--check")
        self.assertEqual(code, 1)
        self.assertIn("1 altered", err)
        self.assertIn("edit the list in kid2-spot-osm-tag-search-api", err)

    def test_writing_makes_the_copy_and_the_check_passes(self):
        self.assertEqual(run("--from", str(self.master), "--out", str(self.copy))[0], 0)
        self.assertEqual(self.copy.read_bytes(), LIST)
        self.assertEqual(run("--from", str(self.master), "--out", str(self.copy), "--check")[0], 0)

    def test_without_the_list_it_says_where_to_get_it(self):
        code, err = run("--from", str(self.dir / "missing.csv"), "--out", str(self.copy), "--check")
        if tag_list.master() is None:
            self.assertEqual(code, 2)
            self.assertIn("git submodule update --init apis/osmtagsearch", err)

    def test_the_committed_copy_is_the_list(self):
        if tag_list.master() is None:
            self.skipTest("the tag list is not checked out (submodule apis/osmtagsearch)")
        self.assertEqual(run("--check")[0], 0, "python3 scripts/tag_list.py")


class Workflows(unittest.TestCase):
    def test_ci_runs_the_drift_check_with_the_tag_search_submodule(self):
        text = (ROOT / ".github" / "workflows" / "tag-list.yml").read_text()
        self.assertIn("git submodule update --init apis/osmtagsearch", text)
        self.assertIn("python3 scripts/tag_list.py --check", text)

    def test_the_nightly_submodule_update_brings_the_copy_along(self):
        text = (ROOT / ".github" / "workflows" / "sync-submodules.yml").read_text()
        self.assertIn("python3 scripts/tag_list.py", text)
        self.assertRegex(text, r"git add -- \$paths SPOT_OSM-tag-bundles\.csv")

    def test_the_docs_point_at_the_one_list(self):
        for name in ("README.md", "CONTRIBUTING.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("kid2-spot-osm-tag-search-api", text, name)
            self.assertNotRegex(text, r"\]\(\.\./SPOT_OSM-tag-bundles\.csv\)", name)


if __name__ == "__main__":
    unittest.main()
