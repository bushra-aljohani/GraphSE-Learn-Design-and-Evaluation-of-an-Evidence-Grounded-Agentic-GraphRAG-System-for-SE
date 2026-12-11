from pathlib import Path
import learner_model.v6_learning as v6
from learner_model import db as db_module
from learner_model.db import SQLiteDB
from learner_model.test_runs import start_run
from learner_model import test_bank
from agents import orchestrator

def database(tmp_path, monkeypatch):
    db = SQLiteDB(Path(tmp_path) / 'student-v6.db')
    monkeypatch.setattr(v6, 'get_db', lambda: db)
    monkeypatch.setattr(db_module, '_db_singleton', db)
    return db

def test_session_freezes_only_studied_concepts(tmp_path, monkeypatch):
    db = database(tmp_path, monkeypatch)
    db.upsert_student('s1', 'pilot')
    v6.start_learning_session('s1', 'session-1')
    v6.record_turn('s1', 'session-1', 'c1', 'Coupling', 'free_question', 'Example?', 'Answer', ka_id='KA03')
    v6.record_turn('s1', 'session-1', 'c1', 'Coupling', 'free_question', 'Simpler?', 'Answer', ka_id='KA03')
    result = v6.finish_learning_session('s1', 'session-1')
    assert result['status'] == 'assessment_pending'
    assert result['assessment_blueprint']['concepts'] == [{'concept_id': 'c1', 'concept_name': 'Coupling', 'ka_id': 'KA03', 'engagement_state': 'engaged', 'first_seen_at': result['assessment_blueprint']['concepts'][0]['first_seen_at']}]
    assert result['assessment_blueprint']['minimum_questions'] == 1

def test_assessment_run_is_linked_to_learning_session(tmp_path, monkeypatch):
    db = database(tmp_path, monkeypatch)
    db.upsert_student('s1', 'pilot')
    v6.start_learning_session('s1', 'session-1')
    v6.record_turn('s1', 'session-1', 'c1', 'Coupling', 'initial_explanation', 'Start', 'Answer', ka_id='KA03')
    v6.finish_learning_session('s1', 'session-1')
    run = start_run('s1', 'KA03', 'practice', 'platform-session', run_id='run-1', source_learning_session_id='session-1')
    v6.link_assessment_run('s1', 'session-1', run['run_id'])
    assert db.get_record('v6_learning_session', 'session-1')['assessment_run_id'] == 'run-1'
    assert db.get_record('test_run', 'run-1')['student_id'] == 's1'

def test_recommendations_explain_their_evidence(tmp_path, monkeypatch):
    db = database(tmp_path, monkeypatch)
    db.upsert_student('s1', 'pilot')
    db.log_mastery(student_id='s1', concept_id='c1', p_before=0.3, p_after=0.28)
    db.log_interaction(student_id='s1', concept_id='c1', concept_name='Coupling', shown='', question='q', answer='a', correct=False, grading_label='incorrect')
    result = v6.recommendations('s1')
    assert result['policy_version'] == 'recommendation-v1'
    assert result['items'][0]['concept_id'] == 'c1'
    assert result['items'][0]['recommendation_type'] == 'weakness'
    assert '1 incorrect' in result['items'][0]['evidence']

def test_conversation_context_is_scoped_and_keeps_latest_asset(tmp_path, monkeypatch):
    db = database(tmp_path, monkeypatch)
    for student in ('s1', 's2'):
        db.upsert_student(student, 'pilot')
    v6.start_learning_session('s1', 'session-1')
    v6.start_learning_session('s2', 'session-2')
    asset = {'type': 'code', 'title': 'Branch example', 'content': "assert classify(0) == 'zero'", 'provenance': 'generated_illustration'}
    v6.record_turn('s1', 'session-1', 'branch', 'Branch Coverage', 'create_example', 'Show code', 'Here it is', asset=asset, ka_id='KA05')
    v6.record_turn('s2', 'session-2', 'branch', 'Branch Coverage', 'create_example', 'Show code', 'Other student', asset={**asset, 'content': 'private'}, ka_id='KA05')
    context = v6.conversation_context('s1', 'session-1', 'branch')
    assert context['latest_asset'] == asset
    assert all(('Other student' not in message['content'] for message in context['history']))
    assert all(('private' not in message['content'] for message in context['history']))

def test_context_rejects_cross_student_session(tmp_path, monkeypatch):
    db = database(tmp_path, monkeypatch)
    db.upsert_student('s1', 'pilot')
    db.upsert_student('s2', 'pilot')
    v6.start_learning_session('s1', 'session-1')
    try:
        v6.conversation_context('s2', 'session-1', 'branch')
    except KeyError:
        pass
    else:
        raise AssertionError('cross-student session context was exposed')

def test_session_satisfaction_is_changeable_versioned_and_separate_from_mastery(tmp_path, monkeypatch):
    db = database(tmp_path, monkeypatch)
    db.upsert_student('s1', 'pilot')
    v6.start_learning_session('s1', 'session-1')
    before = db.all_mastery('s1')
    first = v6.record_session_satisfaction('s1', 'session-1', 'bad', event_id='rating-1', concept_id='c1', turn_count=1)
    second = v6.record_session_satisfaction('s1', 'session-1', 'good', event_id='rating-2', concept_id='c1', turn_count=3)
    result = v6.session_satisfaction('s1', 'session-1')
    assert first['instrument_version'] == 'session-satisfaction-v1'
    assert second['rating'] == 'good'
    assert result['latest']['rating'] == 'good'
    assert result['latest']['turn_count'] == 3
    assert result['response_count'] == 2
    assert db.all_mastery('s1') == before

def test_session_satisfaction_rejects_invalid_rating_and_cross_student_access(tmp_path, monkeypatch):
    db = database(tmp_path, monkeypatch)
    db.upsert_student('s1', 'pilot')
    db.upsert_student('s2', 'pilot')
    v6.start_learning_session('s1', 'session-1')
    for action in (lambda: v6.record_session_satisfaction('s1', 'session-1', 'excellent', event_id='rating-1'), lambda: v6.session_satisfaction('s2', 'session-1')):
        try:
            action()
        except (ValueError, KeyError):
            pass
        else:
            raise AssertionError('invalid satisfaction access was accepted')

def test_latest_asset_survives_history_window_and_concepts_are_isolated(tmp_path, monkeypatch):
    db = database(tmp_path, monkeypatch)
    db.upsert_student('s1', 'pilot')
    v6.start_learning_session('s1', 'session-1')
    asset = {'type': 'code', 'title': 'CBD', 'content': 'class Component: pass', 'provenance': 'generated_illustration'}
    v6.record_turn('s1', 'session-1', 'cbd', 'CBD', 'create_example', 'example', 'answer', asset=asset, focus={'asset_id': 'a1'})
    for index in range(14):
        v6.record_turn('s1', 'session-1', 'cbd', 'CBD', 'explain', f'q{index}', f'a{index}')
    v6.record_turn('s1', 'session-1', 'coupling', 'Coupling', 'explain', 'q', 'coupling only')
    context = v6.conversation_context('s1', 'session-1', 'cbd', limit=12)
    assert context['latest_asset'] == asset
    assert context['focus'] == {'asset_id': 'a1'}
    assert context['turn_count'] == 15
    assert all(('coupling only' not in row['content'] for row in context['history']))

def test_misconception_is_deduplicated_recommended_reviewed_and_resolved(tmp_path, monkeypatch):
    db = database(tmp_path, monkeypatch)
    db.upsert_student('s1', 'pilot')
    first = v6.record_misconception('s1', 'session-1', 'c1', 'overgeneralization', {'student_claim': 'All branches means all paths', 'correction': 'Branch and path coverage differ'}, concept_name='Branch Coverage', ka_id='KA05', confidence=0.8, source_turn_id='t1')
    second = v6.record_misconception('s1', 'session-1', 'c1', 'overgeneralization', {'student_claim': 'Every path is covered', 'correction': 'Only branch outcomes are established'}, concept_name='Branch Coverage', ka_id='KA05', confidence=0.9, source_turn_id='t2')
    assert first['record_id'] == second['record_id']
    assert second['observations'] == 2
    recommendation = v6.recommendations('s1')['items'][0]
    assert recommendation['recommendation_type'] == 'misconception'
    assert recommendation['misconceptions'][0]['label'] == 'overgeneralization'
    reviewed = v6.review_misconception(first['record_id'], 'reviewer_1', 'confirm')
    assert reviewed['human_review_status'] == 'confirmed'
    resolved = v6.resolve_misconceptions('s1', 'c1', {'result': 'correct'}, source_attempt_id='a1')
    assert resolved[0]['resolution_state'] == 'resolved'
    assert v6.recommendations('s1')['open_misconceptions'] == 0

def test_unsure_is_not_a_misconception_signal(tmp_path, monkeypatch):
    database(tmp_path, monkeypatch)
    assert v6.list_misconceptions('s1') == []

def test_mcq_wrong_creates_signal_and_later_correct_resolves_it(tmp_path, monkeypatch):
    db = database(tmp_path, monkeypatch)
    monkeypatch.setattr(test_bank, 'get_db', lambda: db)
    monkeypatch.setattr(orchestrator, 'node_bkt_update', lambda state: {'p_before': 0.3, 'p_after': 0.2})
    db.upsert_student('s1', 'pilot')
    item = {'concept_id': 'c1', 'concept_name': 'Coupling', 'ka_id': 'KA03', 'question': 'Which is coupling?', 'options': ['dependency', 'internal focus'], 'correct_index': 0, 'explanation': 'Coupling is interdependence.'}
    db.put_record('test_item', 'item', item)
    db.put_record('test_attempt', 'a1', {'student_id': 's1', 'item_key': 'item', 'order': [0, 1], 'run_id': None})
    test_bank.answer_item('s1', 'a1', '1', False)
    assert v6.list_misconceptions('s1', False)[0]['method'] == 'objective_wrong_mcq'
    db.put_record('test_attempt', 'a2', {'student_id': 's1', 'item_key': 'item', 'order': [0, 1], 'run_id': None})
    test_bank.answer_item('s1', 'a2', '0', False)
    assert v6.list_misconceptions('s1', False) == []
