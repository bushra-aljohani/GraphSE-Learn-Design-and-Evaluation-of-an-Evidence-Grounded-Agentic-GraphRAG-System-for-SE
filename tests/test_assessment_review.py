from learner_model.db import SQLiteDB
from learner_model import assessment_review

def test_two_reviewer_slots_and_agreement(tmp_path, monkeypatch):
    db = SQLiteDB(tmp_path / 'review.db')
    monkeypatch.setattr(assessment_review, 'get_db', lambda: db)
    db.put_record('test_item', 'item-1', {'ka_id': 'KA03', 'concept_name': 'Coupling', 'question': 'Q?', 'options': ['A', 'B', 'C'], 'correct_index': 0, 'explanation': 'E', 'support_quote': 'S'})
    scores = {c: 4 for c in assessment_review.CRITERIA}
    assessment_review.submit('reviewer_1', 'item-1', 'accept', scores)
    assessment_review.submit('reviewer_2', 'item-1', 'accept', scores)
    result = assessment_review.dashboard()
    assert result['summary']['raw_agreement'] == 1
    assert result['summary']['eligible'] == 1
