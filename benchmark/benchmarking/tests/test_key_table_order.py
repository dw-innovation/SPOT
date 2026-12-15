import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

'''Run python -m pytest benchmarking/tests/test_key_table_order.py (from the repository root).

The key table maps every descriptor to its bundle, and the scorer uses the bundle's first item
as its canonical name. The bundle came from a set, so the canonical name changed with Python's
hash seed, that is from one scoring run to the next, and so did some entity and relation scores.'''

ROOT = Path(__file__).resolve().parents[2]

SCRIPT = '''
import json, sys
from benchmarking.utils import load_key_table
table = load_key_table(path=sys.argv[1])
print(json.dumps({name: table[name] for name in ("cafe", "bench")}))
'''


class TestKeyTableOrder(unittest.TestCase):
    def test_bundle_keeps_the_sheet_order_whatever_the_hash_seed(self):
        with TemporaryDirectory() as tmp:
            sheet = Path(tmp) / 'keys.xlsx'
            pd.DataFrame({'descriptors': ['Cafe| coffee shop |café|coffeehouse|espresso bar|tea room|Cafe',
                                          'bench|park bench|seat|sitting bench|public bench']}).to_excel(sheet, index=False)
            outputs = []
            for seed in ('1', '2', '3'):
                env = dict(os.environ, PYTHONHASHSEED=seed, HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')
                done = subprocess.run([sys.executable, '-c', SCRIPT, str(sheet)], cwd=ROOT, env=env,
                                      capture_output=True, text=True, timeout=300)
                self.assertEqual(done.returncode, 0, done.stderr[-2000:])
                outputs.append(json.loads(done.stdout.strip().splitlines()[-1]))
            for output in outputs:
                self.assertEqual(output['cafe'], ['cafe', 'coffee shop', 'café', 'coffeehouse', 'espresso bar', 'tea room'])
                self.assertEqual(output['bench'][0], 'bench')


if __name__ == '__main__':
    unittest.main()
