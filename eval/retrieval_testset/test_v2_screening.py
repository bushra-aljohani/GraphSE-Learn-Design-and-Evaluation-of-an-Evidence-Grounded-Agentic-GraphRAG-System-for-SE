"""Offline tests for the isolated A-9 screening runner."""
import json
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from .v2_screening import FIELDS, SETTINGS, agreement, load_inputs, messages_for, parse, response_gate
from .v2_screening import call_once
from .providers import Journal, Budget

class ScreeningTests(unittest.TestCase):

    def verdict(self):
        return dict(query_id='q', answerable=True, leakage_free=False, gold_valid=True, reasons={f: 'source reason' for f in FIELDS})

    def response(self):
        return dict(model='deepseek-flash', usage=dict(prompt_tokens=50, completion_tokens=100), choices=[dict(finish_reason='stop', message=dict(content='{}', reasoning_content=''))])

    def test_parse(self):
        self.assertFalse(parse(json.dumps(self.verdict()), 'q')['pass'])

    def test_schema_rejects_missing_and_wrong_id(self):
        v = self.verdict()
        del v['gold_valid']
        with self.assertRaises(ValueError):
            parse(json.dumps(v), 'q')
        with self.assertRaises(ValueError):
            parse(json.dumps(self.verdict()), 'other')

    def test_string_boolean_rejected(self):
        v = self.verdict()
        v['answerable'] = 'false'
        with self.assertRaises(ValueError):
            parse(json.dumps(v), 'q')

    def test_missing_reasoning_stays_null(self):
        self.assertEqual(SETTINGS['extra_body'], {'thinking': {'type': 'disabled'}})
        self.assertIsNone(response_gate(self.response(), 100))

    def test_reasoning_hardstop(self):
        for field in ['count', 'content']:
            d = self.response()
            if field == 'count':
                d['usage']['reasoning_tokens'] = 1
            else:
                d['choices'][0]['message']['reasoning_content'] = 'reasoning'
            with self.assertRaises(ValueError):
                response_gate(d, 100)

    def test_cost_and_model_hardstops(self):
        for field in ['model', 'usage', 'length', 'bound']:
            d = self.response()
            if field == 'model':
                d['model'] = 'other'
            elif field == 'usage':
                del d['usage']['prompt_tokens']
            elif field == 'length':
                d['choices'][0]['finish_reason'] = 'length'
            else:
                d['usage']['completion_tokens'] = 1001
            with self.assertRaises(ValueError):
                response_gate(d, 100)

    def test_agreement(self):
        r = agreement([1, 1, 0, 0], [1, 0, 1, 0])
        self.assertEqual(r['raw_agreement'], 0.5)
        self.assertEqual(r['cohen_kappa'], 0)
        self.assertEqual(r['gwet_ac1'], 0)
        self.assertEqual(r['invalid_detection_sensitivity'], 0.5)
        self.assertEqual(r['false_acceptance_count'], 1)

    def test_real_inputs_and_no_labels_in_messages(self):
        q, labels, _ = load_inputs(Path(__file__).resolve().parent)
        self.assertEqual(len(q), 278)
        self.assertEqual(len(labels), 40)
        payload = json.loads(messages_for(q[0], [])[1]['content'])
        self.assertFalse(set(payload) & {'pass', 'reason', 'answerable', 'gold_validity', 'leakage', 'human_label'})

    def test_mock_call_durable_receipts_and_gate(self):
        with TemporaryDirectory(dir=Path(__file__).parent / 'artifacts') as temp:
            journal = Journal(Path(temp) / 'trace.jsonl')
            budget = Budget(journal, {'DeepSeek': 1.0})
            data = self.response()
            data['choices'][0]['message']['content'] = json.dumps(self.verdict())
            client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kwargs: SimpleNamespace(model_dump=lambda: data))))
            verdict = call_once(client, dict(query_id='q', input_bound=100, messages=[]), journal, budget)
            self.assertFalse(verdict['pass'])
            rows = journal.records()
            self.assertEqual([r['event'] for r in rows], ['budget_reserved', 'call_started', 'call_finished', 'screening_verdict'])
            self.assertIsNone(rows[-1]['reasoning_tokens'])
            self.assertGreater(rows[-2]['cost_usd'], 0)
            data['usage']['reasoning_tokens'] = 1
            with self.assertRaises(ValueError):
                call_once(client, dict(query_id='q', input_bound=100, messages=[]), journal, budget)
            self.assertEqual(journal.records()[-1]['event'], 'call_finished')
if __name__ == '__main__':
    unittest.main(verbosity=2)
