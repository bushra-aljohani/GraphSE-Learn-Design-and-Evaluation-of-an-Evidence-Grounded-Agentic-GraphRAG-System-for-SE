"""Persistent test-run grouping around the existing idempotent MCQ attempts."""
from __future__ import annotations
import random
import threading
import time
import uuid
from datetime import datetime, timezone
from learner_model.db import get_db
NAMESPACE = 'test_run'
PROGRESS_CHECK_ITEMS = 10
STUDY_MODES = ('learn', 'flashcards', 'qa')
_lock = threading.RLock()

def _now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())

def _timestamp_key(value):
    """Return a comparable UTC timestamp for database and JSON values.

    SQLite records use ISO strings while PostgreSQL returns ``datetime``
    objects for TIMESTAMPTZ columns.  Test history can contain both forms.
    """
    if isinstance(value, datetime):
        parsed = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).timestamp()
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).timestamp()
        except ValueError:
            return float('-inf')
    return float('-inf')

def _timestamp_minute(value):
    if isinstance(value, datetime):
        parsed = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M')
    return str(value or '')[:16]

def studied_concept_ids(student_id, db=None) -> set[str]:
    db = db or get_db()
    return {e['concept_id'] for mode in STUDY_MODES for e in db.list_study_events(student_id, mode=mode) if e.get('concept_id')}

def progress_check_order(student_id, concepts, *, db=None, rng=None) -> list[dict]:
    """Progress check concept order (researcher decision, 24 October 2026): the student's studied
    concepts first, in random order; then the other course (or unit) concepts in random order,
    which fill the check only when fewer than PROGRESS_CHECK_ITEMS studied concepts give a
    question. ``concepts``: the candidate pool, each with an ``id``."""
    rng = rng or random.SystemRandom()
    studied = studied_concept_ids(student_id, db)
    first = [c for c in concepts if c['id'] in studied]
    rest = [c for c in concepts if c['id'] not in studied]
    rng.shuffle(first)
    rng.shuffle(rest)
    return first + rest

def start_run(student_id, ka_id, test_type='practice', session_id=None, retake_of=None, run_id=None, source_learning_session_id=None):
    if test_type not in ('practice', 'graded'):
        raise ValueError('Test type must be practice or graded')
    db = get_db()
    run_id = run_id or uuid.uuid4().hex
    with _lock:
        existing = db.get_record(NAMESPACE, run_id)
        if existing:
            if existing['student_id'] != student_id:
                raise ValueError('Test run belongs to another student')
            return existing
        if retake_of:
            previous = db.get_record(NAMESPACE, retake_of)
            if not previous or previous['student_id'] != student_id:
                raise ValueError('Retake source was not found')
            if previous.get('status') != 'completed':
                raise ValueError('Only a completed test can be retaken')
        row = {'run_id': run_id, 'student_id': student_id, 'session_id': session_id, 'ka_id': ka_id, 'test_type': test_type, 'status': 'preparing', 'retake_of': retake_of, 'attempt_ids': [], 'source_learning_session_id': source_learning_session_id, 'question_bank_version': 'mcq-v1', 'failure_reason': None, 'started_at': _now(), 'completed_at': None, 'correct': None, 'total': None, 'score': None, 'responses': []}
        db.put_record(NAMESPACE, run_id, row)
        return row

def attach_attempt(run_id, student_id, attempt_id):
    if not run_id:
        return
    db = get_db()
    with _lock:
        row = db.get_record(NAMESPACE, run_id)
        if not row or row['student_id'] != student_id:
            raise ValueError('Test run was not found')
        if row['status'] == 'completed':
            raise ValueError('Completed test runs cannot receive new attempts')
        if attempt_id not in row['attempt_ids']:
            row['attempt_ids'].append(attempt_id)
        row['status'] = 'in_progress'
        db.put_record(NAMESPACE, run_id, row, overwrite=True)

def complete_run(student_id, run_id):
    db = get_db()
    with _lock:
        row = db.get_record(NAMESPACE, run_id)
        if not row or row['student_id'] != student_id:
            raise KeyError('Test run not found')
        if row.get('status') == 'completed':
            return row
        if not row.get('attempt_ids'):
            raise ValueError('Test run has no questions')
        responses = []
        for attempt_id in row['attempt_ids']:
            attempt = db.get_record('test_attempt', attempt_id)
            if not attempt or attempt.get('result') is None:
                raise ValueError('Every test question must be submitted before completion')
            item = db.get_record('test_item', attempt['item_key'])
            result = attempt['result']
            selected = None
            if not attempt.get('unsure') and attempt.get('selected_option') is not None:
                selected = item['options'][attempt['order'][int(attempt['selected_option'])]]
            responses.append({'attempt_id': attempt_id, 'concept_id': item['concept_id'], 'concept_name': item['concept_name'], 'question': item['question'], 'selected_answer': selected, 'correct_answer': item['options'][item['correct_index']], 'correct': bool(result['grading'].get('correct')), 'grading_label': result['grading']['label'], 'feedback': result['grading'].get('why'), 'p_before': result.get('p_before'), 'p_after': result.get('p_after')})
        correct = sum((item['correct'] for item in responses))
        total = len(responses)
        row.update({'status': 'completed', 'completed_at': _now(), 'correct': correct, 'total': total, 'score': correct / total if total else 0, 'responses': responses})
        db.put_record(NAMESPACE, run_id, row, overwrite=True)
        return row

def fail_preparation(student_id, run_id, reason):
    db = get_db()
    with _lock:
        row = db.get_record(NAMESPACE, run_id)
        if not row or row['student_id'] != student_id:
            raise KeyError('Test run not found')
        if row.get('status') == 'completed':
            return row
        row.update({'status': 'preparation_failed', 'failure_reason': str(reason)[:1000], 'completed_at': _now()})
        db.put_record(NAMESPACE, run_id, row, overwrite=True)
        return row

def get_run(student_id, run_id):
    row = get_db().get_record(NAMESPACE, run_id)
    return row if row and row.get('student_id') == student_id else None

def list_runs(student_id, db=None):
    db = db or get_db()
    rows = [record['payload'] for record in db.list_records(NAMESPACE) if record['payload'].get('student_id') == student_id]
    first_persisted = min((_timestamp_key(row.get('started_at')) for row in rows), default=None)
    legacy = [item for item in db.dump_rows(student_id).get('interactions', []) if item.get('mode') == 'test' and (first_persisted is None or _timestamp_key(item.get('ts')) < first_persisted)]
    groups = {}
    for item in legacy:
        key = (item.get('session_id') or 'no-session', _timestamp_minute(item.get('ts')))
        groups.setdefault(key, []).append(item)
    for (session_id, _minute), items in groups.items():
        items = sorted(items, key=lambda item: item.get('id', 0))
        for offset in range(0, len(items), 10):
            block = items[offset:offset + 10]
            if len(block) < 2:
                continue
            correct = sum((bool(item.get('correct')) for item in block))
            total = len(block)
            rows.append({'run_id': f"legacy::{session_id}::{block[0].get('id', offset)}", 'student_id': student_id, 'session_id': session_id, 'ka_id': 'legacy', 'test_type': 'practice', 'status': 'completed', 'retake_of': None, 'legacy': True, 'started_at': block[0].get('ts'), 'completed_at': block[-1].get('ts'), 'correct': correct, 'total': total, 'score': correct / total, 'responses': [{'attempt_id': f"legacy-interaction-{item.get('id')}", 'concept_id': item.get('concept_id'), 'concept_name': item.get('concept_name') or item.get('concept_id'), 'question': item.get('question'), 'selected_answer': item.get('answer'), 'correct_answer': None, 'correct': bool(item.get('correct')), 'grading_label': item.get('grading_label') or ('correct' if item.get('correct') else 'incorrect'), 'feedback': item.get('feedback'), 'p_before': None, 'p_after': None} for item in block]})
    return sorted(rows, key=lambda row: (_timestamp_key(row.get('started_at')), row.get('run_id', '')), reverse=True)
