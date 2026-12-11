"""
PHASE 5e - sessions are the research data model, so the boundary rules
(when does a NEW session_id start vs. reuse the current one) need their own
coverage, independent of the tutor loop. No real DB - a minimal in-memory
FakeDB stands in for learner_model.db.get_db().
"""
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
import pytest
from learner_model import sessions as session_policy

def _iso(epoch: float) -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(epoch))

class FakeDB:

    def __init__(self):
        self.rows: dict[str, dict] = {}

    def get_open_session(self, student_id):
        candidates = [s for s in self.rows.values() if s['student_id'] == student_id and s['ended_at'] is None]
        return max(candidates, key=lambda s: s['started_at']) if candidates else None

    def create_session(self, *, session_id, student_id, mastery_at_start):
        now = _iso(time.time())
        self.rows[session_id] = {'session_id': session_id, 'student_id': student_id, 'started_at': now, 'ended_at': None, 'last_active_at': now, 'concepts_covered': [], 'followups_count': 0, 'mastery_at_start': dict(mastery_at_start), 'mastery_at_end': dict(mastery_at_start)}

    def close_session(self, session_id, *, mastery_at_end):
        self.rows[session_id]['ended_at'] = _iso(time.time())
        self.rows[session_id]['mastery_at_end'] = dict(mastery_at_end)

    def touch_session(self, session_id, *, concept_id=None, followup=False, mastery_snapshot=None):
        s = self.rows[session_id]
        if concept_id is not None and concept_id not in s['concepts_covered']:
            s['concepts_covered'].append(concept_id)
        if followup:
            s['followups_count'] += 1
        if mastery_snapshot is not None:
            s['mastery_at_end'] = dict(mastery_snapshot)

@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(session_policy, 'get_db', lambda: fake)
    return fake

def test_first_call_creates_a_session(db):
    session_id = session_policy.get_or_create_session('s1', {'c1': 0.3})
    assert session_id in db.rows
    assert db.rows[session_id]['mastery_at_start'] == {'c1': 0.3}

def test_second_call_shortly_after_reuses_the_same_session(db):
    first = session_policy.get_or_create_session('s1', {'c1': 0.3})
    second = session_policy.get_or_create_session('s1', {'c1': 0.35})
    assert first == second
    assert len(db.rows) == 1

def test_idle_timeout_rolls_over_to_a_new_session(db):
    first = session_policy.get_or_create_session('s1', {'c1': 0.3})
    stale_ts = _iso(time.time() - (session_policy.IDLE_TIMEOUT_MINUTES + 5) * 60)
    db.rows[first]['last_active_at'] = stale_ts
    second = session_policy.get_or_create_session('s1', {'c1': 0.5})
    assert second != first
    assert db.rows[first]['ended_at'] is not None
    assert db.rows[second]['ended_at'] is None
    assert db.rows[second]['mastery_at_start'] == {'c1': 0.5}

def test_not_yet_idle_does_not_roll_over(db):
    first = session_policy.get_or_create_session('s1', {'c1': 0.3})
    recent_ts = _iso(time.time() - 5 * 60)
    db.rows[first]['last_active_at'] = recent_ts
    second = session_policy.get_or_create_session('s1', {'c1': 0.5})
    assert second == first
    assert db.rows[first]['ended_at'] is None

def test_postgres_datetime_does_not_roll_over_recent_session(db):
    first = session_policy.get_or_create_session('s1', {'c1': 0.3})
    db.rows[first]['last_active_at'] = datetime.now(timezone.utc)
    second = session_policy.get_or_create_session('s1', {'c1': 0.5})
    assert second == first
    assert db.rows[first]['ended_at'] is None

def test_start_new_session_always_closes_the_open_one_even_if_not_idle(db):
    """Login always starts a fresh session - unlike get_or_create_session,
    start_new_session doesn't check idle time at all."""
    first = session_policy.get_or_create_session('s1', {'c1': 0.3})
    second = session_policy.start_new_session('s1', {'c1': 0.3})
    assert second != first
    assert db.rows[first]['ended_at'] is not None
    assert db.rows[second]['ended_at'] is None

def test_touch_session_dedupes_concepts_and_counts_followups(db):
    session_id = session_policy.get_or_create_session('s1', {})
    session_policy.touch_session(session_id, concept_id='c1')
    session_policy.touch_session(session_id, concept_id='c1')
    session_policy.touch_session(session_id, concept_id='c2')
    session_policy.touch_session(session_id, followup=True)
    session_policy.touch_session(session_id, followup=True)
    row = db.rows[session_id]
    assert row['concepts_covered'] == ['c1', 'c2']
    assert row['followups_count'] == 2

def test_touch_session_updates_mastery_at_end(db):
    session_id = session_policy.get_or_create_session('s1', {'c1': 0.3})
    session_policy.touch_session(session_id, mastery_snapshot={'c1': 0.5})
    assert db.rows[session_id]['mastery_at_end'] == {'c1': 0.5}
