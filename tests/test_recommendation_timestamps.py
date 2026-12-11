from datetime import datetime, timezone
from learner_model import v6_learning

class PostgresTimestampStore:

    def dump_rows(self, student_id):
        return {'interactions': [{'student_id': student_id, 'concept_id': 'concept-1', 'concept_name': 'Concept One', 'grading_label': 'incorrect', 'ts': datetime.now(timezone.utc)}]}

    def all_mastery(self, student_id):
        return {'concept-1': 0.3}

    def list_records(self, namespace):
        return []

def test_recommendations_accept_postgres_datetime_timestamps(monkeypatch):
    monkeypatch.setattr(v6_learning, 'get_db', lambda: PostgresTimestampStore())
    monkeypatch.setattr(v6_learning, '_recommendation_graph_cache', {'names': {'concept-1': 'Concept One'}, 'kas': {'concept-1': 'KA03'}, 'predecessors': {}})
    result = v6_learning.recommendations('student-1')
    assert result['items'][0]['concept_id'] == 'concept-1'
    assert result['items'][0]['recommendation_type'] == 'weakness'
