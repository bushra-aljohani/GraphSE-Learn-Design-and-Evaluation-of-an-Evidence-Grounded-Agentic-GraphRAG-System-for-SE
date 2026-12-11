"""Versioned assessment forms and attempts stored through StudentDB records.

Research forms are activated only after their manifest says status=locked and
human_reviewed=true. A separately labelled development mock may be activated
for local pipeline testing; its results remain marked as mock data.
"""
from __future__ import annotations
import random, time, uuid
from learner_model.db import get_db
ENTRY_KIND = 'entry_pretest'
EXIT_KIND = 'exit_posttest'

def _now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())

def _active_key(kind):
    return f'active::{kind}'

def active_form(kind=ENTRY_KIND):
    db = get_db()
    pointer = db.get_record('assessment_active', _active_key(kind))
    if not pointer:
        return None
    form = db.get_record('assessment_form', pointer['form_id'])
    if not form or form.get('status') != 'locked':
        return None
    if form.get('human_reviewed') is not True and form.get('development_mock') is not True:
        return None
    return form

def status(student_id, kind=ENTRY_KIND):
    db = get_db()
    form = active_form(kind)
    completion = db.get_record('assessment_completion', f'{student_id}::{kind}')
    if kind == EXIT_KIND:
        from learner_model.parallel_forms import window
        is_open = bool(window(kind).get('open'))
        return {'kind': kind, 'configured': form is not None, 'open': is_open, 'completed': completion is not None, 'available': form is not None and is_open and (completion is None), 'form_id': form.get('form_id') if form else None, 'result': student_view(completion)}
    prior_activity = bool(db.dump_rows(student_id).get('interactions', []))
    eligible = completion is not None or not prior_activity
    return {'kind': kind, 'configured': form is not None, 'eligible': eligible, 'required': form is not None and completion is None and eligible, 'completed': completion is not None, 'form_id': form.get('form_id') if form else None, 'development_mock': bool(form and form.get('development_mock')), 'result': student_view(completion), 'reason': None if eligible else 'Existing learning activity prevents a valid entry baseline'}
STUDENT_RESULT_FIELDS = ('instance_id', 'kind', 'form_id', 'form_version', 'correct', 'total', 'score', 'completed_at', 'development_mock')

def course_scores(responses):
    out = {}
    for r in responses:
        row = out.setdefault(r.get('ka_id'), {'ka_id': r.get('ka_id'), 'correct': 0, 'total': 0})
        row['total'] += 1
        row['correct'] += bool(r.get('correct'))
    return [out[k] for k in sorted(out, key=str)]

def student_view(result):
    """The copy of a completion result that may be shown to the student."""
    if not result:
        return result
    view = {k: result[k] for k in STUDENT_RESULT_FIELDS if k in result}
    if result.get('kind', ENTRY_KIND) == ENTRY_KIND:
        view['course_scores'] = course_scores(result.get('responses', []))
    return view

def start(student_id, kind=ENTRY_KIND):
    if kind not in (ENTRY_KIND, EXIT_KIND):
        raise ValueError(f'Unknown assessment kind {kind!r}')
    form = active_form(kind)
    if not form:
        raise ValueError('No locked entry pre-test form is active' if kind == ENTRY_KIND else 'No post-test form is active')
    existing = get_db().get_record('assessment_completion', f'{student_id}::{kind}')
    if existing:
        return {'completed': True, 'result': student_view(existing)}
    if kind == EXIT_KIND:
        from learner_model.parallel_forms import window
        if not window(kind).get('open'):
            raise ValueError('The post-test is not open yet')
    elif get_db().dump_rows(student_id).get('interactions', []):
        raise ValueError('Entry pre-test is available only before learning activity begins')
    order = list(range(len(form['items'])))
    random.SystemRandom().shuffle(order)
    instance_id = uuid.uuid4().hex
    get_db().put_record('assessment_instance', instance_id, {'instance_id': instance_id, 'student_id': student_id, 'kind': kind, 'form_id': form['form_id'], 'form_version': form['version'], 'selection_policy': 'fixed_locked_form', 'order': order, 'started_at': _now(), 'completed_at': None})
    public = []
    for position, item_index in enumerate(order):
        item = form['items'][item_index]
        option_order = list(range(len(item['options'])))
        random.SystemRandom().shuffle(option_order)
        public.append({'item_id': item['item_id'], 'concept_id': item['concept_id'], 'concept_name': item['concept_name'], 'position': position + 1, 'question': item['question'], 'options': [{'id': str(i), 'text': item['options'][j]} for i, j in enumerate(option_order)], '_option_order': option_order})
    instance = get_db().get_record('assessment_instance', instance_id)
    instance['public_order'] = [{'item_id': x['item_id'], 'option_order': x.pop('_option_order')} for x in public]
    get_db().put_record('assessment_instance', instance_id, instance, overwrite=True)
    return {'completed': False, 'instance_id': instance_id, 'kind': kind, 'form_id': form['form_id'], 'form_version': form['version'], 'development_mock': bool(form.get('development_mock')), 'items': public}

def submit(student_id, instance_id, answers):
    db = get_db()
    instance = db.get_record('assessment_instance', instance_id)
    if not instance or instance['student_id'] != student_id:
        raise KeyError('Assessment instance not found')
    if instance.get('result') is not None:
        return student_view(instance['result'])
    form = db.get_record('assessment_form', instance['form_id'])
    by_id = {i['item_id']: i for i in form['items']}
    answer_map = {a['item_id']: a.get('selected_option') for a in answers}
    rows = []
    for public in instance['public_order']:
        item = by_id[public['item_id']]
        selected = answer_map.get(item['item_id'])
        correct = False
        answer_text = None
        if selected is not None and str(selected).isdigit() and (int(selected) < len(public['option_order'])):
            original = public['option_order'][int(selected)]
            correct = original == item['correct_index']
            answer_text = item['options'][original]
        item_parts = item['item_id'].split('::')
        ka_id = item.get('ka_id') or (item_parts[1] if len(item_parts) > 2 and item_parts[1].startswith('KA') else None)
        rows.append({'item_id': item['item_id'], 'ka_id': ka_id, 'unit_id': item.get('unit_id'), 'concept_id': item['concept_id'], 'concept_name': item['concept_name'], 'selected_option': selected, 'answer_text': answer_text, 'correct': correct, 'correct_answer': item['options'][item['correct_index']], 'explanation': item['explanation']})
    correct = sum((r['correct'] for r in rows))
    result = {'instance_id': instance_id, 'kind': instance['kind'], 'form_id': instance['form_id'], 'form_version': instance['form_version'], 'correct': correct, 'total': len(rows), 'score': correct / len(rows) if rows else 0, 'development_mock': bool(form.get('development_mock')), 'responses': rows, 'completed_at': _now()}
    db.put_record('assessment_completion', f"{student_id}::{instance['kind']}", result)
    db.log_assessment(student_id=student_id, kind=instance['kind'], score=result['score'])
    instance.update({'completed_at': result['completed_at'], 'result': result})
    db.put_record('assessment_instance', instance_id, instance, overwrite=True)
    return student_view(result)

def activate_form(form):
    required = {'form_id', 'version', 'kind', 'items', 'status', 'human_reviewed'}
    if not required.issubset(form):
        raise ValueError(f'Form missing {sorted(required - set(form))}')
    if form['status'] != 'locked' or form['human_reviewed'] is not True:
        raise ValueError('Only locked human-reviewed forms may be activated')
    if not form['items']:
        raise ValueError('A pre-test form must contain reviewed items')
    for item in form['items']:
        needed = {'item_id', 'concept_id', 'concept_name', 'question', 'options', 'correct_index', 'explanation', 'human_reviews', 'review_summary'}
        if not needed.issubset(item):
            raise ValueError(f"Item {item.get('item_id', '?')} is missing required fields")
        review = item['review_summary']
        reviewers = {r.get('reviewer_id') for r in item['human_reviews'] if r.get('decision')}
        if review.get('decision') != 'accept' or len(reviewers) < 2:
            raise ValueError(f"Item {item['item_id']} lacks two-reviewer acceptance")
        if len(item['options']) not in (3, 4) or type(item['correct_index']) is not int or (not 0 <= item['correct_index'] < len(item['options'])):
            raise ValueError(f"Item {item['item_id']} has an invalid answer structure")
    get_db().put_record('assessment_form', form['form_id'], form, overwrite=True)
    get_db().put_record('assessment_active', _active_key(form['kind']), {'form_id': form['form_id']}, overwrite=True)

def activate_development_mock(items):
    """Activate generated items for local UI/pipeline testing only.

    This deliberately does not pretend that human review occurred. Both the
    form and every resulting completion carry development_mock=true.
    """
    if not items:
        raise ValueError('A mock pretest requires candidate items')
    prepared = []
    for source in items:
        item = dict(source)
        needed = {'item_id', 'concept_id', 'concept_name', 'question', 'options', 'correct_index', 'explanation'}
        if not needed.issubset(item):
            raise ValueError(f"Mock item {item.get('item_id', '?')} is missing required fields")
        if len(item['options']) not in (3, 4) or type(item['correct_index']) is not int or (not 0 <= item['correct_index'] < len(item['options'])):
            raise ValueError(f"Mock item {item['item_id']} has an invalid answer structure")
        item['human_reviews'] = []
        item['review_summary'] = {'independent_human_reviewers': 0, 'decision': 'development_mock', 'adjudicated': False}
        prepared.append(item)
    version = time.strftime('mock-%Y%m%d-%H%M%S', time.gmtime())
    form = {'form_id': f'entry-pretest-{version}', 'version': version, 'kind': ENTRY_KIND, 'status': 'locked', 'human_reviewed': False, 'development_mock': True, 'items': prepared}
    db = get_db()
    db.put_record('assessment_form', form['form_id'], form, overwrite=True)
    db.put_record('assessment_active', _active_key(ENTRY_KIND), {'form_id': form['form_id']}, overwrite=True)
    return {'form_id': form['form_id'], 'version': version, 'items': len(prepared), 'development_mock': True}
