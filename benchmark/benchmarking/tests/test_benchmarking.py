import unittest

from benchmarking.area_analyzer import AreaAnalyzer
from benchmarking.entity_analyzer import EntityAndPropertyAnalyzer
from benchmarking.evaluate_results import compare_yaml
from benchmarking.relation_analyzer import RelationAnalyzer
from benchmarking.tests.key_table import descriptors

'''Run python -m pytest benchmarking/tests/test_benchmarking.py (from the repository root).

Two whole sentences through compare_yaml, the function the scorer calls per gold row. (This file
imported PropertyAnalyzer, EntityandPropertyAnalyzer and ResultDataType, which the scorer no
longer has, so it stopped the test run at collection; it now uses the scorer's current API.)'''

BRAND_GOLD = '''area:
  type: area
  value: ស្មរ៉ុមណេដ្រេ តំបន់រាជធានីនៃប្រទេសដាណឺម៉ាក
entities:
  - id: 0
    type: nwr
    name: clothing store
    properties:
      - name: brand name
        operator: '~'
        value: H&M'''

BRAND_PREDICTION = '''area:
  type: area
  value: ស្មរ៉ុមណេដ្រេ តំបន់រាជធានីនៃប្រទេសដាណឺម៉ាក
entities:
  - id: 0
    name: clothing store
    properties:
     - name: brand
       operator: '~'
       value: h&m
    type: nwr'''

CAFE_GOLD = '''area:
  type: area
  value: new delhi, india
entities:
  - id: 0
    type: nwr
    name: caffee place
    properties:
      - name: name
        operator: '~'
        value: 'in dia'
      - name: outdoor seating
  - id: 1
    type: nwr
    name: pharmacy
  - id: 2
    type: nwr
    name: historic monument
relations:
  - source: 0
    target: 1
    type: distance
    value: 50 m
  - source: 0
    target: 2
    type: distance
    value: 50 m
'''

CAFE_PREDICTION = '''area:
  type: area
  value: new delhi, india
entities:
- id: 0
  name: coffee place
  properties:
  - name: name
    operator: '~'
    value: in dia
  - name: outdoor seating
  type: nwr
- id: 1
  name: pharmacy
  type: nwr
- id: 2
  name: historic monument
  type: nwr
relations:
- source: 0
  target: 1
  type: distance
  value: 50 m
- source: 0
  target: 2
  type: distance
  value: 50 m'''


class TestBenchmarking(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.area = AreaAnalyzer()
        cls.entities = EntityAndPropertyAnalyzer(descriptors=descriptors())
        cls.relations = RelationAnalyzer()

    def score(self, gold, prediction):
        return compare_yaml(area_analyzer=self.area, entity_and_prop_analyzer=self.entities,
                            relation_analyzer=self.relations, yaml_true_string=gold,
                            yaml_pred_string=prediction)

    def test_a_brand_written_as_brand_or_brand_name_in_any_case_is_the_same_property(self):
        result = self.score(BRAND_GOLD, BRAND_PREDICTION)
        self.assertEqual(result['total_properties'], 1)
        self.assertEqual(result['num_correct_properties_perfect'], 1)
        self.assertTrue(result['is_perfect_match'])

    def test_a_typo_in_an_object_name_keeps_its_properties_and_relations(self):
        # "caffee place" for "coffee place": a weak entity match (a perfect one only when the key
        # table has the descriptor), its two properties and both relations still right.
        result = self.score(CAFE_GOLD, CAFE_PREDICTION)
        self.assertEqual(result['total_ref_entities'], 3)
        self.assertEqual(result['num_entity_match_weak'], 3)
        self.assertEqual(result['num_correct_properties_perfect'], 2)
        self.assertTrue(result['props_perfect_result'])
        self.assertEqual(result['num_correct_dist_rels'], 2)
        self.assertTrue(result['relation_perfect_result'])

    def test_a_missing_object_is_no_perfect_match(self):
        prediction = CAFE_PREDICTION.split('- id: 2')[0] + 'relations:\n- source: 0\n  target: 1\n  type: distance\n  value: 50 m'
        result = self.score(CAFE_GOLD, prediction)
        self.assertEqual(result['num_missing_entity'], 1)
        self.assertFalse(result['is_perfect_match'])


if __name__ == '__main__':
    unittest.main()
