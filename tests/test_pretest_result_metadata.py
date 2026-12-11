from learner_model import assessment_forms
from learner_model.db import SQLiteDB

def test_pretest_result_preserves_course_and_unit_metadata(tmp_path, monkeypatch):
    db = SQLiteDB(tmp_path / 'placement.db')
    monkeypatch.setattr(assessment_forms, 'get_db', lambda: db)
    assessment_forms.activate_development_mock([{'item_id': 'mcq-v1::KA03::CONCEPT::Concept::0040', 'ka_id': 'KA03', 'unit_id': 'KA03::1', 'concept_id': 'CONCEPT::Concept::0040', 'concept_name': 'Design Thinking', 'question': 'Example?', 'options': ['Yes', 'No', 'Maybe'], 'correct_index': 0, 'explanation': 'Because.'}])
    opened = assessment_forms.start('placement-student')
    result = assessment_forms.submit('placement-student', opened['instance_id'], [{'item_id': opened['items'][0]['item_id'], 'selected_option': '0'}])
    assert [(c['ka_id'], c['total']) for c in result['course_scores']] == [('KA03', 1)] and 'responses' not in result
    response = db.get_record('assessment_completion', 'placement-student::entry_pretest')['responses'][0]
    assert response['ka_id'] == 'KA03'
    assert response['unit_id'] == 'KA03::1'

def test_pretest_result_recovers_course_from_legacy_item_id(tmp_path, monkeypatch):
    db = SQLiteDB(tmp_path / 'legacy-placement.db')
    monkeypatch.setattr(assessment_forms, 'get_db', lambda: db)
    assessment_forms.activate_development_mock([{'item_id': 'mcq-v1::KA05::CONCEPT::Concept::0386', 'concept_id': 'CONCEPT::Concept::0386', 'concept_name': 'Mutation Testing', 'question': 'Example?', 'options': ['Yes', 'No', 'Maybe'], 'correct_index': 0, 'explanation': 'Because.'}])
    opened = assessment_forms.start('legacy-placement-student')
    result = assessment_forms.submit('legacy-placement-student', opened['instance_id'], [])
    assert result['course_scores'] == [{'ka_id': 'KA05', 'correct': 0, 'total': 1}]
    assert db.get_record('assessment_completion', 'legacy-placement-student::entry_pretest')['responses'][0]['ka_id'] == 'KA05'
