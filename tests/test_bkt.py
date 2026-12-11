"""
BKT update rule tests.

Default rule (ECD deployment step 1, researcher decision of 22 October 2026):
standard Corbett & Anderson (1994) - the learning transition applies after
every opportunity, so an incorrect answer from the 0.30 prior moves P(L) to
0.336 (posterior 0.051, then +p_T). The values match the simulation study's
trajectories (eval/bkt_threshold_study/tables/trajectories.csv).

The earlier PHASE 5b rule - transition credit only on a correct answer, so a
wrong or blank answer never raises mastery - is kept behind
BKT_RULE=correct_only and still tested here under that flag.

No real Neo4j/OpenAI/DB access needed - learner_model.db.get_db() is
monkeypatched with an in-memory fake, and the blank-answer test asserts
OpenAI is never even called.
"""
import sys
from pathlib import Path
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
import pytest
from learner_model import bkt

class FakeDB:

    def __init__(self, mastery=None):
        self._mastery = mastery
        self.logged = []

    def latest_mastery(self, student_id, concept_id):
        return self._mastery

    def log_mastery(self, *, student_id, concept_id, p_before, p_after, source_book='SWEBOK v4', rule_version=None):
        self.logged.append((p_before, p_after, rule_version))
        self._mastery = p_after

@pytest.fixture
def fresh_student_db(monkeypatch):
    """No prior mastery - get_mastery() falls back to DEFAULT_PARAMS['p_L0'] (0.30)."""
    monkeypatch.delenv('BKT_RULE', raising=False)
    db = FakeDB(mastery=None)
    monkeypatch.setattr(bkt, 'get_db', lambda: db)
    return db

@pytest.fixture
def correct_only(monkeypatch):
    monkeypatch.setenv('BKT_RULE', 'correct_only')

def test_default_rule_is_standard_and_versioned(monkeypatch):
    monkeypatch.delenv('BKT_RULE', raising=False)
    assert bkt.current_rule() == 'standard' and bkt.rule_version() == 'bkt-ca1994-std-v1'
    monkeypatch.setenv('BKT_RULE', 'correct_only')
    assert bkt.rule_version() == 'bkt-correct-only-v0'
    monkeypatch.setenv('BKT_RULE', 'textbook')
    with pytest.raises(ValueError, match='Unknown BKT_RULE'):
        bkt.current_rule()

def test_correct_answer_increases_mastery(fresh_student_db):
    p_before, p_after = bkt.update('s1', 'c1', correct=True)
    assert p_before == bkt.DEFAULT_PARAMS['p_L0'] == 0.3
    assert p_after == pytest.approx(0.761, abs=0.0005)

def test_standard_rule_applies_transition_after_an_incorrect_answer(fresh_student_db):
    """Corbett & Anderson: posterior 0.051, then +p_T -> 0.336 (it rises from the prior)."""
    p_before, p_after = bkt.update('s1', 'c1', correct=False)
    assert p_before == 0.3
    assert p_after == pytest.approx(0.336, abs=0.0005)

@pytest.mark.parametrize('sequence, expected', [('WWW', [0.336, 0.342, 0.343]), ('WCC', [0.336, 0.786, 0.96]), ('CWC', [0.761, 0.499, 0.872])])
def test_standard_trajectories_match_the_simulation_study(fresh_student_db, sequence, expected):
    path = [bkt.update('s1', 'c1', correct=c == 'C')[1] for c in sequence]
    assert path == pytest.approx(expected, abs=0.0005)

def test_two_correct_answers_from_the_prior_reach_the_095_threshold(fresh_student_db):
    from learner_model.policy import MASTERY_THRESHOLD
    assert MASTERY_THRESHOLD == 0.95
    first = bkt.update('s1', 'c1', correct=True)[1]
    second = bkt.update('s1', 'c1', correct=True)[1]
    assert first < MASTERY_THRESHOLD <= second

def test_every_response_updates_and_stores_the_rule_version(fresh_student_db):
    """Repeats are not filtered here: every scored response is an update (decision 22 October)."""
    for correct in (True, True, False):
        bkt.update('s1', 'c1', correct=correct)
    assert len(fresh_student_db.logged) == 3
    assert {v for _, _, v in fresh_student_db.logged} == {'bkt-ca1994-std-v1'}

def test_step_rule_argument_overrides_the_environment(monkeypatch):
    monkeypatch.setenv('BKT_RULE', 'correct_only')
    assert bkt._bkt_step(0.3, False, rule='standard') == pytest.approx(0.336, abs=0.0005)
    monkeypatch.delenv('BKT_RULE', raising=False)
    assert bkt._bkt_step(0.3, False, rule='correct_only') == pytest.approx(0.0508, abs=0.0005)

def test_flag_incorrect_answer_never_increases_mastery(fresh_student_db, correct_only):
    """BKT_RULE=correct_only: the Phase 5b behaviour - fresh student, wrong answer lands near the
    posterior-only value (~0.051), never above the prior."""
    p_before, p_after = bkt.update('s1', 'c1', correct=False)
    assert p_before == 0.3
    assert p_after <= p_before
    assert p_after == pytest.approx(0.0508, abs=0.01)
    assert fresh_student_db.logged[-1][2] == 'bkt-correct-only-v0'

@pytest.mark.parametrize('p_before', [0.0, 0.05, 0.3, 0.5, 0.75, 0.95, 1.0])
def test_flag_incorrect_answer_never_increases_mastery_across_priors(monkeypatch, correct_only, p_before):
    db = FakeDB(mastery=p_before)
    monkeypatch.setattr(bkt, 'get_db', lambda: db)
    before, after = bkt.update('s1', 'c1', correct=False)
    assert before == p_before
    assert after <= before + 1e-09

def test_blank_answer_is_graded_incorrect_with_no_llm_call(monkeypatch):
    from agents import assessment_agent
    monkeypatch.setattr(assessment_agent, 'log_run', lambda **kwargs: None)
    import openai

    def _must_not_be_called(*args, **kwargs):
        raise AssertionError('grade_answer() must not call OpenAI for a blank answer')
    monkeypatch.setattr(openai, 'OpenAI', _must_not_be_called)
    for blank in ('', '   ', '\n\t'):
        result = assessment_agent.grade_answer('s1', 'c1', {'question': 'What is X?'}, blank, citations=[])
        assert result['label'] == 'incorrect'
        assert result['correct'] is False

def test_blank_answer_end_to_end(monkeypatch, fresh_student_db):
    """Blank answer -> grade_answer() -> incorrect -> bkt.update(). Under the standard rule it is an
    incorrect response like any other (0.300 -> 0.336); under the flag it never raises mastery."""
    from agents import assessment_agent
    monkeypatch.setattr(assessment_agent, 'log_run', lambda **kwargs: None)
    grading = assessment_agent.grade_answer('s1', 'c1', {'question': 'What is X?'}, '', citations=[])
    assert bkt.update('s1', 'c1', correct=grading['correct'])[1] == pytest.approx(0.336, abs=0.0005)
    monkeypatch.setenv('BKT_RULE', 'correct_only')
    fresh_student_db._mastery = None
    p_before, p_after = bkt.update('s1', 'c1', correct=grading['correct'])
    assert p_after <= p_before
