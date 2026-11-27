import unittest

from benchmarking.utils import are_dicts_equal

'''Run python -m pytest benchmarking/tests/test_scoring_cluster_keys.py (from the repository root).

A predicted cluster without maxDistance stopped the whole scoring run with a KeyError.'''


class ClusterKeys(unittest.TestCase):
    def test_a_cluster_without_max_distance_is_compared(self):
        ref = {'id': 0, 'type': 'cluster', 'name': 'cafe', 'minPoints': 2, 'maxDistance': '150 m'}
        pred = {'id': 0, 'type': 'cluster', 'name': 'cafe', 'minPoints': 2}
        self.assertFalse(are_dicts_equal(dict(ref), dict(pred)))

    def test_both_without_max_distance_are_equal(self):
        ref = {'id': 0, 'type': 'cluster', 'name': 'cafe', 'minPoints': 2}
        pred = {'id': 1, 'type': 'cluster', 'name': 'cafe', 'minPoints': '2'}
        self.assertTrue(are_dicts_equal(dict(ref), dict(pred)))

    def test_both_spellings_still_compare(self):
        ref = {'id': 0, 'type': 'cluster', 'name': 'cafe', 'minPoints': 3, 'maxDistance': '50 m'}
        pred = {'id': 0, 'type': 'cluster', 'name': 'cafe', 'minpoints': '3', 'maxdistance': '50 m'}
        self.assertTrue(are_dicts_equal(dict(ref), dict(pred)))
