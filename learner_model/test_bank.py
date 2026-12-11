"""Persistent, separately authored MCQ bank and opaque server-side attempts.

Answer keys/evidence stay on the server until grading. Stored results make
sequential retries idempotent. A persisted submission and durable DB key
protect grading/interaction counts across an interrupted result save.
The lock serializes local-process submissions;
multi-worker transactional grading is outside this local prototype's scope.
"""
import random
import threading
import time
import uuid
from agents.mcq_agent import generate_mcq, generation_trace, spec_mode
from learner_model.db import get_db
from learner_model.question_registry import register_historical_formative, reserve
_lock = threading.RLock()
EXPOSURE_NAMESPACE = 'item_exposure'
RELEASED_PRACTICE_NAMESPACE = 'released_practice'

def candidate_item_keys(ka_id, concept_id, db=None):
    """Stored items that may be served for this concept, in preference order: the legacy mcq-v1
    item, then the practice items released in step 4 (baseline generator, released under
    docs/bank-release-rule.md). Reserved pre/post items are never listed here."""
    keys = [f'mcq-v1::{ka_id}::{concept_id}']
    released = (db or get_db()).get_record(RELEASED_PRACTICE_NAMESPACE, concept_id) or {}
    return keys + [k for k in released.get('item_keys', []) if k not in keys]

def servable_keys(db, candidates):
    """Drop any stored item whose question is reserved for the pre/post-test (step 5): such items
    are never served in Progress check or Quiz me. A key with no stored item yet stays (the legacy
    item is generated on first use, and generation itself refuses reserved stems)."""
    from learner_model.parallel_forms import is_reserved
    keep = []
    for key in candidates:
        item = db.get_record('test_item', key)
        if item is None or not is_reserved(db, item.get('question', '')):
            keep.append(key)
    return keep

def choose_item_key(candidates, exposure_items):
    """Unseen items first (in candidate order). When every item has been seen, repeat the one
    shown least often, then the one shown longest ago (BKT step 1: repeats are allowed and
    still update P(L))."""
    unseen = [k for k in candidates if k not in exposure_items]
    if unseen:
        return unseen[0]
    return min(candidates, key=lambda k: (exposure_items[k].get('count', 0), exposure_items[k].get('last_at', ''), k))

def new_option_order(n, previous=None, rng=None):
    """A shuffled option order that differs from the order this student saw last time."""
    rng = rng or random.SystemRandom()
    order = list(range(n))
    for _ in range(20):
        rng.shuffle(order)
        if n < 2 or order != list(previous or []):
            return order
    return order[1:] + order[:1]

def _exposure_key(student_id, concept_id):
    return f'{student_id}::{concept_id}'

def _record_exposure(db, student_id, concept_id, item_key, order):
    record = db.get_record(EXPOSURE_NAMESPACE, _exposure_key(student_id, concept_id)) or {'items': {}}
    seen = record['items'].get(item_key, {'count': 0})
    record['items'][item_key] = {'count': seen['count'] + 1, 'last_order': list(order), 'last_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    db.put_record(EXPOSURE_NAMESPACE, _exposure_key(student_id, concept_id), record, overwrite=True)

def start_item(student_id, ka_id, concept_id, engine, run_id=None):
    from learner_model.policy import get_ka_concept_ids
    spec_mode()
    db = get_db()
    concept = next((c for c in get_ka_concept_ids(ka_id) if c['id'] == concept_id), None)
    if concept is None:
        raise ValueError('Concept does not belong to the selected topic')
    with _lock:
        exposure = (db.get_record(EXPOSURE_NAMESPACE, _exposure_key(student_id, concept_id)) or {'items': {}})['items']
        candidates = servable_keys(db, candidate_item_keys(ka_id, concept_id, db))
        if not candidates:
            raise ValueError('No practice question is available for this concept')
        stored = [k for k in candidates if db.get_record('test_item', k) is not None]
        if stored:
            candidates = stored
        key = choose_item_key(candidates, exposure)
        item = db.get_record('test_item', key)
        if item is None:
            with generation_trace(concept['name'], concept_id=concept_id, ka_id=ka_id, item_key=key, max_generation_attempts=3) as audit:
                register_historical_formative(db)
                if hasattr(engine, 'citations_for_node'):
                    citations = engine.citations_for_node(concept_id)
                    audit.emit('evidence_selected', retrieval_mode='exact_node', concept_id=concept_id, citations=citations)
                else:
                    trace = engine.retrieve(concept['name'], top_k=3, min_score=0.3)
                    citations = [c for c in trace['citations'] if c['node_id'] == concept_id]
                    audit.emit('evidence_selected', retrieval_mode='semantic_fallback', query=concept['name'], settings={'top_k': 3, 'min_score': 0.3}, retrieval_trace=trace, citations=citations)
                if not citations:
                    audit.emit('request_rejected', reason='missing_exact_source_evidence')
                    raise ValueError('This concept has no exact SWEBOK evidence for a grounded test item')
                failures = []
                for _ in range(3):
                    try:
                        authored = generate_mcq(concept['name'], citations)
                    except ValueError as exc:
                        failures.append(str(exc))
                        audit.emit('candidate_rejected', attempt_id=audit.last_attempt_id, reason='author_validation', detail=str(exc))
                        continue
                    if reserve(db, authored['question'], 'test'):
                        audit.emit('candidate_selected', attempt_id=audit.last_attempt_id, candidate=authored, partition='test')
                        break
                    failures.append('question overlaps a formative teaching question')
                    audit.emit('candidate_rejected', attempt_id=audit.last_attempt_id, reason='formative_overlap', candidate=authored)
                else:
                    detail = failures[-1] if failures else 'unknown validation failure'
                    audit.emit('request_rejected', reason='generation_attempts_exhausted', failures=failures)
                    raise ValueError(f'Could not author a valid, separate test question ({detail})')
                item = {**authored, 'concept_id': concept_id, 'concept_name': concept['name'], 'ka_id': ka_id, 'citations': citations, 'source': 'test_bank_mcq_v1'}
                db.put_record('test_item', key, item)
                item = db.get_record('test_item', key)
                audit.emit('item_stored', item_key=key, attempt_id=audit.last_attempt_id, item=item)
                audit.outcome = 'stored'
        existing_attempt = None
        if run_id:
            run = db.get_record('test_run', run_id)
            if not run or run.get('student_id') != student_id:
                raise ValueError('Test run was not found')
            for linked_id in run.get('attempt_ids', []):
                linked = db.get_record('test_attempt', linked_id)
                if linked and linked.get('item_key') == key:
                    existing_attempt = (linked_id, linked)
                    break
        if existing_attempt:
            attempt_id, attempt = existing_attempt
            order = attempt['order']
        else:
            order = new_option_order(len(item['options']), (exposure.get(key) or {}).get('last_order'))
            attempt_id = uuid.uuid4().hex
            db.put_record('test_attempt', attempt_id, {'student_id': student_id, 'item_key': key, 'order': order, 'run_id': run_id, 'repeat': key in exposure})
            _record_exposure(db, student_id, concept_id, key, order)
            if run_id:
                from learner_model.test_runs import attach_attempt
                attach_attempt(run_id, student_id, attempt_id)
    return {'attempt_id': attempt_id, 'concept_id': concept_id, 'concept_name': concept['name'], 'question': {'type': 'mcq', 'source': item['source'], 'question': item['question'], 'options': [{'id': str(i), 'text': item['options'][original]} for i, original in enumerate(order)]}}

def answer_item(student_id, attempt_id, selected_option=None, unsure=False):
    from agents.orchestrator import node_bkt_update, submit_unsure
    db = get_db()
    with _lock:
        attempt = db.get_record('test_attempt', attempt_id)
        if attempt is None or attempt['student_id'] != student_id:
            raise KeyError('Test attempt not found for this student')
        if attempt.get('result') is not None:
            return attempt['result']
        item = db.get_record('test_item', attempt['item_key'])
        option_ids = [str(i) for i in range(len(attempt['order']))]
        if not unsure and selected_option not in option_ids:
            raise ValueError('Select one of the supplied options')
        submission = attempt.get('submission')
        if submission is None:
            submission = {'selected_option': selected_option, 'unsure': bool(unsure)}
            attempt['submission'] = submission
            db.put_record('test_attempt', attempt_id, attempt, overwrite=True)
        selected_option = submission['selected_option']
        unsure = submission['unsure']
        idempotency_key = f'test-attempt::{student_id}::{attempt_id}'
        if unsure:
            result = submit_unsure(student_id, item['ka_id'], item['concept_id'], item['concept_name'], {'explanation': ''}, {'question': item['question']}, mode='test', idempotency_key=idempotency_key)
        else:
            original = attempt['order'][int(selected_option)]
            correct = original == item['correct_index']
            grading = {'label': 'correct' if correct else 'incorrect', 'correct': correct, 'why': item['explanation']}
            result = {'grading': grading, **node_bkt_update({'student_id': student_id, 'concept_id': item['concept_id'], 'concept_name': item['concept_name'], 'lesson': {'explanation': ''}, 'question': {'question': item['question']}, 'answer_text': item['options'][original], 'grading': grading, 'mode': 'test', 'idempotency_key': idempotency_key})}
            from learner_model.v6_learning import record_misconception, resolve_misconceptions
            run = db.get_record('test_run', attempt.get('run_id')) if attempt.get('run_id') else None
            learning_session_id = (run or {}).get('source_learning_session_id') or (run or {}).get('session_id')
            if correct:
                resolve_misconceptions(student_id, item['concept_id'], {'question': item['question'], 'selected_answer': item['options'][original], 'result': 'correct'}, source_attempt_id=attempt_id)
            else:
                record_misconception(student_id, learning_session_id, item['concept_id'], 'concept_confusion', {'question': item['question'], 'selected_answer': item['options'][original], 'correct_answer': item['options'][item['correct_index']]}, concept_name=item['concept_name'], ka_id=item.get('ka_id'), confidence=0.6, method='objective_wrong_mcq', source_attempt_id=attempt_id)
        result['correct_option'] = str(attempt['order'].index(item['correct_index']))
        result['correct_answer'] = item['options'][item['correct_index']]
        attempt['selected_option'] = selected_option
        attempt['unsure'] = bool(unsure)
        attempt['result'] = result
        db.put_record('test_attempt', attempt_id, attempt, overwrite=True)
        return result
