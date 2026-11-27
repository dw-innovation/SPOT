import unittest

from benchmarking.area_analyzer import AreaAnalyzer
from benchmarking.entity_analyzer import EntityAndPropertyAnalyzer
from benchmarking.evaluate_results import compare_yaml
from benchmarking.relation_analyzer import RelationAnalyzer
from benchmarking.tests.key_table import descriptors

'''Run python -m pytest benchmarking/tests/test_scoring_same_name.py (from the repository root).

Two entities with the same name or bundle ("a restaurant called A near a restaurant called B")
were one key in the pairing: the gold side kept the first, the prediction side the last, the
other one counted as missing and invented, and so did its relations. Each object is paired
on its own now, by its properties first and then in order.'''


def yaml_of(entities, relations=()):
    lines = ['area:', '  type: area', '  value: bonn', 'entities:']
    for i, (name, props) in enumerate(entities):
        lines += [f'  - id: {i}', '    type: nwr', f'    name: {name}']
        if props:
            lines.append('    properties:')
            for key, op, value in props:
                lines += [f'      - name: {key}', f"        operator: '{op}'", f'        value: {value}']
    if relations:
        lines.append('relations:')
        for source, target, value in relations:
            lines += ['  - type: distance', f'    source: {source}', f'    target: {target}', f'    value: {value}']
    return '\n'.join(lines) + '\n'


GOLD_TWO_RESTAURANTS = yaml_of(
    [('restaurant', [('name', '~', 'casa rossa')]), ('restaurant', [('name', '~', 'blue lotus')]),
     ('bus station', [])],
    [(0, 1, '250 m'), (0, 2, '250 m')])


class TestSameName(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.area = AreaAnalyzer()
        cls.entities = EntityAndPropertyAnalyzer(descriptors=descriptors())
        cls.relations = RelationAnalyzer()

    def score(self, gold, prediction):
        return compare_yaml(area_analyzer=self.area, entity_and_prop_analyzer=self.entities,
                            relation_analyzer=self.relations, yaml_true_string=gold,
                            yaml_pred_string=prediction)

    def test_the_same_answer_is_perfect(self):
        result = self.score(GOLD_TWO_RESTAURANTS, GOLD_TWO_RESTAURANTS)
        self.assertEqual(result['num_hallucinated_entity'], 0)
        self.assertEqual(result['num_missing_entity'], 0)
        self.assertEqual(result['num_entity_match_perfect'], 3)
        self.assertEqual(result['num_hallucinated_rels'], 0)
        self.assertEqual(result['num_correct_dist_rels'], 2)
        self.assertTrue(result['is_perfect_match'])

    def test_the_two_restaurants_in_the_other_order(self):
        # Paired by their names, so the relations follow the right restaurant.
        prediction = yaml_of(
            [('restaurant', [('name', '~', 'blue lotus')]), ('restaurant', [('name', '~', 'casa rossa')]),
             ('bus station', [])],
            [(1, 0, '250 m'), (1, 2, '250 m')])
        result = self.score(GOLD_TWO_RESTAURANTS, prediction)
        self.assertEqual(result['num_correct_dist_rels'], 2)
        self.assertEqual(result['num_hallucinated_rels'], 0)
        self.assertTrue(result['is_perfect_match'])

    def test_a_relation_on_the_wrong_restaurant_is_wrong(self):
        prediction = yaml_of(
            [('restaurant', [('name', '~', 'casa rossa')]), ('restaurant', [('name', '~', 'blue lotus')]),
             ('bus station', [])],
            [(0, 1, '250 m'), (1, 2, '250 m')])
        result = self.score(GOLD_TWO_RESTAURANTS, prediction)
        self.assertEqual(result['num_correct_dist_rels'], 1)
        self.assertEqual(result['num_hallucinated_rels'], 1)
        self.assertFalse(result['is_perfect_match'])

    def test_one_restaurant_left_out_is_missing_not_invented(self):
        prediction = yaml_of([('restaurant', [('name', '~', 'casa rossa')]), ('bus station', [])], [(0, 1, '250 m')])
        result = self.score(GOLD_TWO_RESTAURANTS, prediction)
        self.assertEqual(result['num_missing_entity'], 1)
        self.assertEqual(result['num_hallucinated_entity'], 0)
        self.assertEqual(result['num_correct_dist_rels'], 1)
        self.assertEqual(result['num_hallucinated_rels'], 0)

    def test_two_names_of_one_bundle(self):
        # "cafe" and "coffee shop" are one bundle in the key table: two objects all the same.
        gold = yaml_of([('cafe', []), ('coffee shop', [])], [(0, 1, '100 m')])
        prediction = yaml_of([('coffee shop', []), ('cafe', [])], [(0, 1, '100 m')])
        result = self.score(gold, prediction)
        self.assertEqual(result['num_hallucinated_entity'], 0)
        self.assertEqual(result['num_missing_entity'], 0)
        self.assertEqual(result['num_hallucinated_rels'], 0)
        self.assertTrue(result['is_perfect_match'])

    def test_two_conditions_on_one_property(self):
        gold = yaml_of([('tower', [('height', '>', '20 m'), ('height', '<', '30 m')])])
        prediction = yaml_of([('tower', [('height', '<', '30 m'), ('height', '>', '20 m')])])
        result = self.score(gold, prediction)
        self.assertEqual(result['num_hallucinated_properties'], 0)
        self.assertEqual(result['num_missing_properties'], 0)
        self.assertEqual(result['num_correct_properties_perfect'], 2)
        self.assertTrue(result['is_perfect_match'])


if __name__ == '__main__':
    unittest.main()
