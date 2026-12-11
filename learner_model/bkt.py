"""
Bayesian Knowledge Tracing - per-student, per-concept mastery P(known).

pyBKT's public API (Model.fit / Model.predict) is built around fitting a
skill's 4 HMM parameters (P(L0), P(T), P(G), P(S)) from a batch of prior
interaction history via EM, then predicting over a dataframe - it isn't
shaped for "take one new (correct/incorrect) observation and return the
updated P(known) for one student" as a single call. That single-step update
IS exactly one iteration of the same HMM's forward algorithm pyBKT runs
internally, so update() below implements it directly (Corbett & Anderson's
original BKT recurrence: a Bayesian update against the observation, then
the learning-transition step) against literature-default parameters,
since there's no historical corpus yet to fit per-concept parameters from -
this is the very first synthetic student.

pyBKT itself is used in refit_params_from_history() below: once enough
interactions.csv-shaped history exists for a concept (default: at least
MIN_STUDENTS_TO_REFIT distinct students), it refits that concept's own
P(L0)/P(T)/P(G)/P(S) with a real EM fit instead of the defaults. Not called
automatically by the live per-turn path (there isn't enough data yet with
one synthetic student) - it's a documented, working hook for later.

Mastery is persisted via learner_model.db.get_db() (Supabase or the local
SQLite stand-in - see that module).
"""
from __future__ import annotations
import os
from learner_model.db import get_db
DEFAULT_PARAMS = {'p_L0': 0.3, 'p_T': 0.3, 'p_G': 0.2, 'p_S': 0.1}
MIN_STUDENTS_TO_REFIT = 10
RULE_STANDARD = 'standard'
RULE_CORRECT_ONLY = 'correct_only'
RULE_VERSIONS = {RULE_STANDARD: 'bkt-ca1994-std-v1', RULE_CORRECT_ONLY: 'bkt-correct-only-v0'}

def current_rule() -> str:
    """The configured update rule (env BKT_RULE); unknown values fail loudly."""
    rule = os.environ.get('BKT_RULE', '').strip().lower() or RULE_STANDARD
    if rule not in RULE_VERSIONS:
        raise ValueError(f'Unknown BKT_RULE {rule!r}; expected one of {sorted(RULE_VERSIONS)}')
    return rule

def rule_version(rule: str | None=None) -> str:
    """The version string stored with every new mastery row."""
    return RULE_VERSIONS[rule or current_rule()]

def get_mastery(student_id: str, concept_id: str) -> float:
    """Current P(known). Falls back to the prior P(L0) if this student has
    no history on this concept yet."""
    db = get_db()
    p = db.latest_mastery(student_id, concept_id)
    return p if p is not None else DEFAULT_PARAMS['p_L0']

def compute_update(student_id: str, concept_id: str, correct: bool, params: dict | None=None) -> tuple[float, float]:
    """Same math as update() below, WITHOUT persisting - lets a caller (see
    agents/orchestrator.py's node_bkt_update) fold the resulting p_before/
    p_after into one atomic write alongside the graded interaction, instead
    of update()'s own separate log_mastery() commit. update() itself still
    calls this and persists on its own for any other/existing caller.

    UPDATE RULE (see current_rule). Default "standard" (Corbett & Anderson,
    1994): the learning transition applies after every opportunity, so with
    the default parameters an incorrect answer from the prior moves P(L)
    0.300 -> 0.336 (posterior 0.051, then +p_T). That is the standard model's
    behaviour, adopted deliberately (researcher decision, 22 October 2026;
    simulation evidence in eval/bkt_threshold_study/). The earlier Phase 5b
    rule - transition only after a correct answer, so an incorrect answer
    never raises mastery - is kept behind BKT_RULE=correct_only.

    A blank/empty answer is graded "incorrect" by
    agents.assessment_agent.grade_answer() (a deterministic short-circuit,
    no LLM call, no ambiguity) - NOT excluded from the update - so it goes
    through this exact same never-goes-up path, never a separate one.

    NOTE on concurrency: this reads p_before with NO lock. Two genuinely
    concurrent calls for the SAME (student_id, concept_id) can both read
    the same stale p_before and each compute a p_after from it - neither
    write is lost (both rows persist), but the second submission's
    evidence isn't compounded on top of the first's, which is a real
    correctness gap for that narrow case. agents/orchestrator.py's
    node_bkt_update does NOT call this for that exact reason - it calls
    StudentDB.atomic_grade_and_update_mastery(), which reads p_before
    under a per-(student,concept) lock held across the read AND the write
    (a Postgres advisory transaction lock, or the whole-connection lock on
    SQLite). This function stays lock-free because it's also called from
    contexts with no transaction to lock within (e.g. update() below, and
    any test/script that just wants a number) - see _bkt_step for the
    pure math both paths share, so neither can drift from the other."""
    p_before = get_mastery(student_id, concept_id)
    p_after = _bkt_step(p_before, correct, params)
    return (p_before, p_after)

def _bkt_step(p_before: float, correct: bool, params: dict | None=None, rule: str | None=None) -> float:
    """The pure HMM step: posterior update against the observation, then the
    learning transition - after every opportunity under the standard rule,
    after correct answers only under BKT_RULE=correct_only (see
    compute_update). No I/O - shared by compute_update() and
    StudentDB.atomic_grade_and_update_mastery() so the math can never
    drift between the unlocked and locked call paths."""
    p = params or DEFAULT_PARAMS
    rule = rule or current_rule()
    if correct:
        p_obs_given_known = 1 - p['p_S']
        p_obs_given_unknown = p['p_G']
    else:
        p_obs_given_known = p['p_S']
        p_obs_given_unknown = 1 - p['p_G']
    numerator = p_before * p_obs_given_known
    denominator = numerator + (1 - p_before) * p_obs_given_unknown
    p_posterior = numerator / denominator if denominator > 0 else p_before
    if rule == RULE_STANDARD or correct:
        p_after = p_posterior + (1 - p_posterior) * p['p_T']
    else:
        p_after = min(p_posterior, p_before)
    return min(max(p_after, 0.0), 1.0)

def update(student_id: str, concept_id: str, correct: bool, params: dict | None=None) -> tuple[float, float]:
    """compute_update() plus its own persist - unchanged external behavior
    for any caller that isn't folding the write into a larger atomic
    transaction (see compute_update's docstring for why node_bkt_update
    calls compute_update directly instead of this)."""
    p_before, p_after = compute_update(student_id, concept_id, correct, params)
    get_db().log_mastery(student_id=student_id, concept_id=concept_id, p_before=p_before, p_after=p_after, rule_version=rule_version())
    return (p_before, p_after)

def refit_params_from_history(concept_id: str, min_students: int=MIN_STUDENTS_TO_REFIT) -> dict | None:
    """Real pyBKT EM fit of this concept's own P(L0)/P(T)/P(G)/P(S) from
    logged interactions, once enough distinct students have attempted it.
    Returns None (keep using DEFAULT_PARAMS) if there isn't enough data yet.
    Not wired into the live per-turn update() path - a periodic/offline
    recalibration job would call this and persist the result per concept."""
    db = get_db()
    if not hasattr(db, 'conn'):
        raise NotImplementedError('refit_params_from_history currently reads the SQLite backend directly; wire a Supabase-side query here once real student data exists.')
    rows = db.conn.execute('SELECT student_id, correct, ts FROM interactions WHERE concept_id=? ORDER BY student_id, ts', (concept_id,)).fetchall()
    n_students = len({r['student_id'] for r in rows})
    if n_students < min_students:
        return None
    import pandas as pd
    from pyBKT.models import Model
    df = pd.DataFrame([{'user_id': r['student_id'], 'skill_name': concept_id, 'correct': r['correct'], 'order_id': i} for i, r in enumerate(rows)])
    model = Model(seed=42)
    model.fit(data=df)
    fitted = model.params().to_dict()
    return {'p_L0': fitted.get(('prior', 'default', concept_id), DEFAULT_PARAMS['p_L0']), 'p_T': fitted.get(('learns', 'default', concept_id), DEFAULT_PARAMS['p_T']), 'p_G': fitted.get(('guesses', 'default', concept_id), DEFAULT_PARAMS['p_G']), 'p_S': fitted.get(('slips', 'default', concept_id), DEFAULT_PARAMS['p_S'])}
