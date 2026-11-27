"""The deployment compose (docker-compose.yml). INF6: no host folder over the NLP's /app/data (the
prompt ships in its image). TS18: Elasticsearch gets 1 GB of heap unless SPOT_ES_HEAP says otherwise,
and keeps its disk watermarks. (The local benchmark stack's halves of these tests moved with the
end-to-end benchmark to kid2-spot-benchmark.) Standard library only:
python3 -m unittest discover -s tests"""

import re
import unittest
from pathlib import Path

COMPOSE = (Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text(encoding="utf-8")


def service_block(text, name):
    match = re.search(rf"^  {name}:\n(.*?)(?=^  \S|\Z)", text, re.MULTILINE | re.DOTALL)
    assert match, name
    return "\n".join(line for line in match.group(1).splitlines() if not line.strip().startswith("#"))


def heap(text):
    [opts] = re.findall(r"ES_JAVA_OPTS=(.*)", text)
    sizes = re.findall(r"-Xm[sx]\$\{SPOT_ES_HEAP:-(\w+)\}|-Xm[sx](\w+)", opts)
    return {a or b for a, b in sizes}


class DeployCompose(unittest.TestCase):
    def test_the_nlp_uses_the_prompt_of_its_image(self):
        block = service_block(COMPOSE, "central_nlp")
        self.assertNotIn("/app/data", block)
        self.assertNotIn("/root/.aws", block)

    def test_elasticsearch_gets_one_gigabyte_unless_told_otherwise(self):
        self.assertEqual(heap(COMPOSE), {"1g"})
        self.assertIn("${SPOT_ES_HEAP:-1g}", COMPOSE)
        self.assertNotIn("threshold_enabled=false", COMPOSE)


if __name__ == "__main__":
    unittest.main()
