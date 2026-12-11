"""Offline author trace reconstruction: real SDK, mock HTTP, temporary stores."""
import copy
import csv
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
import httpx
import openai
import pytest
from agents import mcq_agent
from eval import cost_ledger
from learner_model import policy, test_bank
from learner_model.db import SQLiteDB
CITATIONS = [{'node_id': 'c1', 'page': 12, 'section': '1.4', 'source_text_span': 'Coupling measures interdependence between modules.'}]
ITEM = {'question': 'Which property measures interdependence?', 'options': ['Coupling', 'Coverage', 'Latency'], 'correct_index': 0, 'explanation': 'Coupling measures interdependence between modules.', 'support_ref': 0}

@pytest.fixture
def audit(tmp_path, monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', '[REDACTED_SECRET]')
    monkeypatch.delenv('DATABASE_URL', raising=False)
    monkeypatch.delenv('OPENAI_BASE_URL', raising=False)
    monkeypatch.setattr(cost_ledger, 'DB_PATH', tmp_path / 'runs.db')
    monkeypatch.setattr(cost_ledger, 'CSV_PATH', tmp_path / 'cost.csv')
    durable = []
    monkeypatch.setattr(cost_ledger, 'log_record', lambda source, payload: durable.append((source, copy.deepcopy(payload))))
    monkeypatch.setattr(httpx.HTTPTransport, 'handle_request', lambda *a: pytest.fail('Unexpected network call'))
    return durable

def events():
    conn = sqlite3.connect(cost_ledger.DB_PATH.as_uri() + '?mode=ro', uri=True)
    try:
        return [json.loads(row[0]) for row in conn.execute("SELECT request_json FROM runs WHERE category='MCQTrace' ORDER BY id")]
    finally:
        conn.close()

def report(rows=None):
    rows = events() if rows is None else rows
    return cost_ledger.reconstruct_generation(rows, rows[0]['trace_id'])

def billing():
    if not cost_ledger.CSV_PATH.exists():
        return []
    with cost_ledger.CSV_PATH.open(newline='', encoding='utf-8') as f:
        return list(csv.DictReader(f))

def install_provider(monkeypatch, outputs, *, usage=True, choices=True):
    pending = iter(outputs)
    requests = []

    def handle(request):
        requests.append(json.loads(request.content))
        output = next(pending)
        if isinstance(output, BaseException):
            raise output
        if isinstance(output, int):
            return httpx.Response(output, headers={'retry-after-ms': '1'}, json={'error': {'message': 'offline transient failure'}})
        return httpx.Response(200, headers={'x-request-id': 'req-offline'}, json={'id': 'chatcmpl-offline', 'object': 'chat.completion', 'created': 1, 'model': 'gpt-4o-2024-08-06', 'system_fingerprint': 'offline-fingerprint', 'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': output if isinstance(output, str) else json.dumps(output)}}] if choices else [], 'usage': {'prompt_tokens': 100, 'completion_tokens': 50, 'total_tokens': 150} if usage else None})
    original = openai.DefaultHttpxClient
    monkeypatch.setattr(openai, 'DefaultHttpxClient', lambda **kw: original(transport=httpx.MockTransport(handle), **kw))
    return requests

@pytest.fixture
def bank(audit, tmp_path, monkeypatch):
    db = SQLiteDB(tmp_path / 'students.db')
    db.upsert_student('s1', 'test')
    monkeypatch.setattr(test_bank, 'get_db', lambda: db)
    monkeypatch.setattr(policy, 'get_ka_concept_ids', lambda ka: [{'id': 'c1', 'name': 'Coupling'}])
    from agents import orchestrator
    monkeypatch.setattr(orchestrator, 'node_bkt_update', lambda *a: pytest.fail('Author must not grade'))
    monkeypatch.setattr(orchestrator, 'submit_unsure', lambda *a, **kw: pytest.fail('Author must not grade'))
    yield db
    db.conn.close()

class Engine:

    def citations_for_node(self, concept_id):
        return CITATIONS

def test_success_preserves_effective_inputs_raw_and_validated_outputs(audit, monkeypatch):
    requests = install_provider(monkeypatch, [ITEM])
    result = mcq_agent.generate_mcq('Coupling', CITATIONS)
    assert result == mcq_agent.validate_mcq(ITEM, CITATIONS)
    rows = events()
    assert report()['status'] == 'validated'
    assert report()['replay_inputs_complete']
    request = next((e for e in rows if e['event_type'] == 'effective_request'))
    assert request['arguments'] == requests[0]
    assert request['arguments']['messages'][0]['content'] == mcq_agent.PROMPT
    assert request['arguments']['temperature'] == 0.2
    start = next((e for e in rows if e['event_type'] == 'attempt_started'))
    assert start['evidence'] == CITATIONS
    assert start['evidence_sha256'] == cost_ledger.audit_hash(CITATIONS)
    raw = next((e for e in rows if e['event_type'] == 'provider_response'))
    assert json.loads(raw['raw_output']) == ITEM
    validated = next((e for e in rows if e['event_type'] == 'validation_passed'))
    assert validated['validated_output']['support_quote'] == CITATIONS[0]['source_text_span']
    assert validated['transformation'] == 'server_evidence_attachment'
    assert validated['semantic_judgment'] == 'not_performed'
    assert len(billing()) == 1
    assert float(billing()[0]['cost_usd']) == cost_ledger.estimate_cost(mcq_agent.MODEL, 100, 50)
    assert report()['known_cost_usd'] == float(billing()[0]['cost_usd'])
    assert report()['cost_complete']
    mirror = [payload for source, payload in audit if source == 'mcq_generation']
    assert mirror == rows
    assert report(mirror + rows)['events'] == rows
    cost = next((payload for source, payload in audit if source == 'cost_ledger'))
    assert cost['trace_context']['trace_id'] == rows[0]['trace_id']

@pytest.mark.parametrize('bad,stage', [('{broken', 'parse'), ({**ITEM, 'correct_index': 99}, 'validation')])
def test_rejected_outputs_and_failed_check_are_reconstructable(audit, monkeypatch, bad, stage):
    install_provider(monkeypatch, [bad])
    with pytest.raises(ValueError):
        mcq_agent.generate_mcq('Coupling', CITATIONS)
    rows = events()
    assert report()['status'] == 'rejected'
    error = next((e for e in rows if e['event_type'] == 'attempt_error'))
    assert error['stage'] == stage and error['reason']
    assert any((e['event_type'] == 'provider_response' for e in rows))
    assert len(billing()) == 1 and billing()[0]['error']

def test_existing_bank_regeneration_chain_recovers_without_new_repair_policy(bank, monkeypatch):
    requests = install_provider(monkeypatch, [{**ITEM, 'correct_index': -1}, ITEM])
    public = test_bank.start_item('s1', 'KA03', 'c1', Engine())
    rows = events()
    summary = report()
    assert summary['status'] == 'stored'
    assert len(summary['attempts']) == 2
    starts = [e for e in rows if e['event_type'] == 'attempt_started']
    assert starts[1]['parent_attempt_id'] == starts[0]['attempt_id']
    assert starts[1]['attempt_kind'] == 'regeneration'
    assert requests[0] == requests[1]
    assert [e['outcome'] for e in rows if e['event_type'] == 'attempt_finished'] == ['rejected', 'validated']
    assert len(billing()) == 2
    assert 'trace_id' not in public and 'correct_index' not in public['question']
    assert bank.dump_rows('s1')['mastery_log'] == []
    before = len(rows)
    test_bank.start_item('s1', 'KA03', 'c1', Engine())
    assert len(events()) == before and len(requests) == 2

def test_exhausted_attempts_preserve_all_rejections(bank, monkeypatch):
    install_provider(monkeypatch, [{**ITEM, 'correct_index': 99}] * 3)
    with pytest.raises(ValueError, match='Could not author'):
        test_bank.start_item('s1', 'KA03', 'c1', Engine())
    assert report()['status'] == 'rejected'
    assert len(report()['attempts']) == 3
    assert len(billing()) == 3
    assert bank.get_record('test_item', 'mcq-v1::KA03::c1') is None

def test_partition_rejection_and_regenerated_candidate_are_recorded(bank, monkeypatch):
    from learner_model.question_registry import reserve
    reserve(bank, ITEM['question'], 'formative')
    install_provider(monkeypatch, [ITEM, {**ITEM, 'question': 'Which property concerns module interdependence?'}])
    test_bank.start_item('s1', 'KA03', 'c1', Engine())
    assert any((e.get('reason') == 'formative_overlap' for e in events()))
    assert report()['status'] == 'stored'
    assert len(report()['attempts']) == 2

def test_sdk_retry_is_observed_without_adding_an_author_attempt(audit, monkeypatch):
    requests = install_provider(monkeypatch, [429, ITEM])
    mcq_agent.generate_mcq('Coupling', CITATIONS)
    rows = events()
    assert len(requests) == 2
    assert len(report()['attempts']) == 1 and len(billing()) == 1
    assert [e['status_code'] for e in rows if e['event_type'] == 'transport_response'] == [429, 200]
    assert next((e for e in rows if e['event_type'] == 'provider_started'))['sdk_max_retries'] == 2
    assert not report()['cost_complete']

def test_provider_failure_is_terminal_and_does_not_leak_exception_text(audit, monkeypatch):
    requests = install_provider(monkeypatch, [401])
    with pytest.raises(openai.AuthenticationError):
        mcq_agent.generate_mcq('Coupling', CITATIONS)
    assert len(requests) == 1 and report()['status'] == 'failed'
    assert billing()[0]['input_tokens'] == '' and billing()[0]['cost_usd'] == ''
    assert not report()['cost_complete']
    error = next((e for e in events() if e['event_type'] == 'attempt_error'))
    assert error['reason'] is None and error['status_code'] == 401

def test_interrupted_request_preserves_start_and_interruption(audit, monkeypatch):
    install_provider(monkeypatch, [KeyboardInterrupt()])
    with pytest.raises(KeyboardInterrupt):
        mcq_agent.generate_mcq('Coupling', CITATIONS)
    assert report()['status'] == 'interrupted'
    assert not report()['cost_complete']
    prefix = events()[:next((i for i, e in enumerate(events()) if e['event_type'] == 'attempt_error'))]
    assert report(prefix)['status'] == 'incomplete'
    assert not report(prefix)['trace_complete']

def test_missing_event_cannot_be_misreported_as_complete(audit, monkeypatch):
    install_provider(monkeypatch, [ITEM])
    mcq_agent.generate_mcq('Coupling', CITATIONS)
    rows = events()
    assert report(rows[:2] + rows[3:])['status'] == 'incomplete'

def test_corrupted_or_conflicting_mirrors_are_not_silently_accepted(audit, monkeypatch):
    install_provider(monkeypatch, [ITEM])
    mcq_agent.generate_mcq('Coupling', CITATIONS)
    rows = events()
    duplicate = copy.deepcopy(rows[-1])
    duplicate['outcome'] = 'rejected'
    assert not report(rows + [duplicate])['integrity_ok']
    assert report(rows + [duplicate])['status'] == 'incomplete'
    duplicate['payload_sha256'] = cost_ledger.audit_hash({k: v for k, v in duplicate.items() if k != 'payload_sha256'})
    assert not report(rows + [duplicate])['integrity_ok']
    assert report([{**e, '_logged_at': 'durable timestamp'} for e in rows])['trace_complete']

def test_connection_failure_retains_all_sdk_transport_starts(audit, monkeypatch):
    monkeypatch.setattr(openai.OpenAI, '_calculate_retry_timeout', lambda *args: 0)
    requests = install_provider(monkeypatch, [httpx.ConnectError('private transport detail')] * 3)
    with pytest.raises(openai.APIConnectionError):
        mcq_agent.generate_mcq('Coupling', CITATIONS)
    assert len(requests) == 3
    assert report()['status'] == 'failed' and (not report()['cost_complete'])
    assert [e['transport_attempt'] for e in events() if e['event_type'] == 'transport_started'] == [1, 2, 3]
    assert 'private transport detail' not in json.dumps(events())

def test_missing_evidence_is_logged_without_a_provider_call(audit, monkeypatch):
    requests = install_provider(monkeypatch, [])
    with pytest.raises(ValueError, match='No source evidence'):
        mcq_agent.generate_mcq('Coupling', [])
    assert requests == [] and billing() == []
    assert report()['status'] == 'rejected'
    assert report()['known_cost_usd'] == 0

def test_missing_usage_stays_unknown(audit, monkeypatch):
    install_provider(monkeypatch, [ITEM], usage=False)
    mcq_agent.generate_mcq('Coupling', CITATIONS)
    assert report()['status'] == 'validated'
    assert not report()['cost_complete'] and billing()[0]['cost_usd'] == ''

def test_empty_provider_completion_preserves_response_before_parse_failure(audit, monkeypatch):
    install_provider(monkeypatch, [ITEM], choices=False)
    with pytest.raises(TypeError):
        mcq_agent.generate_mcq('Coupling', CITATIONS)
    response = next((e for e in events() if e['event_type'] == 'provider_response'))
    assert response['response_snapshot']['choices'] == []
    assert response['raw_output'] is None and report()['status'] == 'rejected'

def test_secrets_are_redacted_without_changing_effective_generation(audit, monkeypatch):
    secret = '[REDACTED_SECRET]'
    citations = [{**CITATIONS[0], 'api_key': secret, 'student_id': 'private-student', 'source_text_span': CITATIONS[0]['source_text_span'] + ' ' + secret}]
    requests = install_provider(monkeypatch, [{**ITEM, 'explanation': secret}])
    result = mcq_agent.generate_mcq('Coupling', citations)
    assert result['explanation'] == secret
    assert secret in requests[0]['messages'][1]['content']
    saved = json.dumps(events()) + json.dumps(audit) + cost_ledger.CSV_PATH.read_text()
    assert secret not in saved and 'private-student' not in saved
    assert report()['trace_complete'] and (not report()['replay_inputs_complete'])

def test_audit_unavailable_before_start_makes_no_paid_call(audit, monkeypatch):
    requests = install_provider(monkeypatch, [])
    monkeypatch.setattr(cost_ledger, 'log_record', lambda *a: (_ for _ in ()).throw(OSError('private connection string')))
    with pytest.raises(mcq_agent.GenerationAuditError, match='incomplete'):
        mcq_agent.generate_mcq('Coupling', CITATIONS)
    assert requests == [] and report()['status'] == 'incomplete'

def test_audit_failure_after_response_does_not_trigger_regeneration(bank, monkeypatch):
    requests = install_provider(monkeypatch, [ITEM])
    original = cost_ledger.log_record

    def fail_response(source, payload):
        if source == 'mcq_generation' and payload['event_type'] == 'provider_response':
            raise OSError('storage down')
        original(source, payload)
    monkeypatch.setattr(cost_ledger, 'log_record', fail_response)
    with pytest.raises(mcq_agent.GenerationAuditError):
        test_bank.start_item('s1', 'KA03', 'c1', Engine())
    assert len(requests) == 1 and report()['status'] == 'incomplete'
    assert bank.get_record('test_item', 'mcq-v1::KA03::c1') is None
    assert bank.dump_rows('s1')['mastery_log'] == []

def test_transport_logging_failure_does_not_create_sdk_retries(audit, monkeypatch):
    requests = install_provider(monkeypatch, [ITEM])
    original = cost_ledger.log_record

    def fail_transport(source, payload):
        if source == 'mcq_generation' and payload['event_type'] == 'transport_started':
            raise OSError('storage down')
        original(source, payload)
    monkeypatch.setattr(cost_ledger, 'log_record', fail_transport)
    with pytest.raises(mcq_agent.GenerationAuditError):
        mcq_agent.generate_mcq('Coupling', CITATIONS)
    assert len(requests) == 1 and report()['status'] == 'incomplete'

def test_terminal_mirror_failure_is_incomplete_and_stored_item_is_not_regenerated(bank, monkeypatch):
    requests = install_provider(monkeypatch, [ITEM])
    original = cost_ledger.log_record

    def fail_terminal(source, payload):
        if source == 'mcq_generation' and payload['event_type'] == 'request_finished':
            raise OSError('durable sink unavailable')
        original(source, payload)
    monkeypatch.setattr(cost_ledger, 'log_record', fail_terminal)
    with pytest.raises(mcq_agent.GenerationAuditError):
        test_bank.start_item('s1', 'KA03', 'c1', Engine())
    assert report()['status'] == 'incomplete'
    assert events()[-1]['event_type'] == 'audit_write_failed'
    assert bank.get_record('test_item', 'mcq-v1::KA03::c1') is not None
    public = test_bank.start_item('s1', 'KA03', 'c1', Engine())
    assert public['question']['question'] == ITEM['question']
    assert len(requests) == 1 and bank.dump_rows('s1')['mastery_log'] == []

def test_concurrent_requests_have_separate_trace_contexts(audit, monkeypatch):
    install_provider(monkeypatch, [ITEM, ITEM])
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda name: mcq_agent.generate_mcq(name, CITATIONS), ['Coupling', 'Module coupling']))
    assert len(results) == 2
    rows = events()
    starts = [e for e in rows if e['event_type'] == 'request_started']
    assert len({e['trace_id'] for e in starts}) == 2
    for start in starts:
        reconstructed = cost_ledger.reconstruct_generation(rows, start['trace_id'])
        assert reconstructed['status'] == 'validated' and len(reconstructed['attempts']) == 1

def test_legacy_cost_logging_and_nullable_usage_remain_compatible(audit):
    cost_ledger.log_run(category='Tutoring', provider='openai', model='gpt-4o-mini', step='legacy', ref_id='legacy', input_tokens=10, output_tokens=20)
    assert set(billing()[0]) == set(cost_ledger.CSV_HEADER)
    assert 'trace_context' not in audit[0][1]
    assert cost_ledger.estimate_cost('unknown', 10, 20) is None
    assert cost_ledger.estimate_cost('gpt-4o-mini', None, None) is None
