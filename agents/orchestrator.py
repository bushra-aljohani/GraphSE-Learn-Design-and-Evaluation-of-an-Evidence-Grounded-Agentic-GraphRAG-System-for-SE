"""
PHASE 4 - deterministic policy orchestrator (NOT an LLM). Runs ONE turn of
the adaptive loop as a LangGraph StateGraph over the single shared
LearnerState (agents/state.py): pick concept -> retrieve -> Tutor ->
Assess -> BKT update -> pick next. Each node writes only its own keys.

"pick concept" happens OUTSIDE the graph (run_turn below calls
learner_model.policy.pick_next_concept before invoking it) so a caller can
inspect/override the pick before spending any tokens - the graph itself
teaches whatever concept_id it's given.

Reuses retrieval.engine.RetrievalEngine exactly as Phase 3a shipped it -
this module never modifies retrieval, the gate, or the graph.
"""
from __future__ import annotations
from langgraph.graph import END, StateGraph
from agents.assessment_agent import generate_question, grade_answer
from agents.state import LearnerState
from agents.tutor_agent import generate_lesson
from learner_model import bkt
from learner_model import sessions as session_policy
from learner_model.db import get_db
from learner_model.policy import get_ka_concept_ids, pick_next_concept

def node_retrieve(state: LearnerState) -> dict:
    engine = state['engine']
    trace = engine.retrieve(state['concept_name'], top_k=1, min_score=0.3)
    own_citations = [c for c in trace['citations'] if c['node_id'] == state['concept_id']]
    mastery = bkt.get_mastery(state['student_id'], state['concept_id'])
    return {'citations': own_citations, 'subgraph': trace['subgraph'], 'mastery_before_turn': mastery}

def node_tutor(state: LearnerState) -> dict:
    lesson = generate_lesson(state['student_id'], state['concept_id'], state['concept_name'], state['citations'], state['mastery_before_turn'])
    return {'lesson': lesson}

def node_assess(state: LearnerState) -> dict:
    question = generate_question(state['student_id'], state['concept_id'], state['concept_name'], state['citations'])
    name_by_id = {c['id']: c['name'] for c in state['candidates']}
    answer_text = state['answer_provider'](state['concept_id'], state['concept_name'], state['citations'], name_by_id)
    grading = grade_answer(state['student_id'], state['concept_id'], question, answer_text, state['citations'])
    return {'question': question, 'answer_text': answer_text, 'grading': grading}

def node_generate_question(state: LearnerState) -> dict:
    question = generate_question(state['student_id'], state['concept_id'], state['concept_name'], state['citations'])
    return {'question': question}

def node_grade(state: LearnerState) -> dict:
    grading = grade_answer(state['student_id'], state['concept_id'], state['question'], state['answer_text'], state['citations'])
    return {'grading': grading}

def node_bkt_update(state: LearnerState) -> dict:
    pre_mastery_snapshot = get_db().all_mastery(state['student_id'])
    session_id = session_policy.get_or_create_session(state['student_id'], pre_mastery_snapshot)
    idempotency_key = state.get('idempotency_key')
    p_before, p_after = get_db().atomic_grade_and_update_mastery(interaction={'student_id': state['student_id'], 'shown': state['lesson'].get('explanation', ''), 'question': state['question']['question'], 'answer': state['answer_text'], 'session_id': session_id, 'mode': state.get('mode', 'qa'), 'concept_name': state['concept_name'], 'grading_label': state['grading']['label'], 'feedback': state['grading'].get('why', '')}, concept_id=state['concept_id'], correct=state['grading']['correct'], idempotency_key=idempotency_key)
    post_mastery_snapshot = get_db().all_mastery(state['student_id'])
    session_policy.touch_session(session_id, concept_id=state['concept_id'], mastery_snapshot=post_mastery_snapshot)
    return {'p_before': p_before, 'p_after': p_after, 'session_id': session_id}

def node_pick_next(state: LearnerState) -> dict:
    next_pick = pick_next_concept(state['student_id'], state['candidates'], just_answered_concept_id=state['concept_id'], just_answered_correct=state['grading']['correct'])
    return {'next_pick': next_pick}

def build_graph():
    g = StateGraph(LearnerState)
    g.add_node('retrieve', node_retrieve)
    g.add_node('tutor', node_tutor)
    g.add_node('assess', node_assess)
    g.add_node('bkt_update', node_bkt_update)
    g.add_node('pick_next', node_pick_next)
    g.set_entry_point('retrieve')
    g.add_edge('retrieve', 'tutor')
    g.add_edge('tutor', 'assess')
    g.add_edge('assess', 'bkt_update')
    g.add_edge('bkt_update', 'pick_next')
    g.add_edge('pick_next', END)
    return g.compile()
_graph = None

def _get_graph():
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph

def run_turn(student_id: str, ka_id: str, engine, answer_provider, concept_id: str | None=None, concept_name: str | None=None, just_answered_concept_id: str | None=None, just_answered_correct: bool | None=None) -> dict:
    """Runs exactly one loop turn. If concept_id isn't given, the ZPD policy
    picks it first (this is what GET /tutor/next does). Returns the final
    LearnerState dict - micro-lesson, citations, question, grading, mastery
    before/after, and the next pick, all in one trace."""
    candidates = get_ka_concept_ids(ka_id)
    if not candidates:
        raise RuntimeError(f'No concepts found for ka_id={ka_id!r} - is Layer B loaded for this KA?')
    if concept_id is None:
        pick = pick_next_concept(student_id, candidates, just_answered_concept_id=just_answered_concept_id, just_answered_correct=just_answered_correct)
        if pick['concept_id'] is None:
            return {'student_id': student_id, 'ka_id': ka_id, 'concept_id': None, 'next_pick': pick}
        concept_id, concept_name = (pick['concept_id'], pick['name'])
    initial_state: LearnerState = {'student_id': student_id, 'ka_id': ka_id, 'concept_id': concept_id, 'concept_name': concept_name, 'candidates': candidates, 'engine': engine, 'answer_provider': answer_provider}
    final_state = _get_graph().invoke(initial_state)
    return final_state

def build_start_graph():
    g = StateGraph(LearnerState)
    g.add_node('retrieve', node_retrieve)
    g.add_node('tutor', node_tutor)
    g.add_node('generate_question', node_generate_question)
    g.set_entry_point('retrieve')
    g.add_edge('retrieve', 'tutor')
    g.add_edge('tutor', 'generate_question')
    g.add_edge('generate_question', END)
    return g.compile()

def build_answer_graph():
    g = StateGraph(LearnerState)
    g.add_node('grade', node_grade)
    g.add_node('bkt_update', node_bkt_update)
    g.add_node('pick_next', node_pick_next)
    g.set_entry_point('grade')
    g.add_edge('grade', 'bkt_update')
    g.add_edge('bkt_update', 'pick_next')
    g.add_edge('pick_next', END)
    return g.compile()
_start_graph = None
_answer_graph = None

def _get_start_graph():
    global _start_graph
    if _start_graph is None:
        _start_graph = build_start_graph()
    return _start_graph

def _get_answer_graph():
    global _answer_graph
    if _answer_graph is None:
        _answer_graph = build_answer_graph()
    return _answer_graph

def start_turn(student_id: str, ka_id: str, engine, concept_id: str | None=None, concept_name: str | None=None, just_answered_concept_id: str | None=None, just_answered_correct: bool | None=None) -> dict:
    """Phase 1: ZPD-pick a concept (unless one is given), retrieve its
    citations, generate the micro-lesson, generate the check question. NO
    grading, NO BKT update, NO next-pick yet - those need the student's
    real answer first (submit_answer, below)."""
    candidates = get_ka_concept_ids(ka_id)
    if not candidates:
        raise RuntimeError(f'No concepts found for ka_id={ka_id!r} - is Layer B loaded for this KA?')
    if concept_id is None:
        pick = pick_next_concept(student_id, candidates, just_answered_concept_id=just_answered_concept_id, just_answered_correct=just_answered_correct)
        if pick['concept_id'] is None:
            return {'student_id': student_id, 'ka_id': ka_id, 'concept_id': None, 'next_pick': pick}
        concept_id, concept_name = (pick['concept_id'], pick['name'])
    initial_state: LearnerState = {'student_id': student_id, 'ka_id': ka_id, 'concept_id': concept_id, 'concept_name': concept_name, 'candidates': candidates, 'engine': engine}
    final_state = _get_start_graph().invoke(initial_state)
    return final_state

def submit_answer(student_id: str, ka_id: str, concept_id: str, concept_name: str, citations: list[dict], lesson: dict, question: dict, mastery_before_turn: float, answer_text: str, mode: str='qa', idempotency_key: str | None=None) -> dict:
    """Phase 2: grade the student's real typed answer, update BKT, and pick
    the next concept. Takes back exactly what start_turn returned (plus the
    student's answer) - no server-side session state (this is a REST turn,
    not to be confused with PHASE 5e's session_id, which groups turns for
    research purposes and is looked up/created inside node_bkt_update).

    mode ("qa" | "flashcard" - PHASE 5e): which check-step presentation the
    student was shown. Purely a logged study variable - grade_answer() and
    bkt.update() run identically either way, see node_bkt_update.

    idempotency_key: pass the client's per-submit id (e.g. a turn id
    generated once and resent unchanged on a retried request) so a network
    retry of the same POST /tutor/answer logs the grade and mastery update
    at most once instead of double-counting - see node_bkt_update and
    learner_model.db.StudentDB.log_interaction_and_mastery. Optional and
    None by default, matching prior behavior for any caller that doesn't
    supply one yet."""
    candidates = get_ka_concept_ids(ka_id)
    initial_state: LearnerState = {'student_id': student_id, 'ka_id': ka_id, 'concept_id': concept_id, 'concept_name': concept_name, 'candidates': candidates, 'citations': citations, 'lesson': lesson, 'question': question, 'mastery_before_turn': mastery_before_turn, 'answer_text': answer_text, 'mode': mode, 'idempotency_key': idempotency_key}
    final_state = _get_answer_graph().invoke(initial_state)
    return final_state

def preview_next_concept(student_id: str, ka_id: str) -> dict:
    """Cheap ZPD lookup with NO LLM calls - just learner_model.policy's
    deterministic pick. Used by the student v3 Home screen's "Continue"
    card so it can show which concept comes next instantly, without paying
    for a lesson generation the student may not even tap into. Relies on
    pick_next_concept()'s determinism: as long as nothing else updates this
    student's mastery in between, the real POST /tutor/start call made when
    they actually tap "Continue" re-derives the identical concept."""
    candidates = get_ka_concept_ids(ka_id)
    if not candidates:
        return {'concept_id': None, 'name': None, 'reason': f'no concepts found for ka_id={ka_id!r}'}
    return pick_next_concept(student_id, candidates)

def submit_unsure(student_id: str, ka_id: str, concept_id: str, concept_name: str, lesson: dict, question: dict, mode: str='qa', idempotency_key: str | None=None) -> dict:
    """"I'm not sure" is NOT a wrong answer - it's an explicit absence of
    evidence. No grading LLM call, and critically NO bkt.update() call at
    all, so mastery is left byte-for-byte unchanged (not even a new
    mastery_log row is written - get_mastery() will keep returning
    whatever the last real observation set). The interaction is still
    logged (answer text "(I'm not sure)") so it counts toward
    attempted-count in dashboards, but with correct=False for the NOT NULL
    schema column - that flag is bookkeeping only here, never fed to BKT.
    just_answered_correct=None when picking the next concept, so the
    misconception-routing override (keyed on a CONCRETE wrong answer,
    see learner_model/policy.py) does not fire for an abstention either.

    PHASE 5e: still gets a session_id (mastery is unchanged, so the same
    snapshot serves as both "before" and "after" for this touch) and still
    logs which check-step mode was showing."""
    p_before = bkt.get_mastery(student_id, concept_id)
    grading = {'label': 'unsure', 'why': 'No worries - everyone skips one sometimes.', 'correct': None}
    mastery_snapshot = get_db().all_mastery(student_id)
    session_id = session_policy.get_or_create_session(student_id, mastery_snapshot)
    get_db().log_interaction(student_id=student_id, concept_id=concept_id, shown=lesson.get('explanation', ''), question=question['question'], answer="(I'm not sure)", correct=False, session_id=session_id, mode=mode, concept_name=concept_name, grading_label='unsure', feedback=grading['why'], idempotency_key=idempotency_key)
    session_policy.touch_session(session_id, concept_id=concept_id, mastery_snapshot=mastery_snapshot)
    candidates = get_ka_concept_ids(ka_id)
    next_pick = pick_next_concept(student_id, candidates, just_answered_concept_id=None, just_answered_correct=None)
    return {'grading': grading, 'p_before': p_before, 'p_after': p_before, 'next_pick': next_pick, 'session_id': session_id}

def build_explain_graph():
    g = StateGraph(LearnerState)
    g.add_node('retrieve', node_retrieve)
    g.add_node('tutor', node_tutor)
    g.set_entry_point('retrieve')
    g.add_edge('retrieve', 'tutor')
    g.add_edge('tutor', END)
    return g.compile()

def build_test_graph():
    g = StateGraph(LearnerState)
    g.add_node('retrieve', node_retrieve)
    g.add_node('generate_question', node_generate_question)
    g.set_entry_point('retrieve')
    g.add_edge('retrieve', 'generate_question')
    g.add_edge('generate_question', END)
    return g.compile()
_explain_graph = None
_test_graph = None

def _get_explain_graph():
    global _explain_graph
    if _explain_graph is None:
        _explain_graph = build_explain_graph()
    return _explain_graph

def _get_test_graph():
    global _test_graph
    if _test_graph is None:
        _test_graph = build_test_graph()
    return _test_graph

def explain_concept(student_id: str, ka_id: str, concept_id: str, concept_name: str, engine) -> dict:
    """PHASE 5f - lesson + citations for ONE specific concept, no question.
    Used by the "Explain this" bridge from Flashcards/Test, and by
    student5's LearnView when it's showing a scoped (non-ZPD) detour."""
    candidates = get_ka_concept_ids(ka_id)
    initial_state: LearnerState = {'student_id': student_id, 'ka_id': ka_id, 'concept_id': concept_id, 'concept_name': concept_name, 'candidates': candidates, 'engine': engine}
    return _get_explain_graph().invoke(initial_state)

def start_test_item(student_id: str, ka_id: str, concept_id: str, concept_name: str, engine) -> dict:
    """PHASE 5f - citations + a check question for ONE specific concept, no
    lesson. TestView draws its own disjoint sequence of concepts (see
    web/src/student5/TestView.jsx) and calls this once per item; grading
    still goes through the existing submit_answer()/POST /tutor/answer -
    only question generation needed a lesson-free variant."""
    candidates = get_ka_concept_ids(ka_id)
    initial_state: LearnerState = {'student_id': student_id, 'ka_id': ka_id, 'concept_id': concept_id, 'concept_name': concept_name, 'candidates': candidates, 'engine': engine}
    return _get_test_graph().invoke(initial_state)
