import unittest

import pandas as pd

from benchmarking.evaluate_results import relation_scores
from benchmarking.relation_analyzer import RelationAnalyzer

'''Run python -m pytest benchmarking/tests/test_scoring_inf13.py (from the repository root).

INF13: relations the gold does not have did not count against a prediction, and spatial terms
were never compared with the prediction's.'''


def _entities(*names):
    return [{'id': i, 'type': 'nwr', 'name': n, 'normalized_name': n} for i, n in enumerate(names)]


def _dist(source, target, value, term=None):
    rel = {'type': 'distance', 'source': source, 'target': target, 'value': value}
    if term:
        rel['spatial_term'] = term
    return rel


class TestInventedRelations(unittest.TestCase):
    def setUp(self):
        self.analyzer = RelationAnalyzer()
        self.ref_ents = _entities('cafe', 'pharmacy', 'bank')
        self.gen_ents = _entities('cafe', 'pharmacy', 'bank')
        self.pairs = list(zip(self.ref_ents, self.gen_ents))

    def compare(self, ref_rels, gen_rels, pairs=None):
        ref = {'entities': self.ref_ents, 'relations': ref_rels}
        gen = {'entities': self.gen_ents, 'relations': gen_rels}
        return self.analyzer.compare_relations(ref, gen, self.pairs if pairs is None else pairs)

    def test_an_invented_distance_relation_is_not_perfect(self):
        result = self.compare([_dist(0, 1, '200 m')], [_dist(0, 1, '200 m'), _dist(1, 2, '100 m')])
        self.assertEqual(result['num_correct_dist_rels'], 1)
        self.assertEqual(result['total_gen_rels'], 2)
        self.assertEqual(result['num_hallucinated_rels'], 1)
        self.assertFalse(result['relation_perfect_result'])

    def test_an_invented_contains_relation_is_not_perfect(self):
        result = self.compare([_dist(0, 1, '200 m')],
                              [_dist(0, 1, '200 m'), {'type': 'contains', 'source': 2, 'target': 0}])
        self.assertEqual(result['num_hallucinated_rels'], 1)
        self.assertFalse(result['relation_perfect_result'])

    def test_relations_when_the_gold_has_none(self):
        result = self.compare([], [_dist(0, 1, '200 m')])
        self.assertEqual(result['num_hallucinated_rels'], 1)
        self.assertFalse(result['relation_perfect_result'])

    def test_exact_relations_stay_perfect(self):
        result = self.compare([_dist(0, 1, '200 m'), {'type': 'contains', 'source': 2, 'target': 0}],
                              [_dist(1, 0, '200 m'), {'type': 'contains', 'source': 2, 'target': 0}])
        self.assertEqual(result['num_hallucinated_rels'], 0)
        self.assertTrue(result['relation_perfect_result'])

    def test_two_distance_relations_between_the_same_names(self):
        # Two benches, each 100 m from a different cafe would be same-name pairs; here the simpler
        # case: the gold has the same pair once, the prediction twice. The second copy is invented.
        result = self.compare([_dist(0, 1, '200 m')], [_dist(0, 1, '200 m'), _dist(1, 0, '200 m')])
        self.assertEqual(result['num_hallucinated_rels'], 1)
        self.assertFalse(result['relation_perfect_result'])

    def test_objects_paired_under_different_names_keep_their_relation(self):
        # The entity pairing may pair "coffee shop" with "cafe" (semantic match): the relation is
        # compared through that pairing, not through the two names.
        gen_ents = [{'id': 0, 'type': 'nwr', 'name': 'coffee shop', 'normalized_name': 'coffee shop'},
                    {'id': 1, 'type': 'nwr', 'name': 'pharmacy', 'normalized_name': 'pharmacy'}]
        pairs = [(self.ref_ents[0], gen_ents[0]), (self.ref_ents[1], gen_ents[1])]
        ref = {'entities': self.ref_ents[:2], 'relations': [_dist(0, 1, '200 m')]}
        gen = {'entities': gen_ents, 'relations': [_dist(0, 1, '200 m')]}
        result = self.analyzer.compare_relations(ref, gen, pairs)
        self.assertEqual(result['num_correct_dist_rels'], 1)
        self.assertTrue(result['relation_perfect_result'])

    def test_unpaired_objects_never_match_by_their_raw_ids(self):
        # Gold object 2 (bank) and predicted object 2 (a school, not paired) share the id 2 only.
        gen_ents = _entities('cafe', 'pharmacy', 'school')
        pairs = [(self.ref_ents[0], gen_ents[0]), (self.ref_ents[1], gen_ents[1])]
        ref = {'entities': self.ref_ents, 'relations': [_dist(0, 2, '200 m')]}
        gen = {'entities': gen_ents, 'relations': [_dist(0, 2, '200 m')]}
        result = self.analyzer.compare_relations(ref, gen, pairs)
        self.assertEqual(result['num_correct_dist_edges'], 0)
        self.assertEqual(result['num_hallucinated_rels'], 1)


class TestSpatialTerms(unittest.TestCase):
    def setUp(self):
        self.ref_ents = _entities('cafe', 'pharmacy')
        self.gen_ents = _entities('cafe', 'pharmacy')
        self.pairs = list(zip(self.ref_ents, self.gen_ents))

    def compare(self, analyzer, ref_rel, gen_rel):
        ref = {'entities': self.ref_ents, 'relations': [ref_rel]}
        gen = {'entities': self.gen_ents, 'relations': [gen_rel]}
        return analyzer.compare_relations(ref, gen, self.pairs)

    def test_a_missing_term_is_not_a_correct_term(self):
        result = self.compare(RelationAnalyzer(), _dist(0, 1, '250 m', 'near'), _dist(0, 1, '250 m'))
        self.assertEqual(result['total_relative_spatial_terms'], 1)
        self.assertEqual(result['num_correct_relative_spatial_terms'], 0)
        # By default the term does not decide the perfect match (see --strict_spatial_terms).
        self.assertTrue(result['relation_perfect_result'])

    def test_same_term_any_case(self):
        result = self.compare(RelationAnalyzer(), _dist(0, 1, '250 m', 'near'), _dist(0, 1, '250 m', 'Near '))
        self.assertEqual(result['num_correct_relative_spatial_terms'], 1)

    def test_synonym_of_the_same_distance_class(self):
        # "near" and "nearby" are in the same row of relative_spatial_terms.csv (250 m).
        result = self.compare(RelationAnalyzer(), _dist(0, 1, '250 m', 'near'), _dist(0, 1, '250 m', 'nearby'))
        self.assertEqual(result['num_correct_relative_spatial_terms'], 1)

    def test_term_of_another_class_is_wrong(self):
        result = self.compare(RelationAnalyzer(), _dist(0, 1, '250 m', 'near'), _dist(0, 1, '250 m', 'next to'))
        self.assertEqual(result['num_correct_relative_spatial_terms'], 0)

    def test_strict_mode_needs_the_term(self):
        strict = RelationAnalyzer(strict_spatial_terms=True)
        self.assertFalse(self.compare(strict, _dist(0, 1, '250 m', 'near'), _dist(0, 1, '250 m'))['relation_perfect_result'])
        self.assertTrue(self.compare(strict, _dist(0, 1, '250 m', 'near'), _dist(0, 1, '250 m', 'near'))['relation_perfect_result'])


class TestRelationSummary(unittest.TestCase):
    def test_value_and_metric_are_not_swapped_and_precision_is_reported(self):
        rows = pd.DataFrame([
            dict(total_rels=2, total_dist_rels=2, total_contains_rels=0, total_relative_spatial_terms=1,
                 num_correct_rel_type=2, num_correct_dist_rels=1, num_correct_contains_rels=0,
                 num_correct_dist_value=1, num_correct_dist_metric=2, num_correct_dist=1,
                 num_correct_relative_spatial_terms=0, total_gen_rels=4, num_hallucinated_rels=2),
        ])
        scores = relation_scores(rows)
        self.assertEqual(scores['percentage_correct_dist_value'], 0.5)
        self.assertEqual(scores['percentage_correct_dist_metric'], 1.0)
        self.assertEqual(scores['percentage_rel_precision'], 0.5)
        self.assertEqual(scores['percentage_rel_recall'], 1.0)
        self.assertEqual(scores['num_hallucinated_rels'], 2)


if __name__ == '__main__':
    unittest.main()
