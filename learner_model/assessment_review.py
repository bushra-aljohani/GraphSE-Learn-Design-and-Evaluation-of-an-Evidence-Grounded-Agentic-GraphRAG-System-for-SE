"""Human review store and agreement summary for generated assessment items."""
import time
from learner_model.db import get_db
from assessment.agreement import cohens_kappa, raw_agreement
REVIEWERS = ('reviewer_1', 'reviewer_2')
DECISIONS = ('accept', 'revise', 'reject')
CRITERIA = ('source_grounding', 'concept_alignment', 'single_best_answer', 'distractor_quality', 'clarity', 'answer_cues')

def _now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())

def submit(reviewer_id, item_id, decision, scores, note=''):
    if reviewer_id not in REVIEWERS:
        raise ValueError('Unknown reviewer')
    if decision not in DECISIONS:
        raise ValueError('Invalid decision')
    for c in CRITERIA:
        if type(scores.get(c)) is not int or not 1 <= scores[c] <= 5:
            raise ValueError(f'{c} requires a 1–5 score')
    row = {'reviewer_id': reviewer_id, 'item_id': item_id, 'decision': decision, 'scores': scores, 'note': note, 'ts': _now()}
    get_db().put_record('assessment_item_review', f'{item_id}::{reviewer_id}', row, overwrite=True)
    return row

def adjudicate(item_id, decision, note=''):
    if decision not in DECISIONS:
        raise ValueError('Invalid decision')
    row = {'item_id': item_id, 'decision': decision, 'note': note, 'adjudicated': True, 'ts': _now()}
    get_db().put_record('assessment_item_adjudication', item_id, row, overwrite=True)
    return row

def dashboard():
    db = get_db()
    items = db.list_records('test_item')
    reviews = {r['payload']['item_id'] + '::' + r['payload']['reviewer_id']: r['payload'] for r in db.list_records('assessment_item_review')}
    adjudications = {r['record_key']: r['payload'] for r in db.list_records('assessment_item_adjudication')}
    out = []
    for record in items:
        item_id = record['record_key']
        item = record['payload']
        human = {rid: reviews.get(item_id + '::' + rid) for rid in REVIEWERS}
        decisions = [r['decision'] for r in human.values() if r]
        final = adjudications.get(item_id)
        eligible = len(decisions) == 2 and ((final or {}).get('decision') == 'accept' or decisions[0] == decisions[1] == 'accept')
        out.append({'item_id': item_id, 'item': item, 'reviews': human, 'adjudication': final, 'eligible': eligible})
    bank_total = len(out)

    def quality(row):
        spans = [len(c.get('source_text_span', '')) for c in row['item'].get('citations', [])]
        return max(spans or [0]) + len(row['item'].get('support_quote', ''))
    shortlist = []
    for ka in ('KA03', 'KA04', 'KA05'):
        rows = [x for x in out if x['item'].get('ka_id') == ka]
        rows.sort(key=lambda x: (-quality(x), x['item_id']))
        chosen = rows[:6]
        chosen_ids = {x['item_id'] for x in chosen}
        chosen.extend((x for x in rows if x['item_id'] not in chosen_ids and any(x['reviews'].values())))
        shortlist.extend(chosen)
    shared = [x for x in shortlist if all(x['reviews'].values())]
    left = [x['reviews'][REVIEWERS[0]]['decision'] for x in shared]
    right = [x['reviews'][REVIEWERS[1]]['decision'] for x in shared]
    return {'items': shortlist, 'summary': {'total': len(shortlist), 'bank_total': bank_total, 'reviewed_by_both': len(shared), 'eligible': sum((x['eligible'] for x in shortlist)), 'raw_agreement': raw_agreement(left, right) if left else None, 'cohens_kappa': cohens_kappa(left, right) if left else None}}

def generate_candidate(ka_id, engine):
    from learner_model.policy import get_ka_concept_ids
    from learner_model.test_bank import start_item
    from agents.item_judge_agent import judge_item
    db = get_db()
    concepts = get_ka_concept_ids(ka_id)
    for concept in concepts:
        key = f"mcq-v1::{ka_id}::{concept['id']}"
        if db.get_record('test_item', key) is not None:
            continue
        start_item('__assessment_author__', ka_id, concept['id'], engine)
        item = db.get_record('test_item', key)
        item['item_id'] = key
        item['llm_judgment'] = judge_item(item, item.get('citations', []))
        db.put_record('test_item', key, item, overwrite=True)
        return {'item_id': key, 'concept_name': item['concept_name'], 'llm_decision': item['llm_judgment']['decision']}
    raise ValueError(f'No ungenerated concepts remain in {ka_id}')

def activate_accepted_form():
    from learner_model.assessment_forms import activate_form
    board = dashboard()
    eligible = [x for x in board['items'] if x['eligible']]
    by_ka = {ka: [x for x in eligible if x['item'].get('ka_id') == ka] for ka in ('KA03', 'KA04', 'KA05')}
    if any((len(rows) < 2 for rows in by_ka.values())):
        raise ValueError('Need at least two accepted items from each knowledge area')
    per_ka = min(3, min((len(rows) for rows in by_ka.values())))
    selected = sum((rows[:per_ka] for rows in by_ka.values()), [])
    items = []
    for row in selected:
        item = dict(row['item'])
        item['item_id'] = row['item_id']
        item['human_reviews'] = [row['reviews'][r] for r in REVIEWERS if row['reviews'][r]]
        final = (row['adjudication'] or {}).get('decision') or 'accept'
        item['review_summary'] = {'independent_human_reviewers': len(item['human_reviews']), 'decision': final, 'adjudicated': bool(row['adjudication'])}
        items.append(item)
    version = time.strftime('%Y%m%d-%H%M%S', time.gmtime())
    form = {'form_id': f'entry-pretest-{version}', 'version': version, 'kind': 'entry_pretest', 'status': 'locked', 'human_reviewed': True, 'items': items}
    activate_form(form)
    return {'form_id': form['form_id'], 'version': version, 'items': len(items)}
