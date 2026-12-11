import json
import types
import pytest
from agents import v6_tutor_agent as tutor
from eval.cost_ledger import estimate_cost
from eval.system_validation.a4_tutor import run_t1

def _response(model='gpt-4o-2024-08-06'):
    raw = json.dumps({'answer': 'Reliability growth models use observed failures to estimate how reliability changes as faults are corrected. A time-between-failure model is one member of that family. Imagine recording longer intervals between each failure after successive fixes: those intervals provide evidence of reliability growth, although they do not guarantee that every fault has disappeared.', 'in_scope': True, 'citation_refs': [0, 1], 'response_type': 'grounded_text', 'presentation': {'kind': 'markdown', 'sections': []}, 'asset': None, 'misconception': None})
    usage = types.SimpleNamespace(prompt_tokens=1000, completion_tokens=100)
    return types.SimpleNamespace(id='mock-response', model=model, created=1, usage=usage, choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=raw))])

class _MockCompletions:

    def __init__(self, response):
        self.response = response
        self.calls = 0

    def create(self, **_):
        self.calls += 1
        return self.response

class _MockOpenAI:
    response = _response()
    instance = None

    def __init__(self, **_):
        self.chat = types.SimpleNamespace(completions=_MockCompletions(self.response))
        type(self).instance = self

@pytest.fixture
def isolated(tmp_path, monkeypatch):
    _MockOpenAI.instance = None
    monkeypatch.setattr(run_t1, 'OUT', tmp_path)
    monkeypatch.setattr(run_t1, 'TRACE', tmp_path / 'trace.jsonl')
    monkeypatch.setattr(run_t1, 'OUTPUTS', tmp_path / 'outputs.jsonl')
    monkeypatch.setattr(run_t1, 'STATUS', tmp_path / 'status.json')
    monkeypatch.setattr('openai.OpenAI', _MockOpenAI)
    monkeypatch.setattr(tutor, 'log_run', lambda **kwargs: estimate_cost(kwargs['model'], kwargs['input_tokens'], kwargs['output_tokens']))
    manifest = json.loads(run_t1.MANIFEST.read_text(encoding='utf-8'))
    baseline = run_t1._student_store_state()
    return (manifest, baseline)

def test_preflight_matches_frozen_inputs(monkeypatch):
    monkeypatch.setenv('EXTRACTOR_MODEL', 'gpt-4o-2024-08-06')
    manifest = json.loads(run_t1.MANIFEST.read_text(encoding='utf-8'))
    assert run_t1._preflight(manifest)['combined_sha256']

def test_mocked_smoke_preserves_full_trace_and_student_store(isolated):
    manifest, baseline = isolated
    case = min((x for x in manifest['cases'] if x['condition'] == 'E+'), key=lambda x: x['execution_order'])
    output = run_t1._run_case(case, manifest, baseline)
    assert output['outcome'] == 'first_pass'
    records = run_t1._records(run_t1.TRACE)
    assert [x['event'] for x in records] == ['case_started', 'provider_call_started', 'provider_response', 'attempt_logged', 'case_finished']
    attempt = next((x for x in records if x['event'] == 'attempt_logged'))
    assert attempt['request']['citations'] == case['citations']
    assert attempt['response']['raw_model_output']
    assert run_t1._spent() == pytest.approx(estimate_cost('gpt-4o-2024-08-06', 1000, 100))
    assert run_t1._student_store_state() == baseline

def test_e0_is_deterministic_and_never_constructs_openai(isolated, monkeypatch):
    manifest, baseline = isolated

    class Forbidden:

        def __init__(self, **_):
            raise AssertionError('provider constructed for E0')
    monkeypatch.setattr('openai.OpenAI', Forbidden)
    case = next((x for x in manifest['cases'] if x['condition'] == 'E0'))
    output = run_t1._run_case(case, manifest, baseline)
    assert output['outcome'] == 'deterministic_guard'
    assert not [x for x in run_t1._records(run_t1.TRACE) if x['event'] == 'provider_response']

def test_served_model_mismatch_stops_and_cost_is_retained(isolated, monkeypatch):
    manifest, baseline = isolated

    class Wrong(_MockOpenAI):
        response = _response('different-model')
    monkeypatch.setattr('openai.OpenAI', Wrong)
    case = min((x for x in manifest['cases'] if x['condition'] == 'E+'), key=lambda x: x['execution_order'])
    with pytest.raises(RuntimeError, match='served model mismatch'):
        run_t1._run_case(case, manifest, baseline)
    response = next((x for x in run_t1._records(run_t1.TRACE) if x['event'] == 'provider_response'))
    assert response['cost_usd'] is not None

def test_pre_call_budget_reserve_blocks_provider(isolated, monkeypatch):
    manifest, baseline = isolated
    monkeypatch.setattr(run_t1, 'CAP_USD', 1e-06)
    case = min((x for x in manifest['cases'] if x['condition'] == 'E+'), key=lambda x: x['execution_order'])
    with pytest.raises(RuntimeError, match='hard-cap reserve failed'):
        run_t1._run_case(case, manifest, baseline)
    assert _MockOpenAI.instance is None or _MockOpenAI.instance.chat.completions.calls == 0
