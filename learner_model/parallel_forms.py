"""Parallel pre/post-test forms (ECD deployment step 5).

- **Forms.** The pre-test (kind ``entry_pretest``) and the post-test (kind ``exit_posttest``) are
  parallel forms: the same approved concepts in the same order, one item per concept. The pre item
  of a concept goes on the pre-test and its post item on the post-test, and the two never share an
  item. A spare fills a missing or rejected primary (docs/bank-release-rule.md, addendum 2).
- **Single approver.** These two kinds are activated with the researcher's single approval
  instead of the two-reviewer rule that ``assessment_forms.activate_form`` applies to other forms
  (researcher decision, 22 October 2026; recorded in docs/bank-release-rule.md). Every item must
  carry an explicit approval by the named approver.
- **Reserved.** On activation, the question stems of every reserved item (pre, post and spares,
  used or not) are registered in the ``assessment`` partition. ``learner_model.test_bank`` never
  serves an item whose stem is reserved there, so pre/post items never appear in Progress check
  or Quiz me.
- **Post-test window.** The post-test is available only while an admin has opened it.
"""
from __future__ import annotations
import time
from learner_model.db import get_db
ENTRY_KIND = 'entry_pretest'
EXIT_KIND = 'exit_posttest'
RESERVED_PARTITION = 'assessment'
WINDOW_NAMESPACE = 'assessment_window'
ACTIVATION_NAMESPACE = 'assessment_activation'
_ITEM_FIELDS = ('question', 'options', 'correct_index', 'explanation')

def _now() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())

def _pick(reviewed: dict, concept_id: str, use: str) -> dict | None:
    """The approved primary for this use, else the approved spare, else None."""
    for slot in (use, f'{use}-spare'):
        item = reviewed.get((concept_id, slot))
        if item and item.get('decision') == 'approve':
            return item
    return None

def build_forms(reviewed_items: list[dict], concepts: list[dict], *, version: str, approver: str) -> dict:
    """``reviewed_items``: pre/post candidates with ``concept_id``, ``slot`` (pre, pre-spare, post,
    post-spare), the item fields and the approver's ``decision`` (approve/reject).
    ``concepts``: the approved concepts in form order. Returns both forms and any concept missing
    a pre or post item (those concepts are left out of BOTH forms, so the forms stay parallel)."""
    reviewed = {(r['concept_id'], r['slot']): r for r in reviewed_items}
    pre_items, post_items, missing = ([], [], [])
    for c in concepts:
        pre, post = (_pick(reviewed, c['concept_id'], 'pre'), _pick(reviewed, c['concept_id'], 'post'))
        if pre is None or post is None:
            missing.append({'concept_id': c['concept_id'], 'name': c['name'], 'missing': [u for u, x in (('pre', pre), ('post', post)) if x is None]})
            continue
        if pre['question'] == post['question']:
            raise ValueError(f"Pre and post share an item for {c['concept_id']}")
        for item, target in ((pre, pre_items), (post, post_items)):
            target.append({'item_id': item['item_id'], 'concept_id': c['concept_id'], 'concept_name': c['name'], 'ka_id': item.get('ka_id') or (item.get('ka_ids') or [None])[0], **{k: item[k] for k in _ITEM_FIELDS}, 'slot': item['slot'], 'approved': True, 'approved_by': approver, 'generator_label': item.get('generator_label'), 'content_sha256': item.get('content_sha256')})
    base = {'version': version, 'status': 'locked', 'human_reviewed': True, 'approval_mode': 'single_approver', 'approval': {'approver': approver, 'rule': 'docs/bank-release-rule.md'}, 'parallel_forms': True}
    return {'pre': {**base, 'form_id': f'{ENTRY_KIND}-{version}', 'kind': ENTRY_KIND, 'items': pre_items}, 'post': {**base, 'form_id': f'{EXIT_KIND}-{version}', 'kind': EXIT_KIND, 'items': post_items}, 'missing': missing}

def reserve_items(db, items: list[dict]) -> None:
    """Register every reserved item's stem in the assessment partition (pre, post and spares)."""
    from learner_model.question_registry import stem_key
    for item in items:
        key = stem_key(item['question'])
        existing = db.get_record('question_partition', key)
        if existing and existing.get('partition') != RESERVED_PARTITION:
            raise ValueError(f"Item {item.get('item_id')} already appears as a {existing['partition']} question")
        db.put_record('question_partition', key, {'partition': RESERVED_PARTITION}, overwrite=True)

def is_reserved(db, question: str) -> bool:
    from learner_model.question_registry import stem_key
    record = db.get_record('question_partition', stem_key(question))
    return bool(record and record.get('partition') == RESERVED_PARTITION)

def activate_single_approver(form: dict, *, reserved_items: list[dict] | None=None) -> dict:
    """Activate a pre or post form approved by the single approver (fails closed)."""
    if form.get('kind') not in (ENTRY_KIND, EXIT_KIND):
        raise ValueError('Single-approver activation applies only to the pre-test and post-test forms')
    if form.get('status') != 'locked' or form.get('approval_mode') != 'single_approver':
        raise ValueError('The form must be locked and marked single_approver')
    approver = (form.get('approval') or {}).get('approver')
    if not approver:
        raise ValueError('The form names no approver')
    if not form.get('items'):
        raise ValueError('The form has no items')
    for item in form['items']:
        if item.get('approved') is not True or item.get('approved_by') != approver:
            raise ValueError(f"Item {item.get('item_id')} lacks the approver's explicit approval")
        if len(item['options']) not in (3, 4) or type(item['correct_index']) is not int or (not 0 <= item['correct_index'] < len(item['options'])):
            raise ValueError(f"Item {item.get('item_id')} has an invalid answer structure")
    db = get_db()
    reserve_items(db, list(form['items']) + list(reserved_items or []))
    form = {**form, 'human_reviewed': True, 'activated_at': _now()}
    db.put_record('assessment_form', form['form_id'], form, overwrite=True)
    db.put_record('assessment_active', f"active::{form['kind']}", {'form_id': form['form_id']}, overwrite=True)
    db.put_record(ACTIVATION_NAMESPACE, form['form_id'], {'form_id': form['form_id'], 'kind': form['kind'], 'approval_mode': 'single_approver', 'approver': approver, 'items': len(form['items']), 'activated_at': form['activated_at']}, overwrite=True)
    return {'form_id': form['form_id'], 'kind': form['kind'], 'items': len(form['items'])}

def window(kind: str=EXIT_KIND) -> dict:
    return get_db().get_record(WINDOW_NAMESPACE, kind) or {'kind': kind, 'open': False}

def set_window(open_: bool, *, admin: str, kind: str=EXIT_KIND) -> dict:
    record = {**window(kind), 'kind': kind, 'open': bool(open_), f"{('opened' if open_ else 'closed')}_by": admin, f"{('opened' if open_ else 'closed')}_at": _now()}
    get_db().put_record(WINDOW_NAMESPACE, kind, record, overwrite=True)
    return record
