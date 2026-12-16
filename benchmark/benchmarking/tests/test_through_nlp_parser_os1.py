"""One-shot plan, session 1 (decision D): the one-shot's answers reach the official scorer as the
chat's do. `evaluate.benchmark_yaml` (Spot-Chatbot) leaves out an entity's `size` and `top` (the
scorer compares an entity's keys as plain values and fails on their dicts; the gold has none), so
`through_nlp_parser` leaves them out too. Run from the repository root."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from benchmarking import through_nlp_parser as tnp

NLP = Path(os.getenv('LODESTAR_ROOT', Path(__file__).resolve().parents[3])) / 'kid2-spot-central-nlp-api'

ANSWER = """area:
  type: area
  value: Uppsala
entities:
  - id: 0
    name: park
    type: nwr
    size:
      min: 3
      unit: ha
    top:
      n: 3
      by: area
  - id: 1
    name: bench
    type: nwr
relations: []
"""


@unittest.skipUnless((NLP / 'app' / 'yaml_parser.py').exists(), 'no central NLP checkout next to this one')
class TestScorerParity(unittest.TestCase):
    def convert(self, text):
        with TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / 'in.jsonl', Path(tmp) / 'out.jsonl'
            src.write_text(json.dumps({'sentence': 's', 'model_result': text}) + '\n')
            rows, bad = tnp.convert(src, dst, NLP)
            return rows, bad, json.loads(dst.read_text())['model_result']

    def test_size_and_top_are_left_out_as_for_the_chat(self):
        rows, bad, result = self.convert(ANSWER)
        self.assertEqual((rows, bad), (1, 0))
        data = yaml.safe_load(result)
        self.assertEqual([sorted(e) for e in data['entities']], [['id', 'name', 'type'], ['id', 'name', 'type']])
        self.assertEqual(data['area'], {'type': 'area', 'value': 'Uppsala'})

    def test_the_rule_is_the_chats(self):
        self.assertEqual(tnp.SCORER_DROPS, ('size', 'top'))
        self.assertEqual(tnp.for_the_scorer({'entities': [{'name': 'x', 'size': {}, 'top': {}, 'properties': []}]}),
                         {'entities': [{'name': 'x', 'properties': []}]})
        self.assertEqual(tnp.for_the_scorer({'entities': None}), {'entities': None})
        self.assertEqual(tnp.for_the_scorer({'area': None}), {'area': None})

    def test_an_answer_without_them_is_unchanged(self):
        plain = ANSWER.replace("    size:\n      min: 3\n      unit: ha\n    top:\n      n: 3\n      by: area\n", "")
        _, _, result = self.convert(plain)
        self.assertEqual(yaml.safe_load(result), yaml.safe_load(plain))

    def test_an_unreadable_answer_keeps_its_text(self):
        _, bad, result = self.convert('entities: [')
        self.assertEqual(bad, 1)
        self.assertEqual(result, 'entities: [')


CHATBOT = Path(os.getenv('SPOT_CHATBOT_DIR', Path(__file__).resolve().parents[3] / 'api' / 'tools' / 'chat'))


@unittest.skipUnless((CHATBOT / 'evaluate.py').exists(), 'no chat scripts (SPOT_CHATBOT_DIR, default api/tools/chat)')
class TestSameRuleAsTheChat(unittest.TestCase):
    def test_the_chats_benchmark_yaml_drops_the_same_fields(self):
        import re
        source = (CHATBOT / 'evaluate.py').read_text(encoding='utf-8')
        body = source[source.index('def benchmark_yaml'):]
        body = body[:body.index('\ndef ', 1)]
        dropped = tuple(re.findall(r'entity\.pop\("(\w+)"', body))
        self.assertEqual(dropped, tnp.SCORER_DROPS)
