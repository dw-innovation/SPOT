"""INF35: the nightly submodule job proposes a pull request instead of pushing to main, adds
only the submodule paths, and pins its actions by commit. Standard library only:
python3 -m unittest discover -s tests"""

import re
import unittest
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


class SyncSubmodules(unittest.TestCase):
    text = (WORKFLOWS / "sync-submodules.yml").read_text()

    def test_it_never_pushes_to_main(self):
        self.assertNotRegex(self.text, r"git push[^\n]*\bmain\b")
        self.assertIn("gh pr create --base main --head chore/sync-submodules", self.text)

    def test_it_adds_only_the_submodule_paths(self):
        self.assertNotRegex(self.text, r"git add \.(\s|$)")
        self.assertIn("git add -- $paths", self.text)

    def test_every_action_is_pinned_by_commit(self):
        text = "".join(path.read_text() for path in WORKFLOWS.glob("*.yml"))
        uses = re.findall(r"uses:\s*(\S+)", text)
        self.assertTrue(uses)
        for action in uses:
            self.assertRegex(action, r"@[0-9a-f]{40}$", action)


if __name__ == "__main__":
    unittest.main()
