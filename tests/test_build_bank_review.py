"""Step 4 review files (offline): reserved items in full, the fixed practice sample, the export."""
import csv
import hashlib
import json
import pytest
from scripts import build_bank_review as rev

def _item(cid, name, slot, use, n=0, reserved=False):
    return {'item_id': f'bank-generation-v1::{cid}::{slot}', 'concept_id': cid, 'concept_name': name, 'ka_ids': ['KA03'], 'intended_use': use, 'slot': slot, 'role': 'spare' if 'spare' in slot else 'primary', 'reserved': reserved, 'question': f'{name} {slot} {n}?', 'options': ['Key', 'D1', 'D2', 'D3'], 'correct_index': 0, 'explanation': 'Because.', 'support_ref': 0, 'support_quote': 'Quote.', 'evidence': [{'ref': 0, 'page': 3, 'section': 'KA03 > 1.1', 'text': 'Quote.'}], 'generator_label': 'mcq-evidence-author-v1-ref-t07', 'auto_checks_passed': True}

@pytest.fixture
def run(tmp_path):
    items = [_item('c1', 'Coupling', s, s.split('-')[0], reserved=True) for s in ('post-spare', 'pre', 'pre-spare', 'post')]
    items += [_item(f'p{n}', f'Concept {n}', f'practice-{k}', 'practice', n) for n in range(30) for k in (1, 2, 3)]
    run_dir = tmp_path / 'bank-x'
    run_dir.mkdir()
    (run_dir / 'candidates.jsonl').write_text('\n'.join((json.dumps(i) for i in items)), encoding='utf-8')
    (run_dir / 'summary.json').write_text(json.dumps({'planned': 94, 'accepted': 94}), encoding='utf-8')
    prepost = tmp_path / 'prepost.json'
    prepost.write_text(json.dumps({'concepts': {'KA03': [{'concept_id': 'c1', 'name': 'Coupling'}]}}), encoding='utf-8')
    rule = tmp_path / 'rule.md'
    rule.write_text('rule', encoding='utf-8')
    return (tmp_path, prepost, rule, items)

def _rows(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))

def test_review_files_follow_the_release_rule(run):
    root, prepost, rule, items = run
    manifest = rev.build('bank-x', out_root=root, prepost_file=prepost, rule_file=rule)
    review = root / 'bank-x/review'
    pp = _rows(review / 'prepost_review.csv')
    assert [r['slot'] for r in pp] == ['pre', 'post', 'pre-spare', 'post-spare']
    assert pp[0]['decision (approve/reject)'] == ''
    sample = _rows(review / 'practice_sample.csv')
    expected = sorted((i for i in items if i['intended_use'] == 'practice'), key=lambda i: hashlib.sha256(f"bank-release-practice-v1:{i['item_id']}".encode()).hexdigest())[:50]
    assert [r['item_id'] for r in sample] == [i['item_id'] for i in expected] == manifest['practice_sample']['item_ids']
    assert not {r['item_id'] for r in sample} & {r['item_id'] for r in pp}
    assert len(_rows(review / 'bank_export.csv')) == len(items)
    for r in pp + sample:
        assert r[f"option_{r['key']}"] == 'Key'
    keys = {r['key'] for r in sample}
    assert len(keys) > 1
    assert manifest['counts'] == {'accepted': 94, 'reserved': 4, 'reserved_primary': 2, 'reserved_spare': 2, 'practice_passed': 90}
    assert manifest['rule_sha256'] == hashlib.sha256(b'rule').hexdigest()

def test_refuses_an_unfinished_run(run):
    root, prepost, rule, _ = run
    (root / 'bank-x/summary.json').write_text(json.dumps({'spent_usd': 0.1, 'max_usd': 10}), encoding='utf-8')
    with pytest.raises(SystemExit, match='has not finished'):
        rev.build('bank-x', out_root=root, prepost_file=prepost, rule_file=rule)

def test_stopped_run_builds_only_when_allowed_and_drops_incomplete_concepts(run):
    root, prepost, rule, items = run
    (root / 'bank-x/summary.json').write_text(json.dumps({'spent_usd': 1.8, 'max_usd': 10}), encoding='utf-8')
    approved = {'KA03': [{'concept_id': 'c1', 'name': 'Coupling'}, {'concept_id': 'c2', 'name': 'Cohesion'}], 'KA05': [{'concept_id': 'c3', 'name': 'Fault'}]}
    prepost.write_text(json.dumps({'concepts': approved}), encoding='utf-8')
    extra = [_item('c2', 'Cohesion', 'pre', 'pre', reserved=True)]
    with (root / 'bank-x/candidates.jsonl').open('a', encoding='utf-8') as f:
        f.write('\n' + '\n'.join((json.dumps(i) for i in extra)))
    manifest = rev.build('bank-x', out_root=root, prepost_file=prepost, rule_file=rule, allow_stopped=True)
    assert manifest['run_finished'] is False and manifest['prepost_concepts_on_forms'] == 1
    assert manifest['prepost_concepts_dropped'] == [{'concept_id': 'c2', 'name': 'Cohesion', 'ka': 'KA03', 'reason': 'missing a pre or post item', 'withheld_reserved_items': ['pre']}, {'concept_id': 'c3', 'name': 'Fault', 'ka': 'KA05', 'reason': 'not reached by the run', 'withheld_reserved_items': []}]
    pp = _rows(root / 'bank-x/review/prepost_review.csv')
    assert {r['concept'] for r in pp} == {'Coupling'}

def test_extra_run_adds_reserved_items_and_review_column_follows_the_rule(run):
    root, prepost, rule, _ = run
    approved = {'KA03': [{'concept_id': 'c1', 'name': 'Coupling'}], 'KA05': [{'concept_id': 'c5', 'name': 'oracle'}]}
    prepost.write_text(json.dumps({'concepts': approved}), encoding='utf-8')
    extra = root / 'bank-ka05'
    extra.mkdir()
    rows = [_item('c5', 'oracle', s, s.split('-')[0], reserved=True) for s in ('pre', 'pre-spare', 'post-spare')]
    (extra / 'candidates.jsonl').write_text('\n'.join((json.dumps(r) for r in rows)), encoding='utf-8')
    (extra / 'summary.json').write_text(json.dumps({'planned': 4, 'accepted': 3}), encoding='utf-8')
    manifest = rev.build('bank-x', out_root=root, prepost_file=prepost, rule_file=rule, extra_runs=('bank-ka05',))
    pp = {(r['concept'], r['slot']): r['review'] for r in _rows(root / 'bank-x/review/prepost_review.csv')}
    assert pp['Coupling', 'pre'] == pp['Coupling', 'post'] == pp['oracle', 'pre'] == 'review now'
    assert pp['Coupling', 'pre-spare'] == pp['oracle', 'pre-spare'] == 'review only if the primary is rejected'
    assert pp['oracle', 'post-spare'] == 'review now (fills a missing primary)'
    assert manifest['prepost_concepts_on_forms'] == 2 and manifest['extra_runs'][0]['items'] == 3
    assert manifest['review_counts'] == {'review now': 3, 'review now (fills a missing primary)': 1, 'review only if the primary is rejected': 3}
    (extra / 'candidates.jsonl').write_text(json.dumps(_item('c5', 'oracle', 'practice-1', 'practice')), encoding='utf-8')
    with pytest.raises(ValueError, match='non-reserved'):
        rev.build('bank-x', out_root=root, prepost_file=prepost, rule_file=rule, extra_runs=('bank-ka05',))
