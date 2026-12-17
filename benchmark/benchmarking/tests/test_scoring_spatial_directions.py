import unittest

from benchmarking.relation_analyzer import RelationAnalyzer

'''Run python -m pytest benchmarking/tests/test_scoring_spatial_directions.py (from the repository root).

"north of" and "south of" are in one row of relative_spatial_terms.csv (1500 m), so a prediction
saying "south of" for the gold's "north of" counted as the right term. A term with a compass
direction now matches only a term with the same direction.'''


def _entities(*names):
    return [{'id': i, 'type': 'nwr', 'name': n, 'normalized_name': n} for i, n in enumerate(names)]


class TestDirections(unittest.TestCase):
    def setUp(self):
        self.ents = _entities('cafe', 'pharmacy')
        self.pairs = list(zip(self.ents, _entities('cafe', 'pharmacy')))

    def correct_terms(self, ref_term, gen_term, analyzer=None):
        rel = {'type': 'distance', 'source': 0, 'target': 1, 'value': '1500 m'}
        ref = {'entities': self.ents, 'relations': [dict(rel, spatial_term=ref_term)]}
        gen = {'entities': self.ents, 'relations': [dict(rel, spatial_term=gen_term)]}
        result = (analyzer or RelationAnalyzer()).compare_relations(ref, gen, self.pairs)
        return result['num_correct_relative_spatial_terms'], result['relation_perfect_result']

    def test_opposite_directions_differ(self):
        self.assertEqual(self.correct_terms('north of', 'south of')[0], 0)
        self.assertEqual(self.correct_terms('east of', 'west of')[0], 0)
        self.assertEqual(self.correct_terms('north-east of', 'north-west of')[0], 0)
        self.assertEqual(self.correct_terms('north of', 'north-east of')[0], 0)

    def test_the_same_direction_in_other_words(self):
        self.assertEqual(self.correct_terms('north of', 'North of')[0], 1)
        self.assertEqual(self.correct_terms('north-east of', 'northeast of')[0], 1)
        self.assertEqual(self.correct_terms('south-west of', 'south west of')[0], 1)

    def test_strict_mode_fails_the_wrong_direction(self):
        strict = RelationAnalyzer(strict_spatial_terms=True)
        self.assertFalse(self.correct_terms('north of', 'south of', strict)[1])
        self.assertTrue(self.correct_terms('north of', 'north of', strict)[1])

    def test_classes_without_a_direction_are_unchanged(self):
        self.assertEqual(self.correct_terms('near', 'nearby')[0], 1)
        self.assertEqual(self.correct_terms('near', 'north of')[0], 0)


if __name__ == '__main__':
    unittest.main()
