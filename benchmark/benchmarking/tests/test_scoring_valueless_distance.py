import unittest

from benchmarking.relation_analyzer import RelationAnalyzer

'''Run python -m pytest benchmarking/tests/test_scoring_valueless_distance.py (from the repository root).'''


def _entities(*names):
    return [{'id': i, 'type': 'nwr', 'name': n, 'normalized_name': n} for i, n in enumerate(names)]


class TestDistanceWithoutValue(unittest.TestCase):
    '''Two distance relations without a value counted as the same distance ("None None").'''

    def setUp(self):
        self.ents = _entities('cafe', 'pharmacy')
        self.pairs = list(zip(self.ents, _entities('cafe', 'pharmacy')))

    def compare(self, ref_value, gen_value):
        def rel(value):
            r = {'type': 'distance', 'source': 0, 'target': 1}
            if value is not None:
                r['value'] = value
            return r
        ref = {'entities': self.ents, 'relations': [rel(ref_value)]}
        gen = {'entities': self.ents, 'relations': [rel(gen_value)]}
        return RelationAnalyzer().compare_relations(ref, gen, self.pairs)

    def test_two_missing_values_are_not_one_distance(self):
        result = self.compare(None, None)
        self.assertEqual(result['num_correct_dist_edges'], 1)
        self.assertEqual(result['num_correct_dist_rels'], 0)
        self.assertEqual(result['num_correct_dist_value'], 0)
        self.assertEqual(result['num_correct_dist_metric'], 0)
        self.assertFalse(result['relation_perfect_result'])

    def test_unreadable_values_are_not_one_distance(self):
        self.assertEqual(self.compare('close', 'far')['num_correct_dist_rels'], 0)
        self.assertEqual(self.compare('', '')['num_correct_dist_rels'], 0)

    def test_a_missing_value_against_a_value(self):
        self.assertEqual(self.compare('200 m', None)['num_correct_dist_rels'], 0)
        self.assertEqual(self.compare(None, '200 m')['num_correct_dist_rels'], 0)

    def test_values_still_match(self):
        self.assertEqual(self.compare('200 m', '200 m')['num_correct_dist_rels'], 1)
        self.assertEqual(self.compare('3 blocks', '3 blocks')['num_correct_dist_rels'], 1)


if __name__ == '__main__':
    unittest.main()
