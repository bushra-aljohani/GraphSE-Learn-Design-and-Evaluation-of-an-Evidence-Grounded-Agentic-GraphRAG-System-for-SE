from pathlib import Path
import learner_model.v6_learning as v6
from learner_model.db import SQLiteDB
from learner_model.history import session_transcript, visible_sessions

def _database(tmp_path: Path, monkeypatch):
    db = SQLiteDB(tmp_path / 'phase0.db')
    monkeypatch.setattr(v6, 'get_db', lambda: db)
    db.upsert_student('s1', 'pilot')
    return db

def test_v6_turn_marks_shared_history_session_and_transcript(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    db.create_session(session_id='session-1', student_id='s1', mastery_at_start={})
    v6.start_learning_session('s1', 'session-1')
    v6.record_turn('s1', 'session-1', 'c1', 'Coupling', 'initial_explanation', 'Introduce', 'Explanation', ka_id='KA03')
    assert db.list_sessions('s1')[0]['concepts_covered'] == ['c1']
    transcript = session_transcript(db, 's1', 'session-1')
    assert transcript['events'][0]['question'] == 'Introduce'
    assert transcript['events'][0]['answer'] == 'Explanation'

def test_student_history_hides_login_only_sessions(tmp_path, monkeypatch):
    db = _database(tmp_path, monkeypatch)
    db.create_session(session_id='empty-login', student_id='s1', mastery_at_start={})
    db.create_session(session_id='studied', student_id='s1', mastery_at_start={})
    v6.start_learning_session('s1', 'studied')
    v6.record_turn('s1', 'studied', 'c1', 'Coupling', 'initial_explanation', 'Introduce', 'Explanation', ka_id='KA03')
    rows = visible_sessions(db, 's1')
    assert [row['session_id'] for row in rows] == ['studied']
