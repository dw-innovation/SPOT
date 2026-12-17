"""INF6: the local stack's NLP uses the prompt of its image; QA21: the local stack's query API answers the
area as a summary. (The deployment compose's half of INF6 is tested in kid2-spot, tests/test_compose.py.)"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def service_block(text, name):
    match = re.search(rf"^  {name}:\n(.*?)(?=^  \S|\Z)", text, re.MULTILINE | re.DOTALL)
    assert match, name
    return "\n".join(line for line in match.group(1).splitlines() if not line.strip().startswith("#"))


class DeployCompose(unittest.TestCase):
    def test_the_local_stack_uses_the_images_default_prompt(self):
        block = service_block((ROOT / "e2e" / "compose.lodestar.yml").read_text(encoding="utf-8"), "nlp")
        self.assertNotIn("PROMPT_FILE", block)

    def test_the_local_query_api_answers_the_area_as_a_summary(self):
        # QA21: the frontend draws the search area from its own outline, so the stack runs
        # the query API without the outline echo
        block = service_block((ROOT / "e2e" / "compose.lodestar.yml").read_text(encoding="utf-8"), "osmquery")
        self.assertRegex(block, r"RESPONSE_AREA: \"?summary\"?")


if __name__ == "__main__":
    unittest.main()
