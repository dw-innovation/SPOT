import re
import unittest
from pathlib import Path

'''Run python -m pytest benchmarking/tests/test_requirements_pinned.py (from the repository root).

sentence-transformers was not pinned, so the model that pairs entities by meaning (and with it the
scores) could change with the next release. Every requirement names one version.'''

REQUIREMENTS = Path(__file__).resolve().parents[2] / 'datageneration' / 'requirements.txt'


class TestRequirementsPinned(unittest.TestCase):
    def test_every_requirement_has_one_version(self):
        lines = [line.strip() for line in REQUIREMENTS.read_text().splitlines()]
        lines = [line for line in lines if line and not line.startswith('#')]
        unpinned = [line for line in lines if not re.fullmatch(r'[A-Za-z0-9_.\-]+(\[[A-Za-z0-9_,\-]+\])?==[\w.\-]+', line)]
        self.assertEqual(unpinned, [])

    def test_sentence_transformers_is_the_scoring_version(self):
        # 5.2.3 is the version the official benchmark figures of the Lodestar plan were scored with.
        self.assertIn('sentence-transformers==5.2.3', REQUIREMENTS.read_text().splitlines())


if __name__ == '__main__':
    unittest.main()
