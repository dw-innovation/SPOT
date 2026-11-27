import unittest

from benchmarking.area_analyzer import AreaAnalyzer
from benchmarking.entity_analyzer import EntityAndPropertyAnalyzer
from benchmarking.evaluate_results import compare_yaml
from benchmarking.relation_analyzer import RelationAnalyzer

'''Run python -m pytest benchmarking/tests/test_scoring_inf12.py (from the repository root).

INF12: the "contains" matcher crashed or counted one predicted relation several times, and a
prediction that is not a YAML mapping crashed the whole scoring run.'''

GOLD_TWO_CONTAINS = '''area:
  type: area
  value: bonn
entities:
  - id: 0
    type: nwr
    name: park
  - id: 1
    type: nwr
    name: bench
  - id: 2
    type: nwr
    name: fountain
relations:
  - type: contains
    source: 0
    target: 1
  - type: contains
    source: 0
    target: 2
'''


def _entities(*names):
    return [{'id': i, 'type': 'nwr', 'name': n, 'normalized_name': n} for i, n in enumerate(names)]


def _pairs(ref, gen):
    return list(zip(ref, gen))


class TestContainsMatcher(unittest.TestCase):
    def setUp(self):
        self.analyzer = RelationAnalyzer()

    def test_third_predicted_contains_relation_does_not_crash(self):
        # The old matcher popped an item out of the matched [source, target] pair, using the
        # index of the pair in the list: IndexError as soon as the match is the third relation.
        ref_ents = _entities('park', 'bench', 'fountain', 'tree')
        gen_ents = _entities('park', 'bench', 'fountain', 'tree')
        ref = {'entities': ref_ents, 'relations': [{'type': 'contains', 'source': 0, 'target': 3}]}
        gen = {'entities': gen_ents, 'relations': [
            {'type': 'contains', 'source': 0, 'target': 1},
            {'type': 'contains', 'source': 0, 'target': 2},
            {'type': 'contains', 'source': 0, 'target': 3},
        ]}
        result = self.analyzer.compare_relations(ref, gen, _pairs(ref_ents, gen_ents))
        self.assertEqual(result['num_correct_contains_rels'], 1)

    def test_a_repeated_prediction_does_not_stand_in_for_a_missing_relation(self):
        # Gold: park contains bench, park contains fountain. Prediction: park contains bench,
        # twice. The old matcher matched the one gold relation with both copies and counted 2 of
        # 2, so the missing fountain relation scored perfect.
        ref_ents = _entities('park', 'bench', 'fountain')
        gen_ents = _entities('park', 'bench', 'fountain')
        ref = {'entities': ref_ents, 'relations': [
            {'type': 'contains', 'source': 0, 'target': 1},
            {'type': 'contains', 'source': 0, 'target': 2},
        ]}
        gen = {'entities': gen_ents, 'relations': [
            {'type': 'contains', 'source': 0, 'target': 1},
            {'type': 'contains', 'source': 0, 'target': 1},
        ]}
        result = self.analyzer.compare_relations(ref, gen, _pairs(ref_ents, gen_ents))
        self.assertEqual(result['num_correct_contains_rels'], 1)
        self.assertFalse(result['relation_perfect_result'])

    def test_contains_direction_still_matters(self):
        ref_ents = _entities('park', 'bench')
        gen_ents = _entities('park', 'bench')
        ref = {'entities': ref_ents, 'relations': [{'type': 'contains', 'source': 0, 'target': 1}]}
        gen = {'entities': gen_ents, 'relations': [{'type': 'contains', 'source': 1, 'target': 0}]}
        result = self.analyzer.compare_relations(ref, gen, _pairs(ref_ents, gen_ents))
        self.assertEqual(result['num_correct_contains_rels'], 0)
        self.assertFalse(result['relation_perfect_result'])

    def test_both_contains_relations_found(self):
        ref_ents = _entities('park', 'bench', 'fountain')
        gen_ents = _entities('park', 'bench', 'fountain')
        ref = {'entities': ref_ents, 'relations': [
            {'type': 'contains', 'source': 0, 'target': 1},
            {'type': 'contains', 'source': 0, 'target': 2},
        ]}
        gen = {'entities': gen_ents, 'relations': [
            {'type': 'contains', 'source': 0, 'target': 2},
            {'type': 'contains', 'source': 0, 'target': 1},
        ]}
        result = self.analyzer.compare_relations(ref, gen, _pairs(ref_ents, gen_ents))
        self.assertEqual(result['num_correct_contains_rels'], 2)
        self.assertTrue(result['relation_perfect_result'])


class TestPredictionThatIsNoMapping(unittest.TestCase):
    """A prediction that parses to nothing (empty answer), to a plain string or to a list used to
    crash `compare_yaml` (`None.get`); it now scores as an empty prediction: nothing correct."""

    @classmethod
    def setUpClass(cls):
        descriptors = {'color': ['color', 'colour'], 'colour': ['color', 'colour'],
                       'park': ['park'], 'bench': ['bench'], 'fountain': ['fountain']}
        cls.area = AreaAnalyzer()
        cls.entities = EntityAndPropertyAnalyzer(descriptors=descriptors)
        cls.relations = RelationAnalyzer()

    def score(self, prediction):
        return compare_yaml(area_analyzer=self.area, entity_and_prop_analyzer=self.entities,
                            relation_analyzer=self.relations, yaml_true_string=GOLD_TWO_CONTAINS,
                            yaml_pred_string=prediction)

    def test_empty_answer(self):
        result = self.score('')
        self.assertFalse(result['is_perfect_match'])
        self.assertEqual(result['num_correct_area_type'], 0)
        self.assertEqual(result['num_missing_entity'], 3)
        self.assertEqual(result['num_correct_contains_rels'], 0)
        self.assertEqual(result['total_contains_rels'], 2)

    def test_plain_text_answer(self):
        result = self.score('Sorry, I cannot help with that.')
        self.assertFalse(result['is_perfect_match'])
        self.assertEqual(result['num_entity_match_perfect'], 0)

    def test_list_answer(self):
        result = self.score('- park\n- bench\n')
        self.assertFalse(result['is_perfect_match'])

    def test_mapping_without_entities(self):
        result = self.score('area:\n  type: area\n  value: bonn\n')
        self.assertFalse(result['is_perfect_match'])
        self.assertEqual(result['num_correct_name_area'], 1)
        self.assertEqual(result['num_missing_entity'], 3)

    def test_good_answer_still_perfect(self):
        result = self.score(GOLD_TWO_CONTAINS)
        self.assertTrue(result['is_perfect_match'])


if __name__ == '__main__':
    unittest.main()
