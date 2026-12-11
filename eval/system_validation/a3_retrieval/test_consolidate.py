import json
import tempfile
import unittest
from pathlib import Path
import consolidate

class RetrievalConsolidationTests(unittest.TestCase):

    def test_known_item_metrics_single_and_multi_gold(self):
        queries = [{'query_id': 'q1', 'concept_ids': ['a']}, {'query_id': 'q2', 'concept_ids': ['b', 'c']}]
        run = {'q1': [['x', 1], ['a', 0.5]], 'q2': [['b', 1], ['x', 0.5], ['c', 0.2]]}
        values = consolidate.known_item_metrics(queries, run)
        self.assertEqual(values['n'], 2)
        self.assertAlmostEqual(values['mrr'], 0.75)
        self.assertAlmostEqual(values['recall_at_5'], 1.0)

    def test_missing_ranking_fails(self):
        with self.assertRaisesRegex(AssertionError, 'missing ranking'):
            consolidate.known_item_metrics([{'query_id': 'q', 'concept_ids': ['a']}], {})

    def test_manifest_detects_change(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as folder:
            path = Path(folder)
            (path / 'x.txt').write_text('x', encoding='utf-8')
            digest = consolidate.sha256(path / 'x.txt')
            (path / 'completed_manifest.json').write_text(json.dumps({'x.txt': digest}), encoding='utf-8')
            self.assertEqual(consolidate.validate_completed_manifest(path), 1)
            (path / 'x.txt').write_text('y', encoding='utf-8')
            with self.assertRaisesRegex(AssertionError, 'manifest mismatch'):
                consolidate.validate_completed_manifest(path)

    def test_detectable_difference_decreases_with_n(self):
        self.assertGreater(consolidate.detectable_paired_difference(24), consolidate.detectable_paired_difference(29))

    def test_full_consolidation(self):
        result = consolidate.consolidate()
        self.assertEqual(result['status'], 'verified_offline')
        self.assertEqual(result['deployed_heldout']['in_scope_n'], 29)
        self.assertEqual(result['rrf_pilot']['in_scope_n'], 24)
        self.assertEqual(result['v2_parent_gate']['decision'], 'exclude from retrieval-effectiveness claims')
if __name__ == '__main__':
    unittest.main()
