import unittest

from benchmarking.relation_analyzer import RelationAnalyzer
from benchmarking.utils import compose_metric, metres

'''Run python -m pytest benchmarking/tests/test_scoring_decimal_distances.py (from the repository root).

compose_metric read only the whole part of a number: "12.4 yd" was 12 with the unit "4yd", so
12.4 yd and 12.9 yd were one distance, and "1.5 km" never equalled "1500 m". It reads decimals
now (and "1,100" as 1100, by the rules the query API and the NLP use), and a distance relation is
right when both sides are the same length in metres.'''


def _entities(*names):
    return [{'id': i, 'type': 'nwr', 'name': n, 'normalized_name': n} for i, n in enumerate(names)]


class TestComposeMetric(unittest.TestCase):
    def test_decimals(self):
        self.assertEqual(compose_metric('12.4 yd'), ('12.4', 'yd'))
        self.assertEqual(compose_metric('0.25 mi'), ('0.25', 'mi'))
        self.assertEqual(compose_metric('50.50 m'), ('50.5', 'm'))
        self.assertEqual(compose_metric('1.2km'), ('1.2', 'km'))

    def test_thousands_and_decimal_commas(self):
        self.assertEqual(compose_metric('1,100 m'), ('1100', 'm'))
        self.assertEqual(compose_metric('2,5 km'), ('2.5', 'km'))

    def test_whole_numbers_and_unit_words(self):
        self.assertEqual(compose_metric('200 meters'), ('200', 'm'))
        self.assertEqual(compose_metric('5ft'), ('5', 'ft'))
        self.assertEqual(compose_metric('2 metres'), ('2', 'm'))
        self.assertEqual(compose_metric('3 Km'), ('3', 'km'))
        self.assertEqual(compose_metric('no number'), (None, None))

    def test_metres(self):
        self.assertEqual(metres('1.5 km'), metres('1500 m'))
        self.assertEqual(metres('0.5 mi'), metres('804.672 m'))
        self.assertIsNone(metres('12 furlongs'))
        self.assertIsNone(metres(None))


class TestDecimalDistances(unittest.TestCase):
    def setUp(self):
        self.analyzer = RelationAnalyzer()
        self.ents = _entities('cafe', 'pharmacy')
        self.pairs = list(zip(self.ents, _entities('cafe', 'pharmacy')))

    def compare(self, ref_value, gen_value):
        ref = {'entities': self.ents, 'relations': [{'type': 'distance', 'source': 0, 'target': 1, 'value': ref_value}]}
        gen = {'entities': self.ents, 'relations': [{'type': 'distance', 'source': 0, 'target': 1, 'value': gen_value}]}
        return self.analyzer.compare_relations(ref, gen, self.pairs)

    def test_another_decimal_is_another_distance(self):
        result = self.compare('12.4 yd', '12.9 yd')
        self.assertEqual(result['num_correct_dist_rels'], 0)
        self.assertEqual(result['num_correct_dist_value'], 0)
        self.assertEqual(result['num_correct_dist_metric'], 1)
        self.assertFalse(result['relation_perfect_result'])

    def test_the_same_decimal_is_right(self):
        result = self.compare('50.5 m', '50.50 m')
        self.assertEqual(result['num_correct_dist_rels'], 1)
        self.assertTrue(result['relation_perfect_result'])

    def test_the_same_length_in_another_unit_is_right(self):
        result = self.compare('1.5 km', '1500 m')
        self.assertEqual(result['num_correct_dist_rels'], 1)
        self.assertEqual(result['num_correct_dist'], 1)
        self.assertTrue(result['relation_perfect_result'])

    def test_a_whole_number_is_not_its_decimal(self):
        self.assertEqual(self.compare('50.5 m', '50 m')['num_correct_dist_rels'], 0)
        self.assertEqual(self.compare('1.2 km', '1 km')['num_correct_dist_rels'], 0)


class TestHeightDecimals(unittest.TestCase):
    def test_height_keeps_its_decimals(self):
        from benchmarking.utils import normalize
        self.assertNotEqual(normalize({'name': 'height', 'operator': '>', 'value': '2.5 m'}),
                            normalize({'name': 'height', 'operator': '>', 'value': '2.9 m'}))
        self.assertEqual(normalize({'name': 'height', 'operator': '>', 'value': '2.50 m'}),
                         normalize({'name': 'height', 'operator': '>', 'value': '2.5 meters'}))


if __name__ == '__main__':
    unittest.main()
