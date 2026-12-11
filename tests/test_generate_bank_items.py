"""Step 3 bank generation runner, offline: a fake author stands in for the model, the trace store
and the student database are temporary. No network, no paid call."""
import json
import pytest
from learner_model.db import SQLiteDB
from scripts import generate_bank_items as gen
CITES = [{'node_id': 'c1', 'page': 3, 'section': 'KA03 > 1.1', 'source_text_span': 'Coupling measures interdependence.'}]

@pytest.fixture
def env(tmp_path, monkeypatch):
    from eval import cost_ledger
    monkeypatch.setattr(cost_ledger, 'DB_PATH', tmp_path / 'runs.db')
    monkeypatch.setattr(cost_ledger, 'CSV_PATH', tmp_path / 'cost_ledger.csv')
    db = SQLiteDB(tmp_path / 'students.db')
    yield db
    db.conn.close()

def _item(q):
    return {'question': q, 'options': ['Coupling', 'Cohesion', 'Latency', 'Throughput'], 'correct_index': 0, 'explanation': 'Coupling measures interdependence.', 'support_ref': 0, 'support_quote': 'Coupling measures interdependence.'}

def _author(questions):
    """Returns the queued questions in order; a None entry simulates a validator rejection."""
    queue = list(questions)

    def author(name, citations):
        q = queue.pop(0)
        if q is None:
            raise ValueError('MCQ needs 3-4 options')
        return _item(q)
    return author
CONCEPTS = [{'concept_id': 'c1', 'name': 'Coupling', 'ka_ids': ['KA03']}, {'concept_id': 'c2', 'name': 'Cohesion', 'ka_ids': ['KA03', 'KA04']}]

def test_plan_has_three_practice_items_everywhere_and_reserved_prepost_for_approved_concepts():
    plan = gen.plan_items(CONCEPTS, prepost_ids={'c2'})
    by = {}
    for p in plan:
        by.setdefault(p['concept_id'], []).append(p['slot'])
    assert by == {'c1': ['practice-1', 'practice-2', 'practice-3'], 'c2': ['pre', 'post', 'pre-spare', 'post-spare', 'practice-1', 'practice-2', 'practice-3']}
    pre_spare = next((p for p in plan if p['slot'] == 'pre-spare'))
    assert pre_spare['intended_use'] == 'pre' and pre_spare['role'] == 'spare' and pre_spare['reserved']
    assert not any((p['reserved'] for p in plan if p['intended_use'] == 'practice'))
    assert {p['attempts_allowed'] for p in plan if p['reserved']} == {5}
    assert {p['attempts_allowed'] for p in plan if not p['reserved']} == {3}

def test_reserved_items_get_five_attempts_practice_three(env, tmp_path):
    plan = gen.plan_items(CONCEPTS[1:], prepost_ids={'c2'})[:1]
    assert plan[0]['slot'] == 'pre'
    author = _author([None, None, None, None, 'Fifth attempt question?'])
    result = gen.generate(plan, run_dir=tmp_path / 'run', max_usd=1.0, db=env, citations_for=lambda c: CITES, author=author, cost_of=lambda t: 0.001, worst_item_usd=0.003)
    assert result['accepted'] == 1
    row = json.loads((tmp_path / 'run/candidates.jsonl').read_text(encoding='utf-8'))
    assert row['attempts'] == 5 and len(row['rejections']) == 4

def test_generation_checks_duplicates_overlap_and_failures(env, tmp_path):
    from learner_model.question_registry import reserve
    env.put_record('test_item', 'mcq-v1::KA03::c1', {'question': 'Existing bank question?'})
    reserve(env, 'A teaching question?', 'formative')
    plan = gen.plan_items(CONCEPTS[:1], prepost_ids=set())
    author = _author(['What does coupling measure?', 'What does coupling measure?', 'Existing bank question?', 'A teaching question?', None, 'Which describes coupling?'])
    result = gen.generate(plan, run_dir=tmp_path / 'run', max_usd=1.0, db=env, citations_for=lambda c: CITES, author=author, cost_of=lambda t: 0.002, worst_item_usd=0.01)
    assert (result['accepted'], result['failed'], result['stopped']) == (2, 1, None)
    rows = [json.loads(l) for l in (tmp_path / 'run/candidates.jsonl').read_text(encoding='utf-8').splitlines()]
    assert [r['slot'] for r in rows] == ['practice-1', 'practice-3']
    first = rows[0]
    assert first['generator_label'] == 'mcq-evidence-author-v1-ref' and first['auto_checks_passed'] is True
    assert first['prompt_version'] == 'mcq-evidence-author-v1' and first['status'] == 'pending_review'
    assert first['evidence'][0]['text'] == CITES[0]['source_text_span'] and len(first['content_sha256']) == 64
    assert rows[1]['rejections'] == ['validator: MCQ needs 3-4 options']
    failed = json.loads((tmp_path / 'run/failures.jsonl').read_text(encoding='utf-8'))
    assert failed['slot'] == 'practice-2' and failed['rejections'] == ['duplicate question within the concept or against the bank', 'duplicate question within the concept or against the bank', 'overlaps a teaching (formative) question']
    assert result['spent_usd'] == pytest.approx(0.006)

def test_hard_budget_stop_and_resume(env, tmp_path):
    plan = gen.plan_items(CONCEPTS, prepost_ids=set())
    questions = [f'Question {i}?' for i in range(10)]
    first = gen.generate(plan, run_dir=tmp_path / 'run', max_usd=0.025, db=env, citations_for=lambda c: CITES, author=_author(questions), cost_of=lambda t: None, worst_item_usd=0.01)
    assert first['stopped'] == 'budget' and first['accepted'] == 2
    second = gen.generate(plan, run_dir=tmp_path / 'run', max_usd=1.0, db=env, citations_for=lambda c: CITES, author=_author(questions[2:]), cost_of=lambda t: 0.001, worst_item_usd=0.01)
    assert second['skipped_done'] == 2 and second['accepted'] == 4 and (second['stopped'] is None)
    rows = [json.loads(l) for l in (tmp_path / 'run/candidates.jsonl').read_text(encoding='utf-8').splitlines()]
    assert len({r['item_id'] for r in rows}) == 6

def _with_key(q, key, others=('Cohesion', 'Latency', 'Throughput')):
    return {'question': q, 'options': [key, *others], 'correct_index': 0, 'explanation': 'e', 'support_ref': 0, 'support_quote': 'Coupling measures interdependence.'}

def test_near_duplicate_measure_flags_the_smoke_pairs_and_nothing_else():
    """Decision of 24 October: signature = content words of question + correct option; Jaccard >= 0.60."""
    assert gen.NEAR_DUPLICATE_THRESHOLD == 0.6
    sig = lambda q, k: gen.signature(q, k)
    coupling_1 = sig('Which of the following scenarios best illustrates high coupling in a software system?', 'A change in one module requires changes in several other modules.')
    coupling_2 = sig('Which of the following best describes a situation with high coupling in software design?', "Modules frequently rely on each other's internal data structures.")
    coupling_3 = sig('Which of the following scenarios best illustrates a high level of coupling in a software system?', 'A change in one module requires changes in several other modules.')
    defensive_1 = sig('Which of the following best exemplifies defensive programming in software development?', 'Implementing input validation to prevent invalid data from causing errors.')
    defensive_2 = sig('Which of the following best exemplifies the concept of defensive programming?', 'Implementing input validation to prevent invalid data from causing errors.')
    defensive_3 = sig('Which of the following best describes the primary goal of defensive programming?', '[PASSAGE:a0d1880fc483dd1a0449d596a5d9435b14bcf846604d7390a1aa6fcc5bb7c012].')
    assert gen.near_duplicate(coupling_3, [coupling_1]) is not None
    assert gen.near_duplicate(defensive_2, [defensive_1]) is not None
    assert gen.near_duplicate(coupling_2, [coupling_1]) is None
    assert gen.near_duplicate(defensive_3, [defensive_1, defensive_2]) is None

def test_near_duplicates_are_retried_and_shortfalls_reported(env, tmp_path):
    plan = gen.plan_items(CONCEPTS[:1], prepost_ids=set())
    same_key = 'A change in one module requires changes in several other modules.'
    queue = [_with_key('Which scenario best illustrates high coupling?', same_key), _with_key('Which scenario best illustrates a high level of coupling?', same_key), _with_key('What is a symptom of tight coupling between two classes?', 'Shared mutable state'), _with_key('Which scenario best illustrates high coupling between modules?', same_key), _with_key('Which scenario illustrates high coupling in modules?', same_key), _with_key('Which scenario shows high coupling among modules?', same_key)]
    author = lambda name, citations: queue.pop(0)
    result = gen.generate(plan, run_dir=tmp_path / 'run', max_usd=1.0, db=env, citations_for=lambda c: CITES, author=author, cost_of=lambda t: 0.001, worst_item_usd=0.01)
    assert (result['accepted'], result['failed'], result['concepts_with_shortfall']) == (2, 1, 1)
    failed = json.loads((tmp_path / 'run/failures.jsonl').read_text(encoding='utf-8'))
    assert all((r.startswith('near-duplicate of an earlier item of this concept') for r in failed['rejections']))
    shortfalls = json.loads((tmp_path / 'run/shortfalls.json').read_text(encoding='utf-8'))
    assert shortfalls['c1']['planned'] == {'practice': 3} and shortfalls['c1']['accepted'] == {'practice': 2}

def test_missing_form_reported_only_when_primary_and_spare_both_fail(env, tmp_path):
    plan = [p for p in gen.plan_items(CONCEPTS[1:], prepost_ids={'c2'}) if p['reserved']]
    queue = ['Pre question one?'] + [None] * 5 + ['A different spare question?'] + [None] * 5
    result = gen.generate(plan, run_dir=tmp_path / 'run', max_usd=1.0, db=env, citations_for=lambda c: CITES, author=_author(queue), cost_of=lambda t: 0.001, worst_item_usd=0.003)
    assert result['accepted'] == 2
    assert result['prepost_concepts_missing_a_form'] == {'c2': {'name': 'Cohesion', 'missing': ['post']}}

def test_temperature_override_is_process_local_labelled_and_leaves_the_frozen_file_alone(env, tmp_path):
    """Addendum 3: 0.7 for bank generation only, label -t07; the frozen settings come back afterwards."""
    from agents import mcq_agent
    frozen = mcq_agent.LEGACY_ITEM_CALL
    assert frozen.temperature == 0.2 and gen.generator_label() == gen.generator_label(0.2) == 'mcq-evidence-author-v1-ref'
    assert gen.generator_label(0.7) == 'mcq-evidence-author-v1-ref-t07'
    seen = []

    def author(name, citations):
        seen.append(mcq_agent.LEGACY_ITEM_CALL)
        return _item(f'Question {len(seen)}?')
    plan = gen.plan_items(CONCEPTS[:1], prepost_ids=set())[:1]
    result = gen.generate(plan, run_dir=tmp_path / 'run', max_usd=1.0, db=env, citations_for=lambda c: CITES, author=author, cost_of=lambda t: 0.001, worst_item_usd=0.01, temperature=0.7)
    call = seen[0]
    assert call.temperature == 0.7 and call.prompt == frozen.prompt and (call.model == frozen.model)
    assert call.validator_version == frozen.validator_version
    assert mcq_agent.LEGACY_ITEM_CALL is frozen
    row = json.loads((tmp_path / 'run/candidates.jsonl').read_text(encoding='utf-8'))
    assert row['generator_label'] == 'mcq-evidence-author-v1-ref-t07' and row['temperature'] == 0.7
    assert result['generator_label'] == 'mcq-evidence-author-v1-ref-t07' and result['temperature'] == 0.7
    gen.check_generator_frozen()

def test_summary_reports_rejections_by_kind_and_the_repeat_rate(env, tmp_path):
    plan = gen.plan_items(CONCEPTS[:1], prepost_ids=set())
    author = _author(['Q one?', 'Q one?', 'Q two?', None, 'Q three?'])
    result = gen.generate(plan, run_dir=tmp_path / 'run', max_usd=1.0, db=env, citations_for=lambda c: CITES, author=author, cost_of=lambda t: 0.001, worst_item_usd=0.01)
    assert result['attempts_total'] == 5
    assert result['rejections_by_kind'] == {'exact_repeat': 1, 'validator': 1}
    assert result['repeat_rate'] == 0.2

def test_reserved_only_plan_keeps_pre_post_and_spares_in_order():
    plan = gen.reserved_plan(gen.plan_items(CONCEPTS, prepost_ids={'c2'}))
    assert [(p['concept_id'], p['slot']) for p in plan] == [('c2', 'pre'), ('c2', 'post'), ('c2', 'pre-spare'), ('c2', 'post-spare')]
    assert {p['attempts_allowed'] for p in plan} == {5}
    with pytest.raises(SystemExit, match='no reserved items'):
        gen.reserved_plan(gen.plan_items(CONCEPTS[:1], prepost_ids=set()))
