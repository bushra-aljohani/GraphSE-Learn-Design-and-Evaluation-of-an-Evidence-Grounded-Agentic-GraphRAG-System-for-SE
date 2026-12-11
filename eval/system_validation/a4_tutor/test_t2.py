import json
import unittest
from eval.system_validation.a4_tutor.preflight_t2 import build_human_sheet, verify_frozen_inputs
from eval.system_validation.a4_tutor.t2_contracts import MODELS, RETRY_POLICY, TOTAL_CAP_USD, aggregate_category, build_blinded_items, estimate_costs, openrouter_settings, parse_verdict

class T2OfflineTests(unittest.TestCase):

    def test_frozen_inputs_and_counts(self):
        self.assertTrue(verify_frozen_inputs()['passed'])
        items, key = build_blinded_items()
        self.assertEqual((len(items), len(key)), (96, 96))
        self.assertEqual(len({row['blind_id'] for row in items}), 96)

    def test_judge_payload_is_blinded(self):
        items, _ = build_blinded_items()
        for item in items:
            text = json.dumps(item).lower()
            self.assertNotIn('"condition"', text)
            self.assertNotIn('eplus', text)
            self.assertNotIn('"harness', text)

    def test_strict_categorical_schema(self):
        value = {'item_id': 'TJ001', 'evidence_support': 'fully_supported', 'correctness': 'correct', 'request_suitability': 'appropriate', 'evidence_handling': 'supported_response', 'brief_justification': 'All material claims follow from the excerpts.', 'problematic_claims': []}
        self.assertEqual(parse_verdict(value, 'TJ001'), value)
        with self.assertRaises(ValueError):
            parse_verdict({**value, 'correctness': 'mostly correct'}, 'TJ001')

    def test_ties_are_not_forced(self):
        result = aggregate_category(['correct', 'partially_correct', 'incorrect'])
        self.assertTrue(result['unresolved_tie'])
        self.assertIsNone(result['outcome'])
        result = aggregate_category(['correct', 'correct', 'incorrect'])
        self.assertEqual(result['outcome'], 'correct')

    def test_provider_routes_are_pinned(self):
        for name in ('gemini', 'claude'):
            settings = openrouter_settings(MODELS[name])
            self.assertEqual(settings['provider']['only'], [MODELS[name]['provider']])
            self.assertFalse(settings['provider']['allow_fallbacks'])
            self.assertEqual(settings['reasoning'], {'enabled': False})
        self.assertEqual(MODELS['deepseek']['thinking'], {'type': 'disabled'})

    def test_cost_reservation_and_cap(self):
        items, _ = build_blinded_items()
        costs = estimate_costs(items)
        self.assertEqual(costs['planned_calls'], 288)
        self.assertLessEqual(TOTAL_CAP_USD, 2)
        for name, row in costs['by_judge'].items():
            self.assertLess(row['reserve_with_10_percent_calls_usd'], MODELS[name]['cap_usd'])

    def test_retry_policy_never_rejudges_valid_content(self):
        self.assertEqual(RETRY_POLICY['transport']['maximum_retries'], 2)
        self.assertEqual(RETRY_POLICY['format_repair']['maximum_calls'], 1)
        self.assertTrue(RETRY_POLICY['format_repair']['semantic_rejudging_forbidden'])

    def test_human_sheet_preserves_twenty_without_condition(self):
        sheet, key = build_human_sheet()
        self.assertEqual((len(sheet), len(key)), (20, 20))
        self.assertTrue(all(('condition' not in row and 'harness_outcome' not in row for row in sheet)))
        self.assertEqual(len({row['case_id'] for row in key}), 20)
if __name__ == '__main__':
    unittest.main()
