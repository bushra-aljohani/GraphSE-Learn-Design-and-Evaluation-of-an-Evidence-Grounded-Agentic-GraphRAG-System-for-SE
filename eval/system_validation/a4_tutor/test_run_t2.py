import json
import unittest
from eval.system_validation.a4_tutor.run_t2 import FormatError, GateError, cost_of, reasoning_tokens, request_settings, validate_response
from eval.system_validation.a4_tutor.t2_contracts import MODELS

def verdict(item_id='TJ001'):
    return {'item_id': item_id, 'evidence_support': 'fully_supported', 'correctness': 'correct', 'request_suitability': 'appropriate', 'evidence_handling': 'supported_response', 'brief_justification': 'The response is supported and answers the request.', 'problematic_claims': []}

def response(judge='gemini'):
    model = MODELS[judge]
    return {'model': model['model'], 'provider': model['provider'], 'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(verdict())}}], 'usage': {'prompt_tokens': 500, 'completion_tokens': 100, 'completion_tokens_details': {'reasoning_tokens': 0}, 'cost': 0.001}}

class T2RunnerTests(unittest.TestCase):

    def test_valid_response_gate(self):
        parsed, meta = validate_response('gemini', 'TJ001', response())
        self.assertEqual(parsed['correctness'], 'correct')
        self.assertEqual(meta['served_provider'], 'Google AI Studio')

    def test_provider_and_reasoning_mismatch_stop(self):
        value = response()
        value['provider'] = 'Other'
        with self.assertRaises(GateError):
            validate_response('gemini', 'TJ001', value)
        value = response()
        value['usage']['completion_tokens_details']['reasoning_tokens'] = 1
        with self.assertRaises(GateError):
            validate_response('gemini', 'TJ001', value)

    def test_malformed_and_incomplete_are_format_errors(self):
        value = response()
        value['choices'][0]['message']['content'] = 'not json'
        with self.assertRaises(FormatError):
            validate_response('gemini', 'TJ001', value)
        value = response()
        value['choices'][0]['finish_reason'] = 'length'
        with self.assertRaises(FormatError):
            validate_response('gemini', 'TJ001', value)

    def test_openrouter_requires_reported_cost(self):
        value = response()
        self.assertEqual(cost_of('gemini', value), (0.001, 'provider_reported'))
        value['usage'].pop('cost')
        with self.assertRaises(GateError):
            cost_of('gemini', value)

    def test_deepseek_uses_frozen_tariff_and_disables_thinking(self):
        value = response('deepseek')
        value['usage'].pop('cost')
        amount, basis = cost_of('deepseek', value)
        self.assertGreater(amount, 0)
        self.assertEqual(basis, 'frozen_peak_tariff_estimate')
        settings = request_settings('deepseek', [{'role': 'user', 'content': 'x'}])
        self.assertEqual(settings['extra_body'], {'thinking': {'type': 'disabled'}})

    def test_claude_omits_unsupported_temperature(self):
        settings = request_settings('claude', [{'role': 'user', 'content': 'x'}])
        self.assertNotIn('temperature', settings)
        self.assertFalse(settings['extra_body']['provider']['allow_fallbacks'])
if __name__ == '__main__':
    unittest.main()
