"""Offline G3-G5 tests: ECD-guided Author, combined Item Judge, research isolation
and tracing. Real OpenAI SDK, mocked HTTP, temporary stores; no network.

They test control flow, gates, records and costs. They say nothing about the
semantic quality of any specification or item: every model output is a fixture.
"""
import copy
import csv
import json
import sqlite3
from pathlib import Path
import httpx
import openai
import pytest
from agents import item_judge_agent, mcq_agent
from assessment import ecd_pipeline
from assessment.ecd_spec import ALLOWED_ACTIONS, load_registry
from eval import cost_ledger
from learner_model import policy, question_registry, test_bank
from learner_model.db import SQLiteDB
ROOT = Path(__file__).resolve().parents[1]
_REAL_CLIENT = openai.DefaultHttpxClient
COUPLING = 'CONCEPT::Principle::0476'
SEPARATION = 'CONCEPT::Principle::0475'
APPLICATION_FRAMEWORKS = 'CONCEPT::Artifact::0002'
DERIVED = {'abstain': False, 'claim': 'Given two component descriptions, the learner can identify which one separates its public interface from its implementation.', 'claim_support': ['E1'], 'expected_evidence': {'correct_response_shows': 'Recognises a component whose clients use only its public interface.', 'does_not_establish': 'Ability to design interfaces or apply encapsulation in code.', 'support': ['E1']}, 'task': {'given_information': 'Two short descriptions of a component and how clients use it.', 'assumptions': ['Clients of component B call only the operations listed in its interface.'], 'option_count': 3, 'distractor_targets': ['Treating any documented component as separated.', 'Confusing interface size with separation.']}, 'teaching_points': ['Separation of interface and implementation applies encapsulation.', 'Clients rely only on the public interface.']}
ABSTAIN = {'abstain': True, 'reason_code': 'insufficient_evidence', 'reason': 'The sentence only lists the term.'}

def item(n=3, support=0, **extra):
    return {'question': 'Which component separates its interface from its implementation?', 'options': [f'Option {i}' for i in range(n)], 'correct_index': 0, 'explanation': 'Its clients use only the published interface.', 'support_ref': support, **extra}

def verdict(decision='accept', answer=0, score=4, **extra):
    return {'independent_answer_index': answer, 'scores': {c: score for c in item_judge_agent.ECD_CRITERIA}, 'difficulty': 'medium', 'assumptions_contradictory': False, 'defects': [], 'decision': decision, 'rationale': 'fixture', **extra}

@pytest.fixture
def audit(tmp_path, monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', '[REDACTED_SECRET]')
    monkeypatch.setenv('DEEPSEEK_API_KEY', '[REDACTED_SECRET]')
    monkeypatch.delenv('DATABASE_URL', raising=False)
    monkeypatch.delenv('OPENAI_BASE_URL', raising=False)
    monkeypatch.delenv('MCQ_SPEC_MODE', raising=False)
    monkeypatch.delenv('JUDGE_MODEL', raising=False)
    monkeypatch.setattr(cost_ledger, 'DB_PATH', tmp_path / 'runs.db')
    monkeypatch.setattr(cost_ledger, 'CSV_PATH', tmp_path / 'cost.csv')
    durable = []
    monkeypatch.setattr(cost_ledger, 'log_record', lambda source, payload: durable.append((source, copy.deepcopy(payload))))
    monkeypatch.setattr(httpx.HTTPTransport, 'handle_request', lambda *a: pytest.fail('Unexpected network call'))
    monkeypatch.setattr(openai.OpenAI, '_calculate_retry_timeout', lambda *args: 0)
    return durable

@pytest.fixture
def isolated(audit, monkeypatch):
    """Any touch of student data, the question registry or grading fails the test."""
    from agents import orchestrator
    from learner_model import db as db_module
    fail = lambda *a, **kw: pytest.fail('Research pipeline touched student data or grading')
    for target, name in ((db_module, 'get_db'), (test_bank, 'get_db'), (orchestrator, 'node_bkt_update'), (orchestrator, 'submit_unsure'), (question_registry, 'reserve'), (test_bank, 'answer_item')):
        monkeypatch.setattr(target, name, fail)
    return audit

@pytest.fixture(scope='module')
def shared():
    return ecd_pipeline.Pipeline(design='application-v2')

class Provider:
    """Mock HTTP routed by system prompt: queues per call kind, records requests."""
    KINDS = {mcq_agent.SPEC_PROMPT_V2: 'spec', mcq_agent.ECD_PROMPT_V1: 'item', item_judge_agent.ECD_SYSTEM_V2: 'judge', item_judge_agent.ECD_SYSTEM_V3: 'judge', mcq_agent.SPEC_PROMPT: 'spec', mcq_agent.ECD_PROMPT: 'item', item_judge_agent.ECD_SYSTEM: 'judge', mcq_agent.PROMPT: 'legacy'}

    def __init__(self, monkeypatch, usage=True, tokens=(300, 120), **queues):
        self.queues = {k: list(v) for k, v in queues.items()}
        self.requests = []
        self.usage = usage
        self.tokens = tokens
        monkeypatch.setattr(openai, 'DefaultHttpxClient', lambda **kw: _REAL_CLIENT(transport=httpx.MockTransport(self.handle), **kw))

    def handle(self, request):
        body = json.loads(request.content)
        kind = self.KINDS[body['messages'][0]['content']]
        self.requests.append({'kind': kind, 'host': request.url.host, 'body': body})
        if not self.queues.get(kind):
            pytest.fail(f'Unexpected {kind} call')
        output = self.queues[kind].pop(0)
        if callable(output):
            output = output(body)
        if isinstance(output, int):
            return httpx.Response(output, json={'error': {'message': 'offline failure'}})
        return httpx.Response(200, headers={'x-request-id': f'req-{kind}'}, json={'id': f'cmpl-{kind}', 'object': 'chat.completion', 'created': 1, 'model': body['model'], 'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': output if isinstance(output, str) else json.dumps(output)}}], 'usage': {'prompt_tokens': self.tokens[0], 'completion_tokens': self.tokens[1], 'total_tokens': sum(self.tokens)} if self.usage else None})

    def count(self, kind=None):
        return sum((1 for r in self.requests if kind is None or r['kind'] == kind))

    def bodies(self, kind):
        return [r['body'] for r in self.requests if r['kind'] == kind]

def events(trace_id=None):
    if not cost_ledger.DB_PATH.exists():
        return []
    conn = sqlite3.connect(cost_ledger.DB_PATH.as_uri() + '?mode=ro', uri=True)
    try:
        rows = [json.loads(r[0]) for r in conn.execute("SELECT request_json FROM runs WHERE category='MCQTrace' ORDER BY id")]
    finally:
        conn.close()
    return [e for e in rows if trace_id is None or e['trace_id'] == trace_id]

def report(trace_id):
    return cost_ledger.reconstruct_generation(events(trace_id), trace_id)

def billing():
    if not cost_ledger.CSV_PATH.exists():
        return []
    with cost_ledger.CSV_PATH.open(newline='', encoding='utf-8') as f:
        return list(csv.DictReader(f))

def reviewed_item(shared, **extra):
    spec = shared.reviewed[COUPLING]
    return item(n=spec.task.option_count, support=[s.id for s in spec.sentences].index(spec.claim_support[0]), **extra)

def test_reviewed_concept_uses_its_approved_spec_and_bundle_without_a_spec_call(isolated, monkeypatch, shared):
    provider = Provider(monkeypatch, item=[reviewed_item(shared)], judge=[verdict()])
    result = shared.run(COUPLING)
    spec = shared.reviewed[COUPLING]
    assert result['status'] == 'recorded' and result['spec_path'] == 'reviewed'
    assert (provider.count('spec'), provider.count('item'), provider.count('judge')) == (0, 1, 1)
    message = provider.bodies('item')[0]['messages'][1]['content']
    for part in (spec.claim, spec.expected_evidence.correct_response_shows, spec.expected_evidence.does_not_establish, spec.task.given_information, *spec.task.assumptions, *spec.task.distractor_targets, *(s.text for s in spec.sentences)):
        assert part in message
    assert 'Number of options: 4' in message
    validated = next((e for e in events(result['trace_id']) if e['event_type'] == 'spec_validated'))
    assert validated['origin'] == 'reviewed' and validated['check']['semantic_support'] == 'unverified'

def test_item_output_contract_is_the_legacy_one_with_server_attached_evidence_and_assumptions(isolated, monkeypatch, shared):
    Provider(monkeypatch, item=[reviewed_item(shared)], judge=[verdict()])
    result = shared.run(COUPLING)
    spec = shared.reviewed[COUPLING]
    assert set(result['item']) == {'question', 'options', 'correct_index', 'explanation', 'support_ref', 'support_quote'}
    assert result['item']['support_quote'] == spec.sentences[0].text
    question = result['item']['question']
    assert question.startswith('Scenario assumptions:\nA1. Only the dependencies listed in the stem exist.')
    assert all((a in question for a in spec.task.assumptions))
    assert question.endswith('Which component separates its interface from its implementation?')

def test_derived_spec_is_assembled_by_the_server_and_validated_before_the_item_call(isolated, monkeypatch, shared):
    injected = {**DERIVED, 'status': 'approved', 'origin': 'reviewed', 'sentences': [{'id': 'E1', 'text': 'Invented text.'}], 'bundle_sha256': '0' * 64}
    provider = Provider(monkeypatch, spec=[injected], item=[item()], judge=[verdict()])
    result = shared.run(SEPARATION)
    assert result['status'] == 'recorded' and result['acceptance_status'] == 'ecd_auto_checked'
    assert [r['kind'] for r in provider.requests] == ['spec', 'item', 'judge']
    rows = events(result['trace_id'])
    spec = next((e for e in rows if e['event_type'] == 'spec_validated'))['spec']
    bundle = next((e for e in rows if e['event_type'] == 'evidence_bundle'))
    assert spec['origin'] == 'derived' and spec['status'] == 'auto_validated' and (spec['review'] is None)
    assert spec['sentences'] == bundle['bundle']['sentences'] and spec['bundle_sha256'] == bundle['bundle_sha256']
    assert spec['trace_id'] == result['trace_id']
    message = provider.bodies('item')[0]['messages'][1]['content']
    assert DERIVED['claim'] in message and 'A1. Clients of component B' in message and ('Number of options: 3' in message)

def test_derivation_is_blind_to_the_reviewed_spec(isolated, monkeypatch, shared):
    provider = Provider(monkeypatch, spec=[ABSTAIN])
    result = shared.run(COUPLING, spec_source='derive')
    assert result['spec_path'] == 'derived' and result['status'] == 'abstained'
    spec_message = json.dumps(provider.bodies('spec'))
    reviewed = shared.reviewed[COUPLING]
    assert reviewed.claim not in spec_message and reviewed.task.distractor_targets[0] not in spec_message

def test_spec_prompt_actions_match_the_g1_validator():
    assert mcq_agent.SPEC_ALLOWED_ACTIONS == ALLOWED_ACTIONS
    assert all((a in mcq_agent.SPEC_PROMPT_V2 for a in ALLOWED_ACTIONS))

def test_ineligible_concept_makes_no_model_call(isolated, monkeypatch, shared):
    provider = Provider(monkeypatch)
    result = shared.run(APPLICATION_FRAMEWORKS)
    assert result['status'] == 'ineligible' and result['reason'] == 'name_only'
    assert provider.count() == 0 and billing() == []
    summary = report(result['trace_id'])
    assert summary['status'] == 'ineligible' and summary['trace_complete'] and (summary['stages'] == {})

def test_model_abstention_stops_before_the_item_call(isolated, monkeypatch, shared):
    provider = Provider(monkeypatch, spec=[ABSTAIN])
    result = shared.run(SEPARATION)
    assert result['status'] == 'abstained' and result['reason'] == 'insufficient_evidence'
    assert (provider.count('spec'), provider.count('item'), provider.count('judge')) == (1, 0, 0)
    assert report(result['trace_id'])['pipeline']['spec_abstained'][0]['reason'] == ABSTAIN['reason']

@pytest.mark.parametrize('bad,rule', [({**DERIVED, 'claim': 'Given two components, the learner can explain why one is separated.'}, 'V5'), ({**DERIVED, 'claim_support': ['E9']}, 'V2'), ({**DERIVED, 'task': {**DERIVED['task'], 'option_count': 6}}, 'V6'), ({k: v for k, v in DERIVED.items() if k != 'expected_evidence'}, 'V1')])
def test_invalid_specs_never_reach_the_item_call(isolated, monkeypatch, shared, bad, rule):
    provider = Provider(monkeypatch, spec=[bad, bad])
    result = shared.run(SEPARATION)
    assert result['status'] == 'spec_rejected' and rule in result['reason']
    assert (provider.count('spec'), provider.count('item'), provider.count('judge')) == (2, 0, 0)
    repair = provider.bodies('spec')[1]['messages'][1]['content']
    assert 'rejected by the deterministic validator' in repair and rule in repair
    kinds = [e['attempt_kind'] for e in events(result['trace_id']) if e['event_type'] == 'attempt_started']
    assert kinds == ['initial', 'repair']

def test_a_repaired_spec_proceeds_and_malformed_output_is_a_rejected_attempt(isolated, monkeypatch, shared):
    provider = Provider(monkeypatch, spec=['{broken', DERIVED], item=[item()], judge=[verdict()])
    result = shared.run(SEPARATION)
    assert result['status'] == 'recorded'
    assert [r['kind'] for r in provider.requests] == ['spec', 'spec', 'item', 'judge']

def test_author_refuses_an_unvalidated_or_altered_spec_without_calling_the_provider(audit, monkeypatch, shared):
    provider = Provider(monkeypatch)
    spec = shared.reviewed[COUPLING].model_dump()
    citations = mcq_agent.spec_citations(spec)
    for bad, message in (({**spec, 'status': 'candidate'}, 'has not passed validation'), ({**spec, 'sentences': [{**spec['sentences'][0], 'text': 'Changed.'}] + spec['sentences'][1:]}, 'bundle hash'), (spec, 'own evidence sentences')):
        with pytest.raises(ValueError, match=message):
            mcq_agent.generate_mcq('Coupling', citations if bad is not spec else citations[:1], spec=bad)
    assert provider.count() == 0 and billing() == []

@pytest.mark.parametrize('bad,detail', [(item(n=4), 'exactly 3 options'), (item(support=None, support_quote='x'), 'support_ref'), (item(options=['All of the above', 'B', 'C']), 'all/none/both')])
def test_item_structure_failures_are_retried_then_rejected_without_judging(isolated, monkeypatch, shared, bad, detail):
    provider = Provider(monkeypatch, spec=[DERIVED], item=[bad] * 3)
    result = shared.run(SEPARATION)
    assert result['status'] == 'item_rejected' and detail in result['reason']
    assert (provider.count('spec'), provider.count('item'), provider.count('judge')) == (1, 3, 0)
    assert len(result['item_failures']) == 3

def test_item_support_must_be_a_spec_support_sentence(isolated, monkeypatch, shared):
    spec = shared.reviewed[COUPLING]
    outside = [s.id for s in spec.sentences]
    assert set(outside) <= set(spec.claim_support) | set(spec.expected_evidence.support)
    derived_spec = {**DERIVED, 'claim_support': ['E1']}
    bundle = shared.index.concepts[SEPARATION]
    assert bundle
    provider = Provider(monkeypatch, spec=[derived_spec], item=[item(support=1)] * 3)
    result = shared.run(SEPARATION)
    assert result['status'] == 'item_rejected' and 'support sentences' in result['reason']
    assert provider.count('judge') == 0

@pytest.mark.parametrize('kind,queues,expected_calls', [('spec', {'spec': [401]}, {'spec': 1, 'item': 0, 'judge': 0}), ('item', {'spec': [DERIVED], 'item': [401]}, {'spec': 1, 'item': 1, 'judge': 0})])
def test_provider_failure_stops_the_pipeline_and_stays_reconstructable(isolated, monkeypatch, shared, kind, queues, expected_calls):
    provider = Provider(monkeypatch, **queues)
    with pytest.raises(openai.AuthenticationError) as caught:
        shared.run(SEPARATION)
    trace_id = caught.value.ecd_trace_id
    assert {k: provider.count(k) for k in expected_calls} == expected_calls
    summary = report(trace_id)
    assert summary['status'] == 'failed' and summary['trace_complete']
    assert summary['stages'][kind]['outcomes'][-1] == 'failed' and (not summary['cost_complete'])
    assert 'research_item_recorded' not in summary['pipeline']

def test_judge_is_deepseek_sees_no_key_and_is_billed_separately(isolated, monkeypatch, shared):
    provider = Provider(monkeypatch, spec=[DERIVED], item=[item()], judge=[verdict()])
    result = shared.run(SEPARATION)
    judge = next((r for r in provider.requests if r['kind'] == 'judge'))
    assert judge['host'] == 'api.deepseek.com' and judge['body']['model'] == 'deepseek-chat' and (judge['body']['temperature'] == 0)
    payload = json.loads(judge['body']['messages'][1]['content'])
    assert 'correct_index' not in json.dumps(payload) and item()['explanation'] not in json.dumps(payload)
    assert payload['specification']['claim'] == DERIVED['claim']
    assert [(r['provider'], r['step']) for r in billing()] == [('openai', 'ecd_derivation'), ('openai', 'ecd_research_mcq'), ('deepseek', 'ecd_item_judge')]
    assert result['judge']['advisory'] is True and result['judge']['key_agreement'] is True

@pytest.mark.parametrize('judged,reason', [(verdict(decision='revise'), 'judge_decision_revise'), (verdict(answer=1), 'judge_key_disagreement'), (verdict(score=2), 'judge_score_below_3'), ({**verdict(), 'scores': {'clarity': 5}}, 'judge_invalid_verdict'), ('not json', 'judge_invalid_verdict'), (500, 'judge_failed')])
def test_anything_short_of_a_clean_judge_pass_is_not_accepted(isolated, monkeypatch, shared, judged, reason):
    Provider(monkeypatch, spec=[DERIVED], item=[item()], judge=[judged] * 3)
    result = shared.run(SEPARATION)
    assert result['status'] == 'recorded' and result['acceptance_status'] == 'ecd_not_accepted'
    assert reason in result['reason']
    release = report(result['trace_id'])['pipeline']['release_decision'][0]
    assert release['served_to_students'] is False and release['release'] == 'research_only'
    assert release['human_review'] == 'pending' and reason in release['reasons']

def test_auto_checked_is_never_reported_as_human_accepted(isolated, monkeypatch, shared):
    Provider(monkeypatch, spec=[DERIVED], item=[item()], judge=[verdict()])
    result = shared.run(SEPARATION)
    assert result['acceptance_status'] == 'ecd_auto_checked'
    assert 'ecd_human_accepted' not in json.dumps(events(result['trace_id']))

def test_research_items_never_reach_the_student_bank_or_bkt(isolated, monkeypatch, shared):
    Provider(monkeypatch, spec=[DERIVED], item=[item()], judge=[verdict()])
    result = shared.run(SEPARATION)
    assert result['research_key'].startswith('mcq-ecd-v1::') and (not result['research_key'].startswith('mcq-v1::'))
    record = report(result['trace_id'])['pipeline']['research_item_recorded'][0]
    assert record['namespace'] == 'mcq-ecd-v1' and record['stem_key'] == question_registry.stem_key(result['item']['question'])

def test_no_runtime_module_imports_the_research_pipeline():
    for folder in ('agents', 'api', 'learner_model', 'retrieval', 'auth', 'review'):
        for path in (ROOT / folder).rglob('*.py'):
            text = path.read_text(encoding='utf-8', errors='ignore')
            assert 'ecd_pipeline' not in text and 'assessment.ecd' not in text, path

class Engine:

    def citations_for_node(self, concept_id):
        return [{'node_id': 'c1', 'page': 12, 'section': '1.4', 'source_text_span': 'Coupling measures interdependence between modules.'}]

@pytest.fixture
def bank(audit, tmp_path, monkeypatch):
    db = SQLiteDB(tmp_path / 'students.db')
    db.upsert_student('s1', 'test')
    monkeypatch.setattr(test_bank, 'get_db', lambda: db)
    monkeypatch.setattr(policy, 'get_ka_concept_ids', lambda ka: [{'id': 'c1', 'name': 'Coupling'}])
    yield db
    db.conn.close()
LEGACY_ITEM = {'question': 'Which property measures interdependence?', 'options': ['Coupling', 'Coverage', 'Latency'], 'correct_index': 0, 'explanation': 'Coupling measures interdependence between modules.', 'support_ref': 0}

@pytest.mark.parametrize('mode', [None, 'legacy', 'research', ' Research '])
def test_quiz_me_is_unchanged_in_legacy_and_research_modes(bank, monkeypatch, mode):
    if mode is not None:
        monkeypatch.setenv('MCQ_SPEC_MODE', mode)
    provider = Provider(monkeypatch, legacy=[LEGACY_ITEM])
    public = test_bank.start_item('s1', 'KA03', 'c1', Engine())
    stored = bank.get_record('test_item', 'mcq-v1::KA03::c1')
    assert stored['source'] == 'test_bank_mcq_v1' and stored['question'] == LEGACY_ITEM['question']
    assert [r['kind'] for r in provider.requests] == ['legacy']
    assert provider.bodies('legacy')[0]['messages'] == [{'role': 'system', 'content': mcq_agent.PROMPT}, {'role': 'user', 'content': 'Concept: Coupling\n[0] (p.12) "Coupling measures interdependence between modules."'}]
    assert 'correct_index' not in public['question'] and (not any((k.startswith('mcq-ecd') for k in json.dumps(stored).split('"'))))

@pytest.mark.parametrize('mode,match', [('ecd', 'release approval'), ('shadow', 'Unknown MCQ_SPEC_MODE')])
def test_unreleased_or_unknown_modes_fail_closed_before_any_write_or_call(bank, monkeypatch, mode, match):
    monkeypatch.setenv('MCQ_SPEC_MODE', mode)
    provider = Provider(monkeypatch)
    with pytest.raises(ValueError, match=match):
        test_bank.start_item('s1', 'KA03', 'c1', Engine())
    assert provider.count() == 0 and bank.get_record('test_item', 'mcq-v1::KA03::c1') is None
    assert events() == []

def test_legacy_two_argument_call_is_unchanged(audit, monkeypatch):
    citations = Engine().citations_for_node('c1')
    provider = Provider(monkeypatch, legacy=[LEGACY_ITEM, LEGACY_ITEM])
    assert mcq_agent.generate_mcq('Coupling', citations) == mcq_agent.generate_mcq('Coupling', citations, spec=None)
    assert provider.bodies('legacy')[0] == provider.bodies('legacy')[1]
    assert provider.bodies('legacy')[0]['temperature'] == 0.2 and provider.bodies('legacy')[0]['model'] == mcq_agent.MODEL
    legacy_events = [e for e in events() if e['event_type'] in ('attempt_started', 'attempt_finished', 'effective_request')]
    assert not any(('call_stage' in e for e in legacy_events))
    assert [r['step'] for r in billing()] == ['test_bank_mcq', 'test_bank_mcq']

def test_legacy_baseline_arm_uses_exact_provenance_and_is_only_an_existing_item(isolated, monkeypatch, shared):
    provider = Provider(monkeypatch, legacy=[{**LEGACY_ITEM, 'options': ['A', 'B', 'C']}])
    result = ecd_pipeline.run_legacy_baseline(shared, COUPLING)
    assert result['status'] == 'recorded' and result['acceptance_status'] == 'legacy_existing'
    message = provider.bodies('legacy')[0]['messages'][1]['content']
    span = shared.index.concepts[COUPLING]['provenance'][0]['source_text_span']
    assert message == f'Concept: Coupling\n[0] (p.86) "{span}"'
    assert result['research_key'].startswith('mcq-ecd-v1-legacy-baseline::')

def test_success_trace_links_evidence_spec_item_judge_and_costs(isolated, monkeypatch, shared):
    Provider(monkeypatch, spec=[DERIVED], item=[item()], judge=[verdict()])
    result = shared.run(SEPARATION)
    summary = report(result['trace_id'])
    assert summary['status'] == 'recorded' and summary['trace_complete'] and summary['cost_complete']
    assert {k: v['provider_calls'] for k, v in summary['stages'].items()} == {'spec': 1, 'item': 1, 'judge': 1}
    spec_cost = cost_ledger.estimate_cost(mcq_agent.MODEL, 300, 120)
    judge_cost = cost_ledger.estimate_cost('deepseek-chat', 300, 120)
    assert summary['stages']['judge']['known_cost_usd'] == judge_cost
    assert summary['known_cost_usd'] == pytest.approx(2 * spec_cost + judge_cost)
    rows = summary['events']
    started = next((e for e in rows if e['event_type'] == 'ecd_pipeline_started'))
    assert set(started['prompts']) == {'spec', 'item', 'judge'} and started['source_snapshot'] == shared.index.snapshot
    assert set(started['code_sha256']) >= {'ecd_pipeline.py', 'ecd_spec.py', 'ecd_evidence.py', 'item_judge_agent.py'}
    bundle = next((e for e in rows if e['event_type'] == 'evidence_bundle'))
    assert bundle['semantic_sufficiency'] == 'unassessed'
    record = summary['pipeline']['research_item_recorded'][0]
    assert record['bundle_sha256'] == bundle['bundle_sha256'] and record['evidence_record_sha256'] == bundle['record_sha256']
    assert record['judge']['auto_check_passed'] and record['spec']['claim'] == DERIVED['claim']
    trace_rows = [p for s, p in isolated if s == 'cost_ledger']
    assert {p['trace_context']['trace_id'] for p in trace_rows} == {result['trace_id']}
    assert [p['trace_context']['call_stage'] for p in trace_rows] == ['spec', 'item', 'judge']

def test_unknown_usage_stays_unknown_per_stage(isolated, monkeypatch, shared):
    Provider(monkeypatch, usage=False, spec=[DERIVED], item=[item()], judge=[verdict()])
    summary = report(shared.run(SEPARATION)['trace_id'])
    assert not summary['cost_complete'] and all((not s['cost_complete'] for s in summary['stages'].values()))
    assert all((r['cost_usd'] == '' for r in billing()))

def test_secrets_never_reach_traces_or_ledgers(isolated, monkeypatch, shared):
    Provider(monkeypatch, spec=[DERIVED], item=[item()], judge=[verdict()])
    shared.run(SEPARATION)
    saved = json.dumps(events()) + json.dumps(isolated) + cost_ledger.CSV_PATH.read_text()
    assert '[REDACTED_SECRET]' not in saved and '[REDACTED_SECRET]' not in saved

def test_dry_run_plans_without_any_model_call(isolated, monkeypatch, capsys):
    from scripts import run_ecd_research_batch as batch
    provider = Provider(monkeypatch)
    batch.main(['--sample', '--arms', 'ecd', 'legacy', '--design', 'application-v2'])
    plan = json.loads(capsys.readouterr().out.split('Dry run')[0])
    assert provider.count() == 0 and plan['concepts'] == 33
    assert plan['paths'] == {'ecd:derived': 18, 'ecd:ineligible': 6, 'ecd:reviewed': 9, 'legacy:legacy': 33}

def test_sample_is_stratified_deterministic_and_excludes_reviewed(shared):
    from scripts.run_ecd_research_batch import select_sample
    sample = select_sample(shared, per_cell=2)
    assert sample == select_sample(shared, per_cell=2) and len(sample) == 24
    assert not set(sample) & set(shared.reviewed)

def test_batch_accounts_for_every_start_and_stops_at_the_budget(isolated, monkeypatch, shared, tmp_path):
    from scripts import run_ecd_research_batch as batch
    provider = Provider(monkeypatch, item=[reviewed_item(shared)], judge=[verdict()], spec=[401])
    report_ = batch.run_batch(shared, [COUPLING, APPLICATION_FRAMEWORKS, SEPARATION], max_usd=1.0, run_id='t1', out=tmp_path)
    rows = [json.loads(line) for line in (tmp_path / 't1/results.jsonl').read_text(encoding='utf-8').splitlines()]
    assert [r['status'] for r in rows] == ['recorded', 'ineligible', 'failed']
    assert rows[2]['trace_id'] and rows[2]['exception_type'] == 'AuthenticationError'
    assert rows[2]['charged_usd'] == rows[2]['planned']['worst_usd']
    assert report_['status_counts'] == {'ecd:failed': 1, 'ecd:ineligible': 1, 'ecd:recorded': 1}
    with pytest.raises(ValueError, match='Refusing to reuse'):
        batch.run_batch(shared, [COUPLING], max_usd=1.0, run_id='t1', out=tmp_path)
    calls = provider.count()
    tight = batch.run_batch(shared, [COUPLING, SEPARATION], max_usd=0.0001, run_id='t2', out=tmp_path)
    assert tight['budget_stopped'] and tight['status_counts'] == {'ecd:skipped_budget': 2}
    assert provider.count() == calls

def test_batch_refuses_to_start_without_credentials(isolated, monkeypatch, shared, tmp_path):
    from scripts import run_ecd_research_batch as batch
    monkeypatch.delenv('DEEPSEEK_API_KEY')
    provider = Provider(monkeypatch)
    with pytest.raises(RuntimeError, match='DEEPSEEK_API_KEY'):
        batch.run_batch(shared, [COUPLING], max_usd=1.0, run_id='t3', out=tmp_path)
    assert provider.count() == 0 and (not (tmp_path / 't3').exists())

def test_registry_and_g2_sources_are_unchanged_by_the_pipeline(shared):
    assert shared.registry == load_registry(ROOT / 'assessment/ecd_reference/reference_specs.v1.json')
    coverage = json.loads((ROOT / 'assessment/ecd_evidence/coverage.v1.json').read_text(encoding='utf-8'))
    assert coverage['source_snapshot'] == shared.index.snapshot

def test_batch_stops_when_actual_cost_exceeds_its_estimate(isolated, monkeypatch, shared, tmp_path):
    from scripts import run_ecd_research_batch as batch
    provider = Provider(monkeypatch, tokens=(2000000, 10), item=[reviewed_item(shared)], judge=[verdict()])
    summary = batch.run_batch(shared, [COUPLING, SEPARATION], max_usd=5.0, run_id='t4', out=tmp_path)
    rows = [json.loads(line) for line in (tmp_path / 't4/results.jsonl').read_text(encoding='utf-8').splitlines()]
    assert [r['status'] for r in rows] == ['recorded', 'skipped_estimate_exceeded']
    assert summary['stop_reason'] == 'estimate_exceeded' and provider.count() == 2
    assert rows[0]['reported_tokens']['item']['input_tokens'] == 2000000
    assert summary['reported_tokens']['judge']['calls'] == 1

def test_provider_keys_are_loaded_selectively_and_never_printed(monkeypatch, tmp_path, capsys):
    from scripts import run_ecd_research_batch as batch
    (tmp_path / '.env').write_text('OPENAI_API_KEY=sk-a-file-key\nDEEPSEEK_API_KEY=sk-b-file-key\nDATABASE_URL=postgres://x\n')
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)
    monkeypatch.delenv('DATABASE_URL', raising=False)
    assert batch.load_provider_keys(tmp_path) == {'OPENAI_API_KEY': True, 'DEEPSEEK_API_KEY': True}
    import os
    assert 'DATABASE_URL' not in os.environ and 'sk-a-file-key' not in capsys.readouterr().out

def test_defect_cases_are_labelled_before_judging_and_export_keeps_every_start(isolated, monkeypatch, shared, tmp_path):
    from scripts import export_ecd_research_run as export, run_ecd_defect_test as defects
    from scripts import run_ecd_research_batch as batch
    Provider(monkeypatch, spec=[DERIVED], item=[reviewed_item(shared), item()], judge=[verdict(), verdict()], legacy=[{**LEGACY_ITEM, 'options': ['A', 'B', 'C']}])
    batch.run_batch(shared, [COUPLING, SEPARATION, APPLICATION_FRAMEWORKS], max_usd=1.0, run_id='g6', out=tmp_path, arms=('ecd',))
    cases_path = defects.build('g6', out=tmp_path)
    cases = json.loads(cases_path.read_text(encoding='utf-8'))['cases']
    assert len(cases) == 12 and [c['defect_type'] for c in cases].count('wrong_key') == 3
    assert not (tmp_path / 'g6/defect_test/predictions.jsonl').exists()
    for c in cases:
        assert c['label'] == 'defective' and c['modified'] != {'spec': c['original']['spec'], 'item': c['original']['item']}
        assert c['modified_sha256'] == cost_ledger.audit_hash(c['modified'])
    rule_case = next((c for c in cases if c['defect_type'] == 'illegitimate_assumption'))
    assert rule_case['modified']['spec']['task']['assumptions'][-1] in rule_case['modified']['item']['question']
    with pytest.raises(ValueError, match='Refusing to overwrite'):
        defects.build('g6', out=tmp_path)
    Provider(monkeypatch, judge=[verdict(answer=0) if c['defect_type'] == 'wrong_key' else verdict() if c['case_id'] == rule_case['case_id'] else verdict(decision='reject', score=2) for c in cases])
    defects.judge('g6', max_usd=1.0, out=tmp_path)
    scored = defects.score('g6', out=tmp_path)
    assert scored['by_type']['wrong_key']['detected'] == 3 and scored['by_type']['illegitimate_assumption']['detected'] == 2
    assert all((r['status'] == 'judged' for r in scored['rows']))
    m = export.export(['g6'], out=tmp_path)
    records = json.loads((tmp_path / 'g6/export.json').read_text(encoding='utf-8'))
    assert [r['status'] for r in records] == ['recorded', 'recorded', 'ineligible']
    assert all((a['raw_output'] for r in records for a in r['attempts']))
    assert m['status_by_arm'] == {'ecd | ineligible': 1, 'ecd | recorded': 2} and m['starts'] == 3
    blind = (tmp_path / 'g6/review_blind.jsonl').read_text(encoding='utf-8')
    assert 'correct_index' not in blind and '"arm"' not in blind and ('judge' not in blind)
    key = json.loads((tmp_path / 'g6/review_key.json').read_text(encoding='utf-8'))
    assert len(key) == 2 and all(('correct_option' in v and v['arm'] == 'ecd' for v in key.values()))
