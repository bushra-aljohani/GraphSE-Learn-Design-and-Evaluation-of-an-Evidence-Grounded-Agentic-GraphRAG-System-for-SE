"""Step 4 release and import (offline): decisions under the release rule, parallel forms, the
practice release, the record's hashes, and loading into a temporary SQLite bank. No model call."""
import csv
import json
import pytest
from learner_model import assessment_forms, parallel_forms, test_bank
from learner_model import db as db_module
from learner_model.db import SQLiteDB
from scripts import build_bank_review as rev
from scripts import import_bank_release as imp
from scripts import release_bank as rel
from scripts.generate_bank_items import _content_hash

def _item(cid, name, slot, n=0):
    use = slot.split('-')[0]
    item = {'item_id': f'bank-generation-v1::{cid}::{slot}', 'concept_id': cid, 'concept_name': name, 'ka_ids': ['KA03'], 'intended_use': use, 'slot': slot, 'role': 'spare' if 'spare' in slot else 'primary', 'reserved': use in ('pre', 'post'), 'question': f'{name} {slot} {n}?', 'options': ['Key', 'D1', 'D2', 'D3'], 'correct_index': 0, 'explanation': 'Because.', 'support_ref': 0, 'support_quote': 'Quote.', 'evidence': [{'ref': 0, 'page': 3, 'section': 'KA03 > 1.1', 'text': 'Quote.'}], 'generator_label': 'mcq-evidence-author-v1-ref-t07', 'temperature': 0.7, 'auto_checks_passed': True}
    return {**item, 'content_sha256': _content_hash(item)}

@pytest.fixture
def run(tmp_path):
    items = [_item('c1', 'Coupling', s) for s in ('pre', 'post', 'pre-spare', 'post-spare')]
    items += [_item('c2', 'Cohesion', s) for s in ('pre', 'post-spare')]
    items += [_item(f'p{n}', f'Concept {n}', f'practice-{k}', n) for n in range(25) for k in (1, 2, 3)]
    run_dir = tmp_path / 'bank-x'
    run_dir.mkdir()
    (run_dir / 'candidates.jsonl').write_text('\n'.join((json.dumps(i) for i in items)), encoding='utf-8')
    (run_dir / 'summary.json').write_text(json.dumps({'planned': 81}), encoding='utf-8')
    prepost = tmp_path / 'prepost.json'
    prepost.write_text(json.dumps({'concepts': {'KA03': [{'concept_id': 'c1', 'name': 'Coupling'}, {'concept_id': 'c2', 'name': 'Cohesion'}]}}), encoding='utf-8')
    rule = tmp_path / 'rule.md'
    rule.write_text('rule', encoding='utf-8')
    rev.build('bank-x', out_root=tmp_path, prepost_file=prepost, rule_file=rule)
    return (tmp_path, prepost, rule)

def _complete(root, name, fill):
    """Write a completed copy of a built review file; ``fill(row)`` sets the reviewer's cells."""
    src = root / 'bank-x/review' / name
    with src.open(encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        fill(r)
    out = root / name.replace('.csv', '_completed.csv')
    with out.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return out

def _prepost_fill(r):
    if r['review'] != rev.REVIEW_IF_REJECTED:
        r[rel.DECISION] = 'reject' if (r['concept'], r['slot']) == ('Coupling', 'pre') else 'approve'
        if r[rel.DECISION] == 'reject':
            r[rel.REASON] = 'Two defensible options.'
    elif (r['concept'], r['slot']) == ('Coupling', 'pre-spare'):
        r[rel.DECISION] = 'approve'

def _practice_fill(r):
    r[rel.SERIOUS] = 'no'
    if r['review_id'] == 'PS03':
        r[rel.OTHER] = 'Wording.'

def _release(root, prepost, rule, pp_fill=_prepost_fill, ps_fill=_practice_fill):
    pp = _complete(root, 'prepost_review.csv', pp_fill)
    ps = _complete(root, 'practice_sample.csv', ps_fill)
    return rel.release('bank-x', (), pp, ps, out_root=root, prepost_file=prepost, rule_file=rule)

def test_release_applies_the_rule(run):
    root, prepost, rule = run
    record = _release(root, prepost, rule)
    forms = record['prepost']['forms']
    assert [i['item_id'].split('::')[-1] for i in forms['pre']['items']] == ['pre-spare', 'pre']
    assert [i['item_id'].split('::')[-1] for i in forms['post']['items']] == ['post', 'post-spare']
    assert {(s['spare'], s['why']) for s in record['prepost']['substitutions']} == {('PP003', 'primary rejected'), ('PP006', 'primary not generated')}
    assert record['practice']['passed_automatic_checks'] == 75 and record['practice']['released'] == 74
    assert [w['review_id'] for w in record['practice']['withheld_other_problem']] == ['PS03']
    out = root / 'bank-x/release'
    pre = json.loads((out / 'entry_pretest-bank-v1-t07-r1.json').read_text(encoding='utf-8'))
    assert pre['approval_mode'] == 'single_approver' and all((i['approved_by'] == 'researcher' for i in pre['items']))
    assert len(imp._jsonl(out / 'reserved_items.jsonl')) == 6
    import hashlib
    assert all((hashlib.sha256((out / n).read_bytes()).hexdigest() == h for n, h in record['outputs'].items()))

def test_release_fails_closed(run):
    root, prepost, rule = run

    def serious(r):
        r[rel.SERIOUS] = 'yes' if r['review_id'] == 'PS01' else 'no'
    with pytest.raises(SystemExit, match='practice release stops'):
        _release(root, prepost, rule, ps_fill=serious)

    def undecided(r):
        _prepost_fill(r)
        if r['review_id'] == 'PP002':
            r[rel.DECISION] = ''
    with pytest.raises(ValueError, match='has no decision'):
        _release(root, prepost, rule, pp_fill=undecided)

    def spare_skipped(r):
        _prepost_fill(r)
        if r['slot'] == 'pre-spare':
            r[rel.DECISION] = ''
    with pytest.raises(ValueError, match='this spare needs a decision'):
        _release(root, prepost, rule, pp_fill=spare_skipped)

    def edited(r):
        _prepost_fill(r)
        if r['review_id'] == 'PP001':
            r['key'] = 'A' if r['key'] != 'A' else 'B'
    with pytest.raises(ValueError, match='item content changed'):
        _release(root, prepost, rule, pp_fill=edited)

@pytest.fixture
def db(tmp_path, monkeypatch):
    db = SQLiteDB(tmp_path / 'students.db')
    monkeypatch.setattr(db_module, '_db_singleton', db)
    for module in (assessment_forms, parallel_forms, test_bank):
        monkeypatch.setattr(module, 'get_db', lambda: db)
    yield db
    db.conn.close()

def test_import_loads_forms_first_then_practice_and_is_idempotent(run, db, monkeypatch):
    root, prepost, rule = run
    _release(root, prepost, rule)
    release = imp.load_release(root / 'bank-x/release')
    assert imp.import_release(release, db)['applied'] is False and db.get_record('test_item', release['practice'][0]['key']) is None
    report = imp.import_release(release, db, apply=True)
    assert report['practice_stored'] == 74 and report['concepts_indexed'] == 25 and (not report['practice_skipped'])
    assert assessment_forms.active_form('entry_pretest')['form_id'] == 'entry_pretest-bank-v1-t07-r1'
    assert assessment_forms.active_form('exit_posttest')['form_id'] == 'exit_posttest-bank-v1-t07-r1'
    assert all((parallel_forms.is_reserved(db, i['question']) for i in release['reserved']))
    stored = db.get_record('test_item', release['practice'][0]['key'])
    assert stored['source'] == 'bank_release' and stored['ka_id'] == 'KA03' and (stored['release_version'] == 'bank-v1-t07-r1')
    assert imp.import_release(release, db, apply=True)['practice_stored'] == 74
    db.put_record('test_item', release['practice'][1]['key'], {**stored, 'content_sha256': '0' * 64}, overwrite=True)
    with pytest.raises(ValueError, match='Different items already stored'):
        imp.import_release(release, db, apply=True)

def test_import_refuses_a_tampered_release(run):
    root, prepost, rule = run
    _release(root, prepost, rule)
    path = root / 'bank-x/release/released_practice.jsonl'
    path.write_text(path.read_text(encoding='utf-8').replace('Key', 'Changed key', 1), encoding='utf-8')
    with pytest.raises(ValueError, match='does not match release_record.json'):
        imp.load_release(root / 'bank-x/release')

def test_release_refuses_a_rule_changed_after_the_review(run):
    root, prepost, rule = run
    rule.write_text('rule, edited after the review', encoding='utf-8')
    with pytest.raises(ValueError, match='changed after the review files were built'):
        _release(root, prepost, rule)

def test_import_target_must_be_explicit_and_staging_must_name_its_project():
    env = {'DATABASE_URL': '', 'STUDENT_DB_PATH': '', 'SUPABASE_URL': '', 'SUPABASE_KEY': ''}
    with pytest.raises(SystemExit, match='needs STUDENT_DB_PATH'):
        imp.check_target('local', None, env)
    with pytest.raises(SystemExit, match='never taken from .env'):
        imp.check_target('staging', 'abcd', env)
    url = 'postgresql://graphse_app.abcdproj:[REDACTED_CONTACT]:6543/postgres'
    with pytest.raises(SystemExit, match='unset STUDENT_DB_PATH'):
        imp.check_target('staging', 'abcdproj', {**env, 'DATABASE_URL': url, 'STUDENT_DB_PATH': 'x.db'})
    with pytest.raises(SystemExit, match='must match'):
        imp.check_target('staging', 'otherproj', {**env, 'DATABASE_URL': url})
    target = imp.check_target('staging', 'abcdproj', {**env, 'DATABASE_URL': url})
    assert target == {'target': 'staging', 'host': 'aws-0-eu.pooler.supabase.com', 'port': 6543, 'user': 'graphse_app.abcdproj', 'database': 'postgres'} and 's3cret' not in str(target)
