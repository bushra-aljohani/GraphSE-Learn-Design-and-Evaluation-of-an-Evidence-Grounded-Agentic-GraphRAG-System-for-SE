"""Step 5: parallel pre/post forms, single-approver activation, admin-opened post-test, and the
guarantee that reserved pre/post items are never served in Progress check or Quiz me.
Temporary SQLite; no network, no model call."""
import pytest
from learner_model import assessment_forms, parallel_forms, test_bank
from learner_model import db as db_module
from learner_model.db import SQLiteDB
APPROVER = 'researcher'
CONCEPTS = [{'concept_id': 'c1', 'name': 'Coupling'}, {'concept_id': 'c2', 'name': 'Cohesion'}]

@pytest.fixture
def env(tmp_path, monkeypatch):
    db = SQLiteDB(tmp_path / 'students.db')
    monkeypatch.setattr(db_module, '_db_singleton', db)
    for module in (assessment_forms, parallel_forms, test_bank):
        monkeypatch.setattr(module, 'get_db', lambda: db)
    db.upsert_student('s-learner', 'test')
    yield db
    db.conn.close()

def _item(cid, slot, q, decision='approve'):
    return {'item_id': f'bank-generation-v1::{cid}::{slot}', 'concept_id': cid, 'slot': slot, 'question': q, 'options': ['Right', 'Wrong 1', 'Wrong 2', 'Wrong 3'], 'correct_index': 0, 'explanation': 'Because.', 'decision': decision, 'generator_label': 'mcq-evidence-author-v1-ref', 'content_sha256': 'x' * 64}

def _reviewed():
    return [_item('c1', 'pre', 'C1 pre?'), _item('c1', 'post', 'C1 post?'), _item('c1', 'pre-spare', 'C1 pre spare?'), _item('c1', 'post-spare', 'C1 post spare?'), _item('c2', 'pre', 'C2 pre?', decision='reject'), _item('c2', 'pre-spare', 'C2 pre spare?'), _item('c2', 'post', 'C2 post?'), _item('c2', 'post-spare', 'C2 post spare?')]

def test_forms_are_parallel_and_a_spare_fills_a_rejected_primary():
    forms = parallel_forms.build_forms(_reviewed(), CONCEPTS, version='v1', approver=APPROVER)
    pre, post = (forms['pre'], forms['post'])
    assert [i['concept_id'] for i in pre['items']] == [i['concept_id'] for i in post['items']] == ['c1', 'c2']
    assert [i['question'] for i in pre['items']] == ['C1 pre?', 'C2 pre spare?']
    assert [i['question'] for i in post['items']] == ['C1 post?', 'C2 post?']
    assert not {i['question'] for i in pre['items']} & {i['question'] for i in post['items']}
    assert pre['kind'] == 'entry_pretest' and post['kind'] == 'exit_posttest' and (forms['missing'] == [])

def test_concept_missing_a_form_is_left_out_of_both_forms():
    reviewed = [r for r in _reviewed() if not (r['concept_id'] == 'c2' and r['slot'].startswith('post'))]
    forms = parallel_forms.build_forms(reviewed, CONCEPTS, version='v1', approver=APPROVER)
    assert [i['concept_id'] for i in forms['pre']['items']] == ['c1'] == [i['concept_id'] for i in forms['post']['items']]
    assert forms['missing'] == [{'concept_id': 'c2', 'name': 'Cohesion', 'missing': ['post']}]

def test_single_approver_activation_fails_closed(env):
    forms = parallel_forms.build_forms(_reviewed(), CONCEPTS, version='v1', approver=APPROVER)
    unapproved = {**forms['pre'], 'items': [{**forms['pre']['items'][0], 'approved_by': 'someone-else'}]}
    with pytest.raises(ValueError, match="lacks the approver's explicit approval"):
        parallel_forms.activate_single_approver(unapproved)
    with pytest.raises(ValueError, match='only to the pre-test and post-test'):
        parallel_forms.activate_single_approver({**forms['pre'], 'kind': 'other'})
    parallel_forms.activate_single_approver(forms['pre'], reserved_items=_reviewed())
    assert assessment_forms.active_form('entry_pretest')['form_id'] == forms['pre']['form_id']
    record = env.get_record('assessment_activation', forms['pre']['form_id'])
    assert record['approval_mode'] == 'single_approver' and record['approver'] == APPROVER

def test_post_test_opens_only_when_the_admin_opens_it(env):
    forms = parallel_forms.build_forms(_reviewed(), CONCEPTS, version='v1', approver=APPROVER)
    parallel_forms.activate_single_approver(forms['post'])
    status = assessment_forms.status('s-learner', 'exit_posttest')
    assert status['configured'] and (not status['open']) and (not status['available'])
    with pytest.raises(ValueError, match='not open yet'):
        assessment_forms.start('s-learner', 'exit_posttest')
    parallel_forms.set_window(True, admin='admin@test')
    started = assessment_forms.start('s-learner', 'exit_posttest')
    assert sorted((i['concept_id'] for i in started['items'])) == ['c1', 'c2']
    result = assessment_forms.submit('s-learner', started['instance_id'], [])
    assert result['kind'] == 'exit_posttest' and result['total'] == 2
    assert assessment_forms.status('s-learner', 'exit_posttest')['completed'] is True
    parallel_forms.set_window(False, admin='admin@test')
    assert assessment_forms.status('s-learner', 'exit_posttest')['open'] is False

def test_reserved_pre_post_items_are_never_served_in_progress_check_or_quiz_me(env, monkeypatch):
    """Progress check and Quiz me both draw through test_bank.start_item."""
    monkeypatch.setattr(test_bank, 'spec_mode', lambda: 'legacy')
    from learner_model import policy
    monkeypatch.setattr(policy, 'get_ka_concept_ids', lambda ka: [{'id': 'c1', 'name': 'Coupling'}])
    reserved = _item('c1', 'pre', 'Reserved pre-test question?')
    practice = _item('c1', 'practice-1', 'Released practice question?')
    env.put_record('test_item', 'mcq-v1::KA03::c1', {**reserved, 'concept_id': 'c1', 'concept_name': 'Coupling', 'ka_id': 'KA03', 'source': 'test_bank_mcq_v1'})
    env.put_record('test_item', 'bank-v1::KA03::c1::practice-1', {**practice, 'concept_id': 'c1', 'concept_name': 'Coupling', 'ka_id': 'KA03', 'source': 'bank-generation-v1'})
    env.put_record('released_practice', 'c1', {'item_keys': ['bank-v1::KA03::c1::practice-1']})
    parallel_forms.reserve_items(env, [reserved])
    served = {test_bank.start_item(f's{i}', 'KA03', 'c1', engine=None)['question']['question'] for i in range(6)}
    assert served == {'Released practice question?'}
    env.put_record('released_practice', 'c1', {'item_keys': []}, overwrite=True)
    with pytest.raises(ValueError, match='No practice question is available'):
        test_bank.start_item('s9', 'KA03', 'c1', engine=None)

def test_admin_routes_open_and_close_the_post_test(env):
    from fastapi.testclient import TestClient
    from api.main import app
    admin = TestClient(app)
    assert admin.post('/admin/assessments/posttest/open').status_code == 409
    forms = parallel_forms.build_forms(_reviewed(), CONCEPTS, version='v1', approver=APPROVER)
    parallel_forms.activate_single_approver(forms['post'])
    assert admin.get('/admin/assessments/posttest').json()['open'] is False
    assert admin.get('/assessments/posttest/status?student_id=s-learner').json()['available'] is False
    assert admin.post('/admin/assessments/posttest/open').json()['open'] is True
    assert admin.get('/assessments/posttest/status?student_id=s-learner').json()['available'] is True
    assert admin.post('/admin/assessments/posttest/close').json()['open'] is False
    assert admin.post('/admin/assessments/posttest/delete').status_code == 404

def _student_safe(view, kind):
    assert 'responses' not in view and 'items' not in view
    assert set(view) <= set(assessment_forms.STUDENT_RESULT_FIELDS) | ({'course_scores'} if kind == 'entry_pretest' else set())

def test_pretest_shows_students_only_the_score_and_course_scores(env):
    """Researcher decisions, 25 October 2026: no per-question marks, answers, keys or explanations;
    the stored record and the admin view keep them."""
    from fastapi.testclient import TestClient
    from api.main import app
    forms = parallel_forms.build_forms(_reviewed(), CONCEPTS, version='v1', approver=APPROVER)
    parallel_forms.activate_single_approver(forms['pre'])
    started = assessment_forms.start('s-learner', 'entry_pretest')
    assert all(('correct_index' not in i and 'explanation' not in i for i in started['items']))
    answers = [{'item_id': i['item_id'], 'selected_option': '0'} for i in started['items']]
    returned = assessment_forms.submit('s-learner', started['instance_id'], answers)
    _student_safe(returned, 'entry_pretest')
    assert returned['total'] == 2 and sum((c['total'] for c in returned['course_scores'])) == 2
    stored = env.get_record('assessment_completion', 's-learner::entry_pretest')
    assert all(({'correct', 'correct_answer', 'explanation'} <= set(r) for r in stored['responses']))
    again = assessment_forms.submit('s-learner', started['instance_id'], answers)
    for view in (again, assessment_forms.start('s-learner', 'entry_pretest')['result'], assessment_forms.status('s-learner')['result']):
        _student_safe(view, 'entry_pretest')
    client = TestClient(app)
    _student_safe(client.get('/students/s-learner').json()['assessment_completions'][0], 'entry_pretest')
    assert client.get('/admin/students/s-learner').json()['assessment_completions'][0]['responses']

def test_posttest_sends_students_only_the_score(env):
    from fastapi.testclient import TestClient
    from api.main import app
    forms = parallel_forms.build_forms(_reviewed(), CONCEPTS, version='v1', approver=APPROVER)
    parallel_forms.activate_single_approver(forms['post'])
    parallel_forms.set_window(True, admin='admin@test')
    started = assessment_forms.start('s-learner', 'exit_posttest')
    answers = [{'item_id': i['item_id'], 'selected_option': '0'} for i in started['items']]
    returned = assessment_forms.submit('s-learner', started['instance_id'], answers)
    _student_safe(returned, 'exit_posttest')
    assert 'course_scores' not in returned and returned['total'] == 2
    for view in (assessment_forms.start('s-learner', 'exit_posttest')['result'], assessment_forms.status('s-learner', 'exit_posttest')['result']):
        _student_safe(view, 'exit_posttest')
    client = TestClient(app)
    _student_safe(client.get('/assessments/posttest/status?student_id=s-learner').json()['result'], 'exit_posttest')
    _student_safe(client.get('/students/s-learner').json()['assessment_completions'][0], 'exit_posttest')
    assert env.get_record('assessment_completion', 's-learner::exit_posttest')['responses']

def test_quiz_me_serves_stored_items_first_and_generates_only_when_none_is_stored(env, monkeypatch):
    from learner_model import policy
    monkeypatch.setattr(test_bank, 'spec_mode', lambda: 'legacy')
    monkeypatch.setattr(policy, 'get_ka_concept_ids', lambda ka: [{'id': 'c1', 'name': 'Coupling'}, {'id': 'c2', 'name': 'Cohesion'}])
    calls = []

    def fake_generate(name, citations):
        calls.append(name)
        return {'question': f'Generated {name} question {len(calls)}?', 'options': ['A', 'B', 'C', 'D'], 'correct_index': 0, 'explanation': 'e', 'support_quote': 'q'}
    monkeypatch.setattr(test_bank, 'generate_mcq', fake_generate)

    class Engine:

        def citations_for_node(self, cid):
            return [{'node_id': cid, 'page': 1, 'source_text_span': 'q'}]
    for n in (1, 2):
        env.put_record('test_item', f'bank-v1-t07::c1::practice-{n}', {**_item('c1', f'practice-{n}', f'Released {n}?'), 'concept_name': 'Coupling', 'ka_id': 'KA03', 'source': 'bank_release'})
    env.put_record('released_practice', 'c1', {'item_keys': ['bank-v1-t07::c1::practice-1', 'bank-v1-t07::c1::practice-2']})
    served = {test_bank.start_item('s1', 'KA03', 'c1', Engine())['question']['question'] for _ in range(4)}
    assert served == {'Released 1?', 'Released 2?'} and calls == []
    first = test_bank.start_item('s9', 'KA03', 'c2', Engine())['question']['question']
    assert calls == ['Cohesion'] and first == 'Generated Cohesion question 1?'
