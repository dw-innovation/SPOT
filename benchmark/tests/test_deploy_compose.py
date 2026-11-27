"""INF6: the deployment compose mounts no host folder over the NLP's /app/data (the prompt)."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def service_block(text, name):
    match = re.search(rf"^  {name}:\n(.*?)(?=^  \S|\Z)", text, re.MULTILINE | re.DOTALL)
    assert match, name
    return "\n".join(line for line in match.group(1).splitlines() if not line.strip().startswith("#"))


class DeployCompose(unittest.TestCase):
    def test_the_nlp_uses_the_prompt_of_its_image(self):
        block = service_block((ROOT / "docker-compose.yml").read_text(encoding="utf-8"), "central_nlp")
        self.assertNotIn("/app/data", block)
        self.assertNotIn("/root/.aws", block)

    def test_the_local_stack_uses_the_images_default_prompt(self):
        block = service_block((ROOT / "e2e" / "compose.lodestar.yml").read_text(encoding="utf-8"), "nlp")
        self.assertNotIn("PROMPT_FILE", block)


if __name__ == "__main__":
    unittest.main()
