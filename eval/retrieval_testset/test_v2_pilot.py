"""Offline ranking/metric tests for the approved small pilot."""
import unittest
from .v2_pilot import rrf, interval, GRID
from .metrics import metric_values

class PilotTests(unittest.TestCase):

    def test_fusion_rewards_shared_candidate(self):
        result = rrf([('a', 0.9), ('b', 0.8)], [('b', 9), ('c', 8)], 20, 60)
        self.assertEqual(result[0][0], 'b')
        self.assertEqual(set((c for c, _ in result)), {'a', 'b', 'c'})

    def test_depth_and_absent_vote(self):
        self.assertEqual([c for c, _ in rrf([('a', 1), ('b', 0.9)], [('c', 1)], 1, 60)], ['a', 'c'])
        self.assertEqual(rrf([], [], 20, 60), [])

    def test_duplicate_rejected(self):
        with self.assertRaises(ValueError):
            rrf([('a', 1), ('a', 0.5)], [], 20, 60)

    def test_grid_preserved(self):
        self.assertEqual(len(GRID), 15)
        self.assertEqual({r['depth'] for r in GRID}, {20, 50, 100})
        self.assertEqual({r['k'] for r in GRID}, {10, 20, 40, 60, 100})

    def test_paired_interval(self):
        self.assertEqual(interval([0, 0, 0])['ci95'], [0, 0])
        self.assertEqual(interval([1, 1])['mean'], 1)

    def test_known_metrics(self):
        scores = metric_values({'q': {'gold': 1}}, {'q': [('wrong', 2), ('gold', 1)]}, ['mrr', 'recall@5'])
        self.assertEqual(scores['mrr']['q'], 0.5)
        self.assertEqual(scores['recall@5']['q'], 1)
if __name__ == '__main__':
    unittest.main(verbosity=2)
