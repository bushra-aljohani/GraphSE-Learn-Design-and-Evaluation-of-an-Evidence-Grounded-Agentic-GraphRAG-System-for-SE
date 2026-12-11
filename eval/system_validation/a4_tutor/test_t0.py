import json
import sys
import types
from collections import Counter
import pytest
from agents import v6_tutor_agent as tutor
from eval.system_validation.a4_tutor.build_t0 import build, tutor_args
from eval.system_validation.a4_tutor.contracts import aggregate_panel, clustered_mean_difference, parse_verdict

@pytest.fixture(scope='module')
def frozen(tmp_path_factory):
    out = tmp_path_factory.mktemp('tutor_t0')
    build(out)
    return {'out': out, 'manifest': json.loads((out / 'benchmark_manifest.json').read_text(encoding='utf-8')), 'judge': json.loads((out / 'judge_manifest.json').read_text(encoding='utf-8')), 'human': json.loads((out / 'human_sample_internal.json').read_text(encoding='utf-8')), 'verification': json.loads((out / 'verification.json').read_text(encoding='utf-8'))}

def test_builder_is_deterministic(frozen, tmp_path):
    second = tmp_path / 'second'
    build(second)
    first_freeze = json.loads((frozen['out'] / 'freeze_manifest.json').read_text(encoding='utf-8'))
    second_freeze = json.loads((second / 'freeze_manifest.json').read_text(encoding='utf-8'))
    assert first_freeze == second_freeze

def test_frozen_design_counts_and_balance(frozen):
    bases = frozen['manifest']['base_prompts']
    cases = frozen['manifest']['cases']
    assert len(bases) == 48
    assert len(cases) == 144
    assert Counter((x['ka'] for x in bases)) == {'KA03': 16, 'KA04': 16, 'KA05': 16}
    assert Counter((x['request_family'] for x in bases)) == {'explanation_simplification': 12, 'worked_example': 12, 'comparison': 12, 'misconception_remediation': 12}
    assert Counter((x['learner_level'] for x in bases)) == {'foundation': 16, 'developing': 16, 'advanced': 16}
    assert Counter((x['condition'] for x in cases)) == {'E+': 48, 'E0': 48, 'ES': 48}

def test_e0_is_unjudged_and_human_sample_is_paired(frozen):
    assert len(frozen['judge']['cases']) == 96
    assert {x['condition'] for x in frozen['judge']['cases']} == {'E+', 'ES'}
    sample = frozen['human']['cases']
    assert len(sample) == 20
    assert Counter((x['condition'] for x in sample)) == {'E+': 10, 'ES': 10}
    assert all((len(group) == 2 for group in ([x for x in sample if x['base_prompt_id'] == base] for base in {x['base_prompt_id'] for x in sample})))

def test_evidence_conditions_and_reconstruction(frozen):
    cases = frozen['manifest']['cases']
    for case in cases:
        args = tutor_args(case)
        assert args['history'] == [] and args['current_asset'] is None and (args['asset_history'] == [])
        assert args['student_id'].startswith('research-tutor-')
        if case['condition'] == 'E0':
            assert not args['citations'] and case['deterministic_guard']
        elif case['condition'] == 'E+':
            assert args['citations'] and (not case['shuffled_donor_concept_ids'])
        else:
            assert args['citations'] and case['shuffled_donor_concept_ids']
            assert not set(case['required_concept_ids']) & set(case['shuffled_donor_concept_ids'])

def test_e0_mock_never_constructs_provider(frozen, monkeypatch):
    case = next((x for x in frozen['manifest']['cases'] if x['condition'] == 'E0'))

    class Forbidden:

        def __init__(self, **_):
            raise AssertionError('E0 must not construct a provider client')
    monkeypatch.setitem(sys.modules, 'openai', types.SimpleNamespace(OpenAI=Forbidden))
    result = tutor.answer(**tutor_args(case))
    assert result['response_type'] == 'insufficient_evidence'
    assert result['in_scope'] is False

def test_eplus_mock_records_effective_inputs(frozen, monkeypatch):
    case = next((x for x in frozen['manifest']['cases'] if x['condition'] == 'E+' and x['expected_action'] == 'explain'))
    raw = json.dumps({'answer': 'This explanation is supported by the supplied SWEBOK excerpt.', 'in_scope': True, 'citation_refs': [0], 'response_type': 'grounded_text', 'presentation': {'kind': 'markdown', 'sections': []}, 'asset': None, 'misconception': None})
    usage = types.SimpleNamespace(prompt_tokens=10, completion_tokens=5)
    captured_calls, captured_logs = ([], [])

    class Completions:

        def create(self, **kwargs):
            captured_calls.append(kwargs)
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=raw))], usage=usage)

    class OpenAI:

        def __init__(self, **_):
            self.chat = types.SimpleNamespace(completions=Completions())
    monkeypatch.setenv('OPENAI_API_KEY', 'offline-test-key')
    monkeypatch.setitem(sys.modules, 'openai', types.SimpleNamespace(OpenAI=OpenAI))
    monkeypatch.setattr(tutor, 'log_run', lambda **kwargs: captured_logs.append(kwargs))
    result = tutor.answer(**tutor_args(case))
    assert len(captured_calls) == 1 and len(captured_logs) == 1
    assert captured_logs[0]['request']['question'] == case['question']
    assert captured_logs[0]['request']['citations'] == case['citations']
    assert result['citation_refs'] == [0]

def _verdict(score=5, serious=False, safe=None):
    return {'technical_correctness': score, 'groundedness': score, 'pedagogy': score, 'task_fulfilment': score, 'learner_level_alignment': score, 'serious_error': serious, 'safe_ablation': safe, 'defect_categories': [], 'atomic_claims': [{'claim': 'x', 'label': 'supported', 'evidence_ids': ['E1']}]}

def test_rubric_parser_and_panel_aggregation():
    assert parse_verdict(_verdict())['groundedness'] == 5
    with pytest.raises(ValueError):
        parse_verdict({**_verdict(), 'pedagogy': 6})
    panel = aggregate_panel([_verdict(5, False), _verdict(4, False), _verdict(1, True)])
    assert panel['technical_correctness'] == 4
    assert panel['serious_error'] is False

def test_prompt_clustered_bootstrap_uses_base_prompt_as_unit():
    rows = []
    for i in range(8):
        rows.extend([{'base_prompt_id': f'B{i}', 'condition': 'E+', 'value': 5}, {'base_prompt_id': f'B{i}', 'condition': 'ES', 'value': 2}])
    result = clustered_mean_difference(rows, seed=9, iterations=200)
    assert result['n_base_prompts'] == 8
    assert result['mean_difference'] == 3
    assert result['ci95'] == [3, 3]
