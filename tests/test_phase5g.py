"""Phase 5g: persistent transcripts, separated items and exact MCQ grading.

Temporary SQLite and fake graph/model responses: no paid calls or live data.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pytest
from fastapi.testclient import TestClient
from agents import orchestrator
from agents.mcq_agent import validate_mcq
from learner_model import bkt, sessions, test_bank, test_runs, policy, v6_learning
from learner_model import db as db_module
from learner_model.db import SQLiteDB
from learner_model.history import session_transcript
from learner_model.question_registry import reserve
CITATIONS = [{'node_id': 'c1', 'page': 12, 'source_text_span': 'Coupling measures interdependence between modules.'}]
ITEM = {'question': 'Which property measures interdependence between modules?', 'options': ['Coupling', 'Statement coverage', 'Execution time'], 'correct_index': 0, 'explanation': 'Coupling measures interdependence between modules.', 'support_quote': 'Coupling measures interdependence between modules.'}

class Engine:

    def retrieve(self, *args, **kwargs):
        return {'citations': CITATIONS}

@pytest.fixture
def env(tmp_path, monkeypatch):
    from eval import cost_ledger
    monkeypatch.setattr(cost_ledger, 'DB_PATH', tmp_path / 'runs.db')
    monkeypatch.setattr(cost_ledger, 'CSV_PATH', tmp_path / 'cost_ledger.csv')
    monkeypatch.setattr(cost_ledger, 'log_record', lambda *args: None)
    db = SQLiteDB(tmp_path / 'students.db')
    db.upsert_student('s1', 'test')
    monkeypatch.setattr(db_module, '_db_singleton', db)
    for module in (bkt, sessions, orchestrator, test_bank, test_runs, v6_learning):
        monkeypatch.setattr(module, 'get_db', lambda: db)
    monkeypatch.setattr(policy, 'get_ka_concept_ids', lambda ka: [{'id': 'c1', 'name': 'Coupling'}])
    monkeypatch.setattr(orchestrator, 'get_ka_concept_ids', lambda ka: [{'id': 'c1', 'name': 'Coupling'}])
    monkeypatch.setattr(orchestrator, 'pick_next_concept', lambda *a, **kw: {'concept_id': 'c1'})
    monkeypatch.setattr(test_bank, 'generate_mcq', lambda *a: dict(ITEM))
    yield db
    db.conn.close()

def test_bank_hides_key_reuses_item_and_grades_exactly_once(env, monkeypatch):
    public = test_bank.start_item('s1', 'KA03', 'c1', Engine())
    assert set(public['question']) == {'question', 'options', 'source', 'type'}
    assert 'citations' not in public
    chosen = next((o['id'] for o in public['question']['options'] if o['text'] == 'Coupling'))
    monkeypatch.setattr(test_bank, 'generate_mcq', lambda *a: pytest.fail('Stored item must be reused'))
    again = test_bank.start_item('s1', 'KA03', 'c1', Engine())
    assert again['attempt_id'] != public['attempt_id']
    result = test_bank.answer_item('s1', public['attempt_id'], chosen)
    assert result['grading']['label'] == 'correct'
    assert result['p_after'] > result['p_before']
    assert test_bank.answer_item('s1', public['attempt_id'], chosen) == result
    assert len(env.dump_rows('s1')['mastery_log']) == 1
    row = env.dump_rows('s1')['interactions'][0]
    assert row['feedback'] == ITEM['explanation']
    assert row['answer'] == 'Coupling'

def test_wrong_and_unsure_have_distinct_mastery_effects(env):
    public = test_bank.start_item('s1', 'KA03', 'c1', Engine())
    wrong = next((o['id'] for o in public['question']['options'] if o['text'] != 'Coupling'))
    result = test_bank.answer_item('s1', public['attempt_id'], wrong)
    assert result['grading']['label'] == 'incorrect'
    assert result['p_before'] == pytest.approx(0.3) and result['p_after'] == pytest.approx(0.336, abs=0.0005)
    assert result['grading']['why'] == ITEM['explanation'] and result['correct_answer'] == 'Coupling'
    second = test_bank.start_item('s1', 'KA03', 'c1', Engine())
    skipped = test_bank.answer_item('s1', second['attempt_id'], unsure=True)
    assert skipped['grading']['label'] == 'unsure'
    assert skipped['p_before'] == skipped['p_after']
    assert len(env.dump_rows('s1')['mastery_log']) == 1

def test_repeat_item_gets_a_new_option_order_and_still_updates_mastery(env):
    """Step 1: with one item for the concept, a repeat is served (no unseen item left) with a
    different option order, and every response - including the repeat - updates P(L)."""
    first = test_bank.start_item('s1', 'KA03', 'c1', Engine())
    order = lambda public: [o['text'] for o in public['question']['options']]
    correct = lambda public: next((o['id'] for o in public['question']['options'] if o['text'] == 'Coupling'))
    test_bank.answer_item('s1', first['attempt_id'], correct(first))
    previous = order(first)
    for _ in range(5):
        repeat = test_bank.start_item('s1', 'KA03', 'c1', Engine())
        assert order(repeat) != previous and sorted(order(repeat)) == sorted(previous)
        result = test_bank.answer_item('s1', repeat['attempt_id'], correct(repeat))
        assert result['p_after'] > result['p_before']
        previous = order(repeat)
    assert len(env.dump_rows('s1')['mastery_log']) == 6
    assert {r['rule_version'] for r in env.dump_rows('s1')['mastery_log']} == {'bkt-ca1994-std-v1'}
    exposure = env.get_record('item_exposure', 's1::c1')['items']['mcq-v1::KA03::c1']
    assert exposure['count'] == 6

def test_selection_serves_unseen_items_first_then_least_seen():
    keys = ['a', 'b', 'c']
    assert test_bank.choose_item_key(keys, {}) == 'a'
    assert test_bank.choose_item_key(keys, {'a': {'count': 1, 'last_at': 't1'}}) == 'b'
    seen = {'a': {'count': 2, 'last_at': 't3'}, 'b': {'count': 1, 'last_at': 't2'}, 'c': {'count': 1, 'last_at': 't1'}}
    assert test_bank.choose_item_key(keys, seen) == 'c'
    import random
    rng = random.Random(0)
    for n in (2, 3, 4):
        prev = list(range(n))
        for _ in range(50):
            new = test_bank.new_option_order(n, prev, rng)
            assert new != prev and sorted(new) == list(range(n))
            prev = new
    assert test_bank.new_option_order(1, [0]) == [0]

def test_wrong_answer_side_effects_stay_in_the_temporary_database(env, tmp_path):
    assert db_module.get_db() is env
    loaded = [m for name, m in sys.modules.items() if name.split('.')[0] in {'agents', 'api', 'learner_model'} and callable(getattr(m, 'get_db', None))]
    assert loaded and all((m.get_db() is env for m in loaded))
    public = test_bank.start_item('s1', 'KA03', 'c1', Engine())
    wrong = next((o['id'] for o in public['question']['options'] if o['text'] != 'Coupling'))
    test_bank.answer_item('s1', public['attempt_id'], wrong)
    rows = [r['payload'] for r in env.list_records('v6_misconception')]
    assert [(r['student_id'], r['concept_id'], r['method']) for r in rows] == [('s1', 'c1', 'objective_wrong_mcq')]
    assert Path(env.conn.execute('PRAGMA database_list').fetchone()[2]).parent == tmp_path

def test_test_run_groups_attempts_completes_once_and_supports_retake(env):
    run = test_runs.start_run('s1', 'KA03', 'practice', session_id='session-1', run_id='run-1')
    public = test_bank.start_item('s1', 'KA03', 'c1', Engine(), run_id=run['run_id'])
    duplicate = test_bank.start_item('s1', 'KA03', 'c1', Engine(), run_id=run['run_id'])
    assert duplicate['attempt_id'] == public['attempt_id']
    assert test_runs.get_run('s1', 'run-1')['attempt_ids'] == [public['attempt_id']]
    chosen = next((option['id'] for option in public['question']['options'] if option['text'] == 'Coupling'))
    test_bank.answer_item('s1', public['attempt_id'], chosen)
    completed = test_runs.complete_run('s1', 'run-1')
    assert completed['status'] == 'completed' and completed['correct'] == 1 and (completed['total'] == 1)
    assert completed['responses'][0]['selected_answer'] == 'Coupling'
    assert test_runs.complete_run('s1', 'run-1') == completed
    retake = test_runs.start_run('s1', 'KA03', 'practice', retake_of='run-1', run_id='run-2')
    assert retake['run_id'] != 'run-1' and retake['retake_of'] == 'run-1'
    assert [row['run_id'] for row in test_runs.list_runs('s1')] == ['run-2', 'run-1']

def test_incomplete_test_run_cannot_receive_a_score(env):
    test_runs.start_run('s1', 'KA03', run_id='unfinished')
    test_bank.start_item('s1', 'KA03', 'c1', Engine(), run_id='unfinished')
    with pytest.raises(ValueError, match='Every test question'):
        test_runs.complete_run('s1', 'unfinished')
    assert test_runs.get_run('s1', 'unfinished')['status'] == 'in_progress'

def test_question_preparation_failure_is_auditable(env):
    test_runs.start_run('s1', 'KA03', run_id='failed-run')
    failed = test_runs.fail_preparation('s1', 'failed-run', 'Only 2 valid questions were available')
    assert failed['status'] == 'preparation_failed'
    assert '2 valid questions' in failed['failure_reason']

def test_legacy_test_answers_are_exposed_as_a_labelled_historical_run(env):
    for index in range(3):
        env.log_interaction(student_id='s1', concept_id=f'legacy-{index}', shown='', question=f'Q{index}', answer=f'A{index}', correct=index == 0, session_id='old-session', mode='test', concept_name=f'Legacy {index}', grading_label='correct' if index == 0 else 'incorrect')
    historical = test_runs.list_runs('s1')
    assert len(historical) == 1
    assert historical[0]['legacy'] is True
    assert historical[0]['correct'] == 1 and historical[0]['total'] == 3
    assert historical[0]['responses'][0]['question'] == 'Q0'

def test_attempt_rejects_other_student_and_invalid_selection(env):
    public = test_bank.start_item('s1', 'KA03', 'c1', Engine())
    with pytest.raises(KeyError):
        test_bank.answer_item('s2', public['attempt_id'], '0')
    with pytest.raises(ValueError):
        test_bank.answer_item('s1', public['attempt_id'], '9')
    assert env.dump_rows('s1')['mastery_log'] == []

def test_partition_blocks_overlap_in_both_directions(env):
    assert reserve(env, ITEM['question'], 'formative')
    assert not reserve(env, ITEM['question'].upper().replace('?', '!'), 'test')
    with pytest.raises(ValueError, match='separate test question'):
        test_bank.start_item('s1', 'KA03', 'c1', Engine())
    assert reserve(env, 'Another question?', 'test')
    assert not reserve(env, 'another question!', 'formative')

def test_historical_formative_question_is_excluded(env):
    env.log_interaction(student_id='s1', concept_id='c1', shown='lesson', question=ITEM['question'], answer='Coupling', correct=True)
    with pytest.raises(ValueError, match='separate test question'):
        test_bank.start_item('s1', 'KA03', 'c1', Engine())

@pytest.mark.parametrize('change', [{'correct_index': 4}, {'correct_index': True}, {'options': ['same', 'same', 'other']}, {'options': ['one', 'two']}, {'support_quote': 'Invented evidence'}, {'explanation': ''}])
def test_invalid_mcqs_rejected(change):
    with pytest.raises(ValueError):
        validate_mcq({**ITEM, **change}, CITATIONS)

def test_valid_mcq():
    assert validate_mcq(ITEM, CITATIONS) == ITEM

def test_mcq_support_quote_accepts_harmless_unicode_and_spacing_differences():
    citations = [{**CITATIONS[0], 'source_text_span': 'Coupling  measures interdependence between modules.'}]
    item = {**ITEM, 'support_quote': 'Coupling measures interdependence between modules.'}
    assert validate_mcq(item, citations) == item

def test_mcq_support_reference_uses_server_owned_exact_source_text():
    generated = {key: value for key, value in ITEM.items() if key != 'support_quote'}
    validated = validate_mcq({**generated, 'support_ref': 0}, CITATIONS)
    assert validated['support_ref'] == 0
    assert validated['support_quote'] == CITATIONS[0]['source_text_span']

@pytest.mark.parametrize('support_ref', [-1, 1, '0', True])
def test_mcq_support_reference_must_select_an_available_excerpt(support_ref):
    generated = {key: value for key, value in ITEM.items() if key != 'support_quote'}
    with pytest.raises(ValueError, match='support reference is invalid'):
        validate_mcq({**generated, 'support_ref': support_ref}, CITATIONS)

def test_bank_prefers_exact_node_evidence(env):

    class ExactEngine:

        def citations_for_node(self, node_id):
            assert node_id == 'c1'
            return CITATIONS

        def retrieve(self, *args, **kwargs):
            pytest.fail('Exact assessment evidence must not use semantic entity linking')
    public = test_bank.start_item('s1', 'KA03', 'c1', ExactEngine())
    assert public['concept_id'] == 'c1'

def test_transcript_is_scoped_and_preserves_old_missing_feedback(env):
    sid = sessions.start_new_session('s1', {})
    env.log_interaction(student_id='s1', concept_id='c1', shown='Old lesson', question='Old question', answer='Old answer', correct=True, session_id=sid)
    env.log_followup(student_id='s1', concept_id='c1', question='Why?', answer='Because…', in_scope=True, session_id=sid)
    other = sessions.start_new_session('s1', {})
    env.log_interaction(student_id='s1', concept_id='c1', shown='New lesson', question='New question', answer='New answer', correct=True, session_id=other, feedback='Well done', grading_label='correct')
    result = session_transcript(env, 's1', sid)
    assert len(result['events']) == 2
    assert next((r for r in result['events'] if r['kind'] == 'interaction'))['feedback'] is None
    assert {r['kind'] for r in result['events']} == {'interaction', 'followup'}
    assert session_transcript(env, 's2', sid) is None

def test_api_contracts(env, monkeypatch):
    from api import main
    monkeypatch.setattr(main, 'get_db', lambda: env)
    monkeypatch.setattr(main, 'engine', Engine())
    client = TestClient(main.app)
    run = client.post('/test/runs/start', json={'student_id': 's1', 'ka_id': 'KA03', 'test_type': 'practice', 'run_id': 'api-run'})
    assert run.status_code == 200 and run.json()['status'] == 'preparing'
    public = client.post('/test/start', json={'student_id': 's1', 'ka_id': 'KA03', 'concept_id': 'c1', 'concept_name': 'ignored client name', 'run_id': 'api-run'})
    assert public.status_code == 200
    body = public.json()
    assert body['concept_name'] == 'Coupling'
    answer = next((o['id'] for o in body['question']['options'] if o['text'] == 'Coupling'))
    result = client.post('/test/answer', json={'student_id': 's1', 'attempt_id': body['attempt_id'], 'selected_option': answer})
    assert result.status_code == 200
    completed = client.post('/test/runs/api-run/complete', json={'student_id': 's1'})
    assert completed.status_code == 200 and completed.json()['correct'] == 1
    assert client.get('/students/s1/test-runs/api-run').json()['responses'][0]['concept_name'] == 'Coupling'
    sid = result.json()['session_id']
    transcript = client.get(f'/students/s1/sessions/{sid}')
    assert transcript.status_code == 200
    assert transcript.json()['events'][0]['feedback'] == ITEM['explanation']
    assert client.get(f'/students/s2/sessions/{sid}').status_code == 404

def test_phase5h_study_events_are_append_only_idempotent_and_scoped(env):
    env.log_study_event(event_id='event-1', student_id='s1', session_id='session-1', mode='flashcards', event_type='flipped', concept_id='c1', payload={'position': 2})
    env.log_study_event(event_id='event-1', student_id='s1', session_id='session-1', mode='flashcards', event_type='flipped', concept_id='c1', payload={'position': 999})
    env.log_study_event(event_id='event-2', student_id='s1', session_id='session-2', mode='learn', event_type='presented', concept_id='c1', payload={'question': 'Saved before an answer'})
    rows = env.list_study_events('s1', session_id='session-1')
    assert len(rows) == 1
    assert rows[0]['payload'] == {'position': 2}
    assert env.list_study_events('s1', mode='learn')[0]['payload']['question'] == 'Saved before an answer'
