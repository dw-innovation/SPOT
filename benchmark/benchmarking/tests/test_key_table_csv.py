import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

'''TagList-key-table (decision B): the official scorer's key table is the one tag list, the tag
search repository's datasets/SPOT_OSM-tag-bundles.csv, read as a CSV; an older Excel key table
still reads. Before, only an .xlsx could be read, so the scorer read its own copy
(Spot-Chatbot's data/SPOT_OSM-tag-bundles.xlsx).'''

ROOT = Path(__file__).resolve().parents[2]

SCRIPT = '''
import json, sys
from benchmarking.utils import load_key_table
print(json.dumps(load_key_table(path=sys.argv[1])))
'''

ROWS = {'index': ['5af6d756-4294-4c76-879d-50fc559dcb8c', '1cb186c8-c9a7-4fb1-88c4-156c7e0171a6'],
        'descriptors': ['Cafe| coffee shop |cafe', 'bench|park bench'],
        'area/point': ['point', ''], 'core/prop': ['core', 'core'],
        'tags': ['amenity=cafe, shop=coffee', 'amenity=bench']}


def table(path):
    env = dict(os.environ, HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')
    done = subprocess.run([sys.executable, '-c', SCRIPT, str(path)], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-2000:]
    import json
    return json.loads(done.stdout.strip().splitlines()[-1])


class TestKeyTableCsv(unittest.TestCase):
    def test_the_csv_list_gives_the_same_table_as_an_excel_one(self):
        with TemporaryDirectory() as tmp:
            csv_path, xlsx_path = Path(tmp) / 'list.csv', Path(tmp) / 'list.xlsx'
            pd.DataFrame(ROWS).to_csv(csv_path, index=False)
            pd.DataFrame(ROWS).to_excel(xlsx_path, index=False)
            from_csv, from_xlsx = table(csv_path), table(xlsx_path)
        self.assertEqual(from_csv, from_xlsx)
        self.assertEqual(from_csv['coffee shop'], ['cafe', 'coffee shop'])
        self.assertNotIn('nan', from_csv)

    def test_the_default_key_table_is_the_one_list(self):
        sys.path.insert(0, str(ROOT))
        from spotbench.config import BenchSettings
        old = os.environ.pop('BENCH_KEY_TABLE', None)
        try:
            settings = BenchSettings()
        finally:
            if old is not None:
                os.environ['BENCH_KEY_TABLE'] = old
        self.assertEqual(settings.key_table,
                         settings.root / 'kid2-spot-osm-tag-search-api' / 'datasets' / 'SPOT_OSM-tag-bundles.csv')


if __name__ == '__main__':
    unittest.main()
