from datetime import datetime, timezone
from learner_model.test_runs import list_runs

class MixedTimestampStore:

    def list_records(self, namespace):
        assert namespace == 'test_run'
        return [{'payload': {'run_id': 'persisted-run', 'student_id': 'student-1', 'started_at': '2026-09-26T10:00:00Z'}}]

    def dump_rows(self, student_id):
        assert student_id == 'student-1'
        return {'interactions': [{'id': 1, 'student_id': student_id, 'session_id': 'legacy-session', 'mode': 'test', 'ts': datetime(2026, 9, 25, 9, 0, 1, tzinfo=timezone.utc), 'correct': True}, {'id': 2, 'student_id': student_id, 'session_id': 'legacy-session', 'mode': 'test', 'ts': datetime(2026, 9, 25, 9, 0, 20, tzinfo=timezone.utc), 'correct': False}, {'id': 3, 'student_id': student_id, 'session_id': 'new-session', 'mode': 'test', 'ts': datetime(2026, 9, 26, 10, 1, tzinfo=timezone.utc), 'correct': True}]}

def test_list_runs_handles_postgres_datetimes_with_iso_run_timestamps():
    runs = list_runs('student-1', MixedTimestampStore())
    assert [run['run_id'] for run in runs] == ['persisted-run', 'legacy::legacy-session::1']
    assert runs[1]['correct'] == 1
    assert runs[1]['total'] == 2
