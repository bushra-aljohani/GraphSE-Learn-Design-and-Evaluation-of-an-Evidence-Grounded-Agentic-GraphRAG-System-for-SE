"""
PHASE 5c - "I'm not sure" is explicit absence of evidence, not a wrong
answer: mastery must be left completely unchanged (no BKT update at all),
distinct from an actual incorrect/blank answer (learner_model/bkt.py,
tests/test_bkt.py), which still moves mastery down or flat via the
posterior update.

No real Neo4j/DB access - learner_model.db.get_db() (used by bkt.py) and
agents.orchestrator.get_db()/get_ka_concept_ids()/pick_next_concept() are
all monkeypatched.
"""
import sys
from pathlib import Path
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
import pytest
from agents import orchestrator
from learner_model import bkt
from learner_model import sessions as session_policy

class FakeDB:

    def __init__(self, mastery=0.3):
        self._mastery = mastery
        self.mastery_log_calls = []
        self.interaction_calls = []
        self._sessions = {}

    def latest_mastery(self, student_id, concept_id):
        return self._mastery

    def all_mastery(self, student_id):
        return {'c1': self._mastery}

    def log_mastery(self, **kwargs):
        self.mastery_log_calls.append(kwargs)

    def log_interaction(self, **kwargs):
        self.interaction_calls.append(kwargs)

    def get_open_session(self, student_id):
        for s in self._sessions.values():
            if s['student_id'] == student_id and s['ended_at'] is None:
                return s
        return None

    def create_session(self, *, session_id, student_id, mastery_at_start):
        self._sessions[session_id] = {'session_id': session_id, 'student_id': student_id, 'ended_at': None, 'last_active_at': '2026-01-01T00:00:00Z', 'concepts_covered': [], 'followups_count': 0, 'mastery_at_start': mastery_at_start, 'mastery_at_end': mastery_at_start}

    def close_session(self, session_id, *, mastery_at_end):
        self._sessions[session_id]['ended_at'] = '2026-01-01T00:00:00Z'
        self._sessions[session_id]['mastery_at_end'] = mastery_at_end

    def touch_session(self, session_id, *, concept_id=None, followup=False, mastery_snapshot=None):
        s = self._sessions[session_id]
        if concept_id is not None and concept_id not in s['concepts_covered']:
            s['concepts_covered'].append(concept_id)
        if followup:
            s['followups_count'] += 1
        if mastery_snapshot is not None:
            s['mastery_at_end'] = mastery_snapshot

@pytest.fixture
def fake_env(monkeypatch):
    db = FakeDB(mastery=0.3)
    monkeypatch.setattr(bkt, 'get_db', lambda: db)
    monkeypatch.setattr(orchestrator, 'get_db', lambda: db)
    monkeypatch.setattr(session_policy, 'get_db', lambda: db)
    monkeypatch.setattr(orchestrator, 'get_ka_concept_ids', lambda ka_id: [{'id': 'c1', 'name': 'Some Concept'}])
    monkeypatch.setattr(orchestrator, 'pick_next_concept', lambda student_id, candidates, just_answered_concept_id=None, just_answered_correct=None: {'concept_id': 'c2', 'name': 'Next Concept', 'reason': 'test'})
    return db

def test_unsure_never_writes_a_mastery_log_row(fake_env):
    result = orchestrator.submit_unsure('s1', 'KA05', 'c1', 'Some Concept', lesson={'explanation': '...'}, question={'question': '?'})
    assert result['p_before'] == 0.3
    assert result['p_after'] == 0.3
    assert result['grading']['label'] == 'unsure'
    assert result['grading']['correct'] is None
    assert fake_env.mastery_log_calls == []

def test_unsure_still_logs_an_interaction_for_attempted_count(fake_env):
    orchestrator.submit_unsure('s1', 'KA05', 'c1', 'Some Concept', lesson={'explanation': 'x'}, question={'question': '?'})
    assert len(fake_env.interaction_calls) == 1
    assert fake_env.interaction_calls[0]['answer'] == "(I'm not sure)"

def test_unsure_does_not_trigger_misconception_routing(monkeypatch, fake_env):
    """just_answered_correct must be None (not False) when picking the next
    concept, or an abstention would wrongly trigger the same
    misconception-routing override a genuine wrong answer does."""
    captured = {}

    def spy_pick(student_id, candidates, just_answered_concept_id=None, just_answered_correct=None):
        captured['just_answered_correct'] = just_answered_correct
        captured['just_answered_concept_id'] = just_answered_concept_id
        return {'concept_id': 'c2', 'name': 'Next Concept', 'reason': 'test'}
    monkeypatch.setattr(orchestrator, 'pick_next_concept', spy_pick)
    orchestrator.submit_unsure('s1', 'KA05', 'c1', 'Some Concept', lesson={'explanation': 'x'}, question={'question': '?'})
    assert captured['just_answered_correct'] is None
