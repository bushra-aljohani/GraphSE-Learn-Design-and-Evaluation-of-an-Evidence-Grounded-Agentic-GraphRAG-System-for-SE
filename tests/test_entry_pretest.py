from learner_model.db import SQLiteDB
from learner_model import assessment_forms

def form():
    items = []
    for n in range(2):
        items.append({'item_id': f'i{n}', 'concept_id': f'c{n}', 'concept_name': f'Concept {n}', 'question': f'Question {n}?', 'options': ['right', 'wrong', 'other'], 'correct_index': 0, 'explanation': 'Because.', 'human_reviews': [{'reviewer_id': 'r1', 'decision': 'accept'}, {'reviewer_id': 'r2', 'decision': 'accept'}], 'review_summary': {'independent_human_reviewers': 2, 'decision': 'accept', 'adjudicated': True}})
    return {'form_id': 'pre-v1', 'version': '1.0', 'kind': 'entry_pretest', 'status': 'locked', 'human_reviewed': True, 'items': items}

def test_locked_pretest_hides_keys_and_saves_idempotent_baseline(tmp_path, monkeypatch):
    db = SQLiteDB(tmp_path / 'pretest.db')
    monkeypatch.setattr(assessment_forms, 'get_db', lambda: db)
    assessment_forms.activate_form(form())
    assert assessment_forms.status('s1')['required']
    opened = assessment_forms.start('s1')
    assert all(('correct_index' not in item for item in opened['items']))
    answers = [{'item_id': item['item_id'], 'selected_option': '0'} for item in opened['items']]
    first = assessment_forms.submit('s1', opened['instance_id'], answers)
    second = assessment_forms.submit('s1', opened['instance_id'], answers)
    assert first == second and first['total'] == 2
    assert assessment_forms.status('s1')['completed']

def test_pretest_activation_requires_two_human_acceptances(tmp_path, monkeypatch):
    db = SQLiteDB(tmp_path / 'pretest.db')
    monkeypatch.setattr(assessment_forms, 'get_db', lambda: db)
    candidate = form()
    candidate['items'][0]['human_reviews'] = candidate['items'][0]['human_reviews'][:1]
    try:
        assessment_forms.activate_form(candidate)
    except ValueError as exc:
        assert 'two-reviewer' in str(exc)
    else:
        raise AssertionError('unsafe form activated')

def test_development_mock_is_visible_and_permanently_labelled(tmp_path, monkeypatch):
    db = SQLiteDB(tmp_path / 'mock-pretest.db')
    monkeypatch.setattr(assessment_forms, 'get_db', lambda: db)
    items = []
    for item in form()['items']:
        mock_item = {key: value for key, value in item.items() if key not in ('human_reviews', 'review_summary')}
        items.append(mock_item)
    activated = assessment_forms.activate_development_mock(items)
    assert activated['development_mock'] is True
    assert assessment_forms.status('mock-student')['development_mock'] is True
    opened = assessment_forms.start('mock-student')
    assert opened['development_mock'] is True
    result = assessment_forms.submit('mock-student', opened['instance_id'], [])
    assert result['development_mock'] is True
