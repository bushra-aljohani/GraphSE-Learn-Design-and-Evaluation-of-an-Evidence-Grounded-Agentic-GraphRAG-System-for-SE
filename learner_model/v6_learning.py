"""Student v6 session-learning records and deterministic projections.

This module is additive: Student v5 tables and behavior remain untouched.
Records use the existing cross-backend learning_records store.
"""
from __future__ import annotations
import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from learner_model.db import get_db
SCHEMA_VERSION = '6a.1'
LEVEL_POLICY_VERSION = 'learner-level-v1'
RECOMMENDATION_POLICY_VERSION = 'recommendation-v1'
SATISFACTION_INSTRUMENT_VERSION = 'session-satisfaction-v1'
SATISFACTION_RATINGS = ('bad', 'fine', 'good')
MISCONCEPTION_LABELS = {'concept_confusion', 'incomplete_definition', 'reversed_relationship', 'overgeneralization', 'incorrect_application', 'terminology_confusion', 'irrelevant_reasoning', 'insufficient_evidence'}
ROOT = Path(__file__).resolve().parent.parent
_recommendation_graph_cache = None

def _now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())

def _recommendation_graph():
    """Names plus structural learning-order predecessors.

    SEQUENCE_PRECEDES is explicitly a curriculum-order proxy, not a validated
    prerequisite claim. The UI and evidence text preserve that distinction.
    """
    global _recommendation_graph_cache
    if _recommendation_graph_cache is not None:
        return _recommendation_graph_cache
    names = {}
    kas = {}
    predecessors = {}
    nodes = ROOT / 'data' / 'canonical_nodes.jsonl'
    edges = ROOT / 'data' / 'structural_edges.jsonl'
    if nodes.exists():
        for line in nodes.read_text(encoding='utf-8').splitlines():
            row = json.loads(line)
            cid = row.get('canonical_id')
            names[cid] = row.get('name') or cid
            chunk = next((x.get('source_chunk_id', '') for x in row.get('provenance', []) if x.get('source_chunk_id')), '')
            if chunk.startswith('KA'):
                kas[cid] = chunk.split('_', 1)[0]
    if edges.exists():
        for line in edges.read_text(encoding='utf-8').splitlines():
            row = json.loads(line)
            if row.get('type') == 'SEQUENCE_PRECEDES':
                predecessors.setdefault(row.get('to_canonical_id'), []).append(row.get('from_canonical_id'))
    _recommendation_graph_cache = {'names': names, 'kas': kas, 'predecessors': predecessors}
    return _recommendation_graph_cache

def _as_utc_datetime(value):
    if isinstance(value, datetime):
        parsed = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        except ValueError:
            return None
    return None

def _days_since(value):
    parsed = _as_utc_datetime(value)
    return max(0, (datetime.now(timezone.utc) - parsed).days) if parsed else None

def learner_level(student_id, db=None):
    db = db or get_db()
    rows = db.dump_rows(student_id)
    mastery = db.all_mastery(student_id)
    graded = [r for r in rows.get('interactions', []) if r.get('grading_label') != 'unsure']
    average = sum(mastery.values()) / len(mastery) if mastery else 0.3
    if len(graded) >= 5 and average >= 0.75:
        level = 'proficient'
    elif len(graded) >= 2 or average >= 0.45:
        level = 'developing'
    else:
        level = 'foundation'
    return {'level': level, 'policy_version': LEVEL_POLICY_VERSION, 'graded_evidence': len(graded), 'average_recorded_mastery': average, 'calibration_status': 'pilot_heuristic'}

def start_learning_session(student_id, session_id):
    db = get_db()
    key = session_id
    existing = db.get_record('v6_learning_session', key)
    if existing:
        if existing.get('student_id') != student_id:
            raise KeyError('Learning session not found')
        return existing
    row = {'schema_version': SCHEMA_VERSION, 'student_id': student_id, 'session_id': session_id, 'status': 'learning', 'started_at': _now(), 'finished_at': None, 'concepts': [], 'conversation_turn_ids': [], 'assessment_run_id': None, 'level_at_start': learner_level(student_id, db)}
    db.put_record('v6_learning_session', key, row)
    return row

def record_session_satisfaction(student_id, session_id, rating, *, event_id, concept_id=None, turn_count=0):
    """Append one satisfaction response without changing mastery.

    Responses are intentionally append-only so a learner may change their
    answer while the study dataset retains the timing and sequence.
    """
    db = get_db()
    session = db.get_record('v6_learning_session', session_id)
    if not session or session.get('student_id') != student_id:
        raise KeyError('Learning session not found')
    normalized = str(rating or '').strip().lower()
    if normalized not in SATISFACTION_RATINGS:
        raise ValueError('Satisfaction must be bad, fine, or good')
    payload = {'rating': normalized, 'question': 'How is this learning session going?', 'scale': list(SATISFACTION_RATINGS), 'instrument_version': SATISFACTION_INSTRUMENT_VERSION, 'turn_count': max(0, int(turn_count or 0)), 'recorded_at_ns': time.time_ns()}
    db.log_study_event(event_id=event_id, student_id=student_id, session_id=session_id, mode='conversation', event_type='satisfaction_submitted', concept_id=concept_id, payload=payload)
    return {'saved': True, 'student_id': student_id, 'session_id': session_id, 'concept_id': concept_id, **payload}

def session_satisfaction(student_id, session_id):
    """Return all responses and the latest selection for one owned session."""
    db = get_db()
    session = db.get_record('v6_learning_session', session_id)
    if not session or session.get('student_id') != student_id:
        raise KeyError('Learning session not found')
    responses = [row for row in db.list_study_events(student_id, session_id=session_id, mode='conversation') if row.get('event_type') == 'satisfaction_submitted']
    responses.sort(key=lambda row: (row.get('payload', {}).get('recorded_at_ns', 0), str(row.get('ts') or '')))
    latest = responses[-1] if responses else None
    return {'student_id': student_id, 'session_id': session_id, 'instrument_version': SATISFACTION_INSTRUMENT_VERSION, 'latest': {'rating': latest['payload']['rating'], 'concept_id': latest.get('concept_id'), 'turn_count': latest['payload'].get('turn_count', 0), 'ts': latest.get('ts')} if latest else None, 'response_count': len(responses), 'responses': responses}

def record_turn(student_id, session_id, concept_id, concept_name, intent, question, answer, citations=None, response_type='grounded_text', source_type='swebok_grounded', ka_id=None, asset=None, model=None, level=None, presentation=None, focus=None, action=None, target=None, language=None):
    db = get_db()
    session = start_learning_session(student_id, session_id)
    if session['student_id'] != student_id or session['status'] != 'learning':
        raise ValueError('Learning session is not open')
    turn_id = f'v6turn_{uuid.uuid4().hex}'
    row = {'schema_version': SCHEMA_VERSION, 'turn_id': turn_id, 'student_id': student_id, 'session_id': session_id, 'concept_id': concept_id, 'concept_name': concept_name, 'ka_id': ka_id, 'intent': intent, 'question': question, 'answer': answer, 'citations': citations or [], 'asset': asset, 'presentation': presentation, 'focus': focus, 'action': action or intent, 'target': target, 'language': language, 'response_type': response_type, 'source_type': source_type, 'model': model, 'learner_level': level or learner_level(student_id, db), 'created_at': _now()}
    db.put_record('v6_conversation_turn', turn_id, row)
    if concept_id not in [c['concept_id'] for c in session['concepts']]:
        session['concepts'].append({'concept_id': concept_id, 'concept_name': concept_name, 'ka_id': ka_id, 'engagement_state': 'engaged', 'first_seen_at': row['created_at']})
    session['conversation_turn_ids'].append(turn_id)
    db.put_record('v6_learning_session', session_id, session, overwrite=True)
    db.touch_session(session_id, concept_id=concept_id, mastery_snapshot=db.all_mastery(student_id))
    return row

def conversation_context(student_id, session_id, concept_id, limit=12):
    """Return trusted prior turns and the latest asset for one learner/session/concept.

    Turn ids come from the owning session record, then every payload is checked again.
    This prevents client-supplied history and cross-student/session context leakage.
    """
    db = get_db()
    session = db.get_record('v6_learning_session', session_id)
    if not session or session.get('student_id') != student_id:
        raise KeyError('Learning session not found')
    turns = []
    for turn_id in session.get('conversation_turn_ids', []):
        turn = db.get_record('v6_conversation_turn', turn_id)
        if not turn or turn.get('student_id') != student_id or turn.get('session_id') != session_id:
            continue
        if turn.get('concept_id') != concept_id:
            continue
        turns.append(turn)
    all_turns = turns
    latest_asset = next((turn.get('asset') for turn in reversed(all_turns) if turn.get('asset')), None)
    recent_assets = []
    seen_assets = set()
    for turn in all_turns:
        asset = turn.get('asset')
        if not asset:
            continue
        key = asset.get('asset_id') or json.dumps(asset, sort_keys=True, ensure_ascii=False)
        if key in seen_assets:
            continue
        seen_assets.add(key)
        recent_assets.append(asset)
    latest_focus = next((turn.get('focus') for turn in reversed(all_turns) if turn.get('focus')), None)
    turns = all_turns[-limit:]
    history = []
    for turn in turns:
        if turn.get('question'):
            history.append({'role': 'student', 'content': turn['question']})
        if turn.get('answer'):
            history.append({'role': 'tutor', 'content': turn['answer']})
    return {'history': history, 'latest_asset': latest_asset, 'recent_assets': recent_assets[-12:], 'focus': latest_focus, 'turns': all_turns, 'turn_count': len(all_turns)}

def finish_learning_session(student_id, session_id):
    db = get_db()
    session = db.get_record('v6_learning_session', session_id)
    if not session or session['student_id'] != student_id:
        raise KeyError('Learning session not found')
    if not session['concepts']:
        raise ValueError('Study at least one concept before finishing the session')
    if session['status'] == 'learning':
        session.update({'status': 'assessment_pending', 'finished_at': _now(), 'assessment_blueprint': {'version': 'session-blueprint-v1', 'source_session_id': session_id, 'concepts': [dict(c) for c in session['concepts']], 'minimum_questions': min(3, len(session['concepts'])), 'target_minimum_questions': 3, 'maximum_questions': 8, 'feedback_release': 'after_submission'}})
        db.put_record('v6_learning_session', session_id, session, overwrite=True)
    return session

def link_assessment_run(student_id, session_id, run_id):
    """Attach one test run to the frozen learning-session blueprint."""
    db = get_db()
    session = db.get_record('v6_learning_session', session_id)
    if not session or session.get('student_id') != student_id:
        raise KeyError('Learning session not found')
    if session.get('status') not in ('assessment_pending', 'assessment_in_progress', 'completed'):
        raise ValueError('Finish the learning session before starting its assessment')
    existing = session.get('assessment_run_id')
    if existing and existing != run_id:
        previous = db.get_record('test_run', existing)
        if not previous or previous.get('status') != 'preparation_failed':
            raise ValueError('This learning session already has an assessment run')
    session['assessment_run_id'] = run_id
    if session.get('status') != 'completed':
        session['status'] = 'assessment_in_progress'
    db.put_record('v6_learning_session', session_id, session, overwrite=True)
    return session

def complete_session_assessment(student_id, session_id, run_id):
    db = get_db()
    session = db.get_record('v6_learning_session', session_id)
    if not session or session.get('student_id') != student_id:
        raise KeyError('Learning session not found')
    if session.get('assessment_run_id') != run_id:
        raise ValueError('Assessment run does not match this learning session')
    session['status'] = 'completed'
    session['assessment_completed_at'] = _now()
    db.put_record('v6_learning_session', session_id, session, overwrite=True)
    return session

def record_misconception(student_id, session_id, concept_id, label, evidence, *, concept_name=None, ka_id=None, confused_with=None, confidence=None, method='llm_hypothesis', source_turn_id=None, source_attempt_id=None):
    if label not in MISCONCEPTION_LABELS:
        raise ValueError('Unsupported misconception label')
    db = get_db()
    existing = next((x['payload'] for x in reversed(db.list_records('v6_misconception')) if x['payload'].get('student_id') == student_id and x['payload'].get('concept_id') == concept_id and (x['payload'].get('label') == label) and (x['payload'].get('resolution_state') == 'open')), None)
    if existing:
        existing['observations'] = existing.get('observations', 1) + 1
        existing['last_seen_at'] = _now()
        existing['latest_evidence'] = evidence
        existing['confidence'] = max(existing.get('confidence') or 0, confidence or 0)
        if source_turn_id:
            existing['source_turn_ids'] = [*existing.get('source_turn_ids', []), source_turn_id]
        if source_attempt_id:
            existing['source_attempt_ids'] = [*existing.get('source_attempt_ids', []), source_attempt_id]
        db.put_record('v6_misconception', existing['record_id'], existing, overwrite=True)
        return existing
    record_id = f'misconception_{uuid.uuid4().hex}'
    row = {'schema_version': SCHEMA_VERSION, 'record_id': record_id, 'student_id': student_id, 'session_id': session_id, 'concept_id': concept_id, 'concept_name': concept_name, 'ka_id': ka_id, 'label': label, 'confused_with': confused_with, 'evidence': evidence, 'confidence': confidence, 'method': method, 'human_review_status': 'unreviewed', 'resolution_state': 'open', 'observations': 1, 'source_turn_ids': [source_turn_id] if source_turn_id else [], 'source_attempt_ids': [source_attempt_id] if source_attempt_id else [], 'created_at': _now(), 'last_seen_at': _now()}
    db.put_record('v6_misconception', record_id, row)
    return row

def resolve_misconceptions(student_id, concept_id, evidence, *, source_attempt_id=None):
    db = get_db()
    resolved = []
    for wrapped in db.list_records('v6_misconception'):
        row = wrapped['payload']
        if row.get('student_id') != student_id or row.get('concept_id') != concept_id or row.get('resolution_state') != 'open':
            continue
        row.update({'resolution_state': 'resolved', 'resolved_at': _now(), 'resolution_evidence': evidence, 'resolution_attempt_id': source_attempt_id})
        db.put_record('v6_misconception', row['record_id'], row, overwrite=True)
        resolved.append(row)
    return resolved

def list_misconceptions(student_id, include_resolved=True):
    rows = [x['payload'] for x in get_db().list_records('v6_misconception') if x['payload'].get('student_id') == student_id]
    if not include_resolved:
        rows = [x for x in rows if x.get('resolution_state') == 'open']
    return sorted(rows, key=lambda x: (x.get('resolution_state') != 'open', x.get('last_seen_at', x.get('created_at', ''))), reverse=True)

def review_misconception(record_id, reviewer_id, verdict, note=''):
    if verdict not in {'confirm', 'dismiss'}:
        raise ValueError('Verdict must be confirm or dismiss')
    db = get_db()
    row = db.get_record('v6_misconception', record_id)
    if not row:
        raise KeyError('Misconception record not found')
    row.update({'human_review_status': 'confirmed' if verdict == 'confirm' else 'dismissed', 'reviewer_id': reviewer_id, 'review_note': note, 'reviewed_at': _now()})
    if verdict == 'dismiss':
        row.update({'resolution_state': 'dismissed', 'resolved_at': _now()})
    db.put_record('v6_misconception', record_id, row, overwrite=True)
    return row

def recommendations(student_id):
    db = get_db()
    rows = db.dump_rows(student_id)
    mastery = db.all_mastery(student_id)
    wrong = {}
    last_seen = {}
    for item in rows.get('interactions', []):
        cid = item.get('concept_id')
        seen_at = _as_utc_datetime(item.get('ts'))
        if seen_at is not None and (cid not in last_seen or seen_at > last_seen[cid]):
            last_seen[cid] = seen_at
        if item.get('grading_label') in ('incorrect', 'partial'):
            wrong[cid] = wrong.get(cid, 0) + 1
    graph = _recommendation_graph()
    names = dict(graph['names'])
    kas = dict(graph['kas'])
    names.update({r.get('concept_id'): r.get('concept_name') for r in rows.get('interactions', []) if r.get('concept_name')})
    for record in db.list_records('v6_learning_session'):
        session = record['payload']
        if session.get('student_id') != student_id:
            continue
        for concept in session.get('concepts', []):
            names.setdefault(concept.get('concept_id'), concept.get('concept_name'))
            kas[concept.get('concept_id')] = concept.get('ka_id')
    open_misconceptions = list_misconceptions(student_id, False)
    mis_by_concept = {}
    for item in open_misconceptions:
        mis_by_concept.setdefault(item['concept_id'], []).append(item)
    candidates = set(mastery) | set(wrong) | set(mis_by_concept)
    items = []
    used = set()
    for target in sorted(candidates, key=lambda cid: (mastery.get(cid, 0.3), -wrong.get(cid, 0))):
        target_p = mastery.get(target, 0.3)
        if target_p >= 0.6 and (not wrong.get(target)) and (not mis_by_concept.get(target)):
            continue
        possible = [pre for pre in graph['predecessors'].get(target, []) if mastery.get(pre, 0.3) < target_p and mastery.get(pre, 0.3) < 0.6]
        if not possible:
            continue
        pre = min(possible, key=lambda cid: mastery.get(cid, 0.3))
        p = mastery.get(pre, 0.3)
        items.append({'concept_id': pre, 'concept_name': names.get(pre, pre), 'ka_id': kas.get(pre) or kas.get(target), 'recommendation_type': 'foundation', 'badge': 'START HERE · LEARNING ORDER', 'priority_score': 3 + (1 - p), 'mastery': p, 'why': f'{names.get(target, target)} appears later in the same SWEBOK learning sequence. Strengthening {names.get(pre, pre)} first may make it easier to revisit.', 'evidence': f'{round(target_p * 100)}% mastery on {names.get(target, target)}' + (f' · {wrong.get(target)} incorrect answer(s)' if wrong.get(target) else '') + ' · structural learning-order predecessor (not a validated prerequisite)', 'cta_label': f'Learn {names.get(pre, pre)} →', 'recommended_action': 'learn', 'misconceptions': []})
        used.add(pre)
        break
    for concept_id, signals in sorted(mis_by_concept.items(), key=lambda pair: -max((x.get('confidence') or 0 for x in pair[1]))):
        if concept_id in used:
            continue
        p = mastery.get(concept_id, 0.3)
        signal = signals[0]
        other = signal.get('confused_with')
        other_name = names.get(other, other) if other else None
        label = signal['label'].replace('_', ' ')
        items.append({'concept_id': concept_id, 'concept_name': names.get(concept_id, concept_id), 'ka_id': kas.get(concept_id) or signal.get('ka_id'), 'recommendation_type': 'misconception', 'badge': 'MISCONCEPTION', 'priority_score': 2.5 + (1 - p), 'mastery': p, 'why': f'Your recent evidence suggests {label}. ' + (f'A side-by-side comparison with {other_name} can clarify the distinction.' if other_name else 'Revisit the explanation and test the distinction with a focused example.'), 'evidence': f"Observed {sum((x.get('observations', 1) for x in signals))} time(s) · {wrong.get(concept_id, 0)} incorrect answer(s)", 'cta_label': f'Compare with {other_name} →' if other_name else f'Relearn {names.get(concept_id, concept_id)} →', 'recommended_action': 'compare' if other_name else 'relearn', 'misconceptions': [{'record_id': x['record_id'], 'label': x['label'], 'confidence': x.get('confidence'), 'observations': x.get('observations', 1)} for x in signals]})
        used.add(concept_id)
    for concept_id, p in sorted(mastery.items(), key=lambda pair: -pair[1]):
        age = _days_since(last_seen.get(concept_id))
        if concept_id in used or not 0.4 <= p < 0.6 or age is None or (age < 7):
            continue
        items.append({'concept_id': concept_id, 'concept_name': names.get(concept_id, concept_id), 'ka_id': kas.get(concept_id), 'recommendation_type': 'slipping', 'badge': 'REVIEW · SLIPPING', 'priority_score': 2 + (1 - p) + min(age, 30) / 100, 'mastery': p, 'why': f'You were close to mastery but have not answered about this concept for {age} days. A quick check can strengthen it.', 'evidence': f'Near mastery threshold · last graded evidence {age} days ago', 'cta_label': 'Take a quick check →', 'recommended_action': 'check', 'misconceptions': []})
        used.add(concept_id)
    for concept_id in sorted(candidates, key=lambda cid: (mastery.get(cid, 0.3), -wrong.get(cid, 0))):
        if concept_id in used or len(items) >= 5:
            continue
        p = mastery.get(concept_id, 0.3)
        errors = wrong.get(concept_id, 0)
        if p >= 0.6 and (not errors):
            continue
        items.append({'concept_id': concept_id, 'concept_name': names.get(concept_id, concept_id), 'ka_id': kas.get(concept_id), 'recommendation_type': 'weakness', 'badge': 'REVIEW · NEEDS PRACTICE', 'priority_score': 1 + (1 - p) + min(errors, 3) * 0.15, 'mastery': p, 'why': 'Your graded answers show that this concept needs another focused pass.', 'evidence': f'{errors} incorrect or partial answer(s) · {round(p * 100)}% current mastery', 'cta_label': f'Review {names.get(concept_id, concept_id)} →', 'recommended_action': 'relearn', 'misconceptions': []})
        used.add(concept_id)
    items.sort(key=lambda item: (-item['priority_score'], item['concept_name']))
    items = items[:5]
    return {'student_id': student_id, 'policy_version': RECOMMENDATION_POLICY_VERSION, 'generated_at': _now(), 'open_misconceptions': len(open_misconceptions), 'ranking_note': 'Ranked from graded mastery, misconception signals, recency, and structural learning-order gaps. Structural order is not a validated prerequisite claim.', 'items': items}
