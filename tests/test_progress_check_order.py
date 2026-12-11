"""Progress check concept order (24 October 2026): studied concepts first, then the rest of the
course or unit fills the check only when fewer than 10 studied concepts are available.
Temporary SQLite; no network, no model call."""
import random
import pytest
from learner_model import test_runs
from learner_model import db as db_module
from learner_model.db import SQLiteDB
POOL = [{'id': f'c{i}', 'name': f'Concept {i}'} for i in range(30)]

@pytest.fixture
def db(tmp_path, monkeypatch):
    db = SQLiteDB(tmp_path / 'students.db')
    monkeypatch.setattr(db_module, '_db_singleton', db)
    monkeypatch.setattr(test_runs, 'get_db', lambda: db)
    db.upsert_student('s1', 'test')
    db.upsert_student('s2', 'test')
    yield db
    db.conn.close()

def _study(db, student, concept, mode, n=[0]):
    n[0] += 1
    db.log_study_event(event_id=f'e{n[0]}', student_id=student, session_id=None, mode=mode, event_type='answer_submitted', concept_id=concept)

def test_studied_concepts_come_first_and_others_only_fill(db):
    for cid, mode in (('c3', 'learn'), ('c7', 'flashcards'), ('c12', 'qa'), ('c20', 'learn'), ('c3', 'learn')):
        _study(db, 's1', cid, mode)
    _study(db, 's1', 'c25', 'test')
    _study(db, 's2', 'c1', 'learn')
    order = test_runs.progress_check_order('s1', POOL, rng=random.Random(1))
    first10 = [c['id'] for c in order[:test_runs.PROGRESS_CHECK_ITEMS]]
    assert set(first10[:4]) == {'c3', 'c7', 'c12', 'c20'}
    assert len(order) == 30 and {c['id'] for c in order} == {c['id'] for c in POOL}
    assert 'c25' not in first10[:4] and 'c1' not in first10[:4]

def test_ten_or_more_studied_concepts_fill_the_whole_check(db):
    studied = {f'c{i}' for i in range(5, 17)}
    for cid in sorted(studied):
        _study(db, 's1', cid, 'learn')
    for seed in range(5):
        first10 = {c['id'] for c in test_runs.progress_check_order('s1', POOL, rng=random.Random(seed))[:10]}
        assert first10 <= studied

def test_unit_pool_is_respected_and_no_study_gives_a_random_order(db):
    _study(db, 's1', 'c29', 'learn')
    unit = POOL[:6]
    order = test_runs.progress_check_order('s1', unit, rng=random.Random(3))
    assert sorted((c['id'] for c in order)) == sorted((c['id'] for c in unit))
    orders = {tuple((c['id'] for c in test_runs.progress_check_order('s2', unit, rng=random.Random(seed)))) for seed in range(10)}
    assert len(orders) > 1

def test_concept_order_route(db):
    from fastapi.testclient import TestClient
    from api.main import app
    _study(db, 's1', 'c9', 'learn')
    client = TestClient(app)
    body = client.post('/test/concept-order', json={'student_id': 's1', 'concepts': POOL[:12]}).json()
    assert body['concepts'][0]['id'] == 'c9' and len(body['concepts']) == 12
    assert client.post('/test/concept-order', json={'student_id': 's1', 'concepts': [{'name': 'x'}]}).status_code == 422
