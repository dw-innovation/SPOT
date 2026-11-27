import unittest

from benchmarking.area_analyzer import AreaAnalyzer
from benchmarking.entity_analyzer import EntityAndPropertyAnalyzer
from benchmarking.evaluate_results import compare_yaml
from benchmarking.relation_analyzer import RelationAnalyzer
from benchmarking.tests.key_table import descriptors

'''Run python -m pytest benchmarking/tests/test_scoring_null_entities.py (from the repository root).

A prediction with `entities: null` (or `properties: null`, `relations: null`) stopped the scoring
run with a TypeError; it scores as empty now: nothing correct, nothing invented.'''

GOLD = '''area:
  type: area
  value: bonn
entities:
  - id: 0
    type: nwr
    name: cafe
    properties:
      - name: outdoor seating
  - id: 1
    type: nwr
    name: pharmacy
relations:
  - type: distance
    source: 0
    target: 1
    value: 200 m
'''


class TestNullEntities(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.area = AreaAnalyzer()
        cls.entities = EntityAndPropertyAnalyzer(descriptors=descriptors())
        cls.relations = RelationAnalyzer()

    def score(self, prediction, gold=GOLD):
        return compare_yaml(area_analyzer=self.area, entity_and_prop_analyzer=self.entities,
                            relation_analyzer=self.relations, yaml_true_string=gold,
                            yaml_pred_string=prediction)

    def test_entities_null_scores_as_empty(self):
        result = self.score('area:\n  type: area\n  value: bonn\nentities: null\n')
        self.assertFalse(result['is_perfect_match'])
        self.assertEqual(result['num_entity_match_perfect'], 0)
        self.assertEqual(result['num_missing_entity'], 2)
        self.assertEqual(result['num_hallucinated_entity'], 0)
        self.assertEqual(result['num_correct_rel_type'], 0)

    def test_entities_null_in_the_gold_and_the_prediction(self):
        result = self.score('area:\n  type: area\n  value: bonn\nentities: null\n',
                            gold='area:\n  type: area\n  value: bonn\nentities: null\n')
        self.assertEqual(result['total_ref_entities'], 0)
        self.assertEqual(result['num_hallucinated_entity'], 0)
        self.assertTrue(result['is_perfect_match'])

    def test_properties_and_relations_null(self):
        prediction = GOLD.replace('    properties:\n      - name: outdoor seating\n', '    properties: null\n')
        prediction = prediction[:prediction.index('relations:')] + 'relations: null\n'
        result = self.score(prediction)
        self.assertEqual(result['num_missing_properties'], 1)
        self.assertEqual(result['num_correct_rel_type'], 0)
        self.assertFalse(result['is_perfect_match'])

    def test_the_gold_against_itself_is_still_perfect(self):
        self.assertTrue(self.score(GOLD)['is_perfect_match'])


if __name__ == '__main__':
    unittest.main()
