"""Offline research-only tests. All provider calls are injected fixtures."""
import ast
import csv
from dataclasses import replace
import json
from pathlib import Path
import socket
import numpy as np
import pytest
from eval.retrieval_testset.core import Candidate, KAS, TYPES, digest, make_slots, name_leaks, sample_plan, validate_plan, known_gold, text_hash
from eval.retrieval_testset.sources import candidates_from_bundles, oos_name_collision, mcq_exclusions
from eval.retrieval_testset.providers import Journal, MODELS, TracedClient, Budget
from eval.retrieval_testset.generation import generate, export_stage_a_csv, replace_flagged
from eval.retrieval_testset.ranking import BM25, pool_union, engine_rankings
from eval.retrieval_testset.judging import parse_verdicts, majority, fleiss_kappa, judge_query
from eval.retrieval_testset.audit import export_audit, import_audit, select_audit, cohen_kappa, COLUMNS
from eval.retrieval_testset.metrics import metric_values, report, bootstrap, write_qrels, read_qrels
from eval.retrieval_testset.mock_run import fixtures, generator_provider, judge_provider, run_mock
from eval.retrieval_testset.dry_run import cost_report
from eval.retrieval_testset.stage_a import input_token_bound, stage_a_report
from eval.retrieval_testset.v11 import amend_plan, graph_names, source_reasons, query_reasons, leak_terms, approve_ka04_structural_shortfall
from eval.retrieval_testset.v12 import amend_plan as amend_v12_plan, leak_reasons as v12_leak_reasons, t3_form_ok, violation_details, retry_instruction, RETRY_PROMPT_VERSION
from eval.retrieval_testset.v12_replay import FLAGGED_V1_IDS, replay_v1, replay_v11
from eval.retrieval_testset.v121 import approve_review_shortfall, sentence_aliases, longest_verbatim, content_overlap, replacement_violations, overlap_partition
from eval.retrieval_testset.workflow import freeze, run_split, seal_heldout, write_json, write_jsonl

@pytest.fixture(autouse=True)
def no_network(monkeypatch):

    def blocked(*args, **kwargs):
        raise AssertionError('Network use is forbidden in offline tests')
    monkeypatch.setattr(socket.socket, 'connect', blocked)
    monkeypatch.setattr(socket, 'create_connection', blocked)

@pytest.mark.parametrize('query,names,expected', [('What is COUPLING?', ['Coupling'], True), ('Explain model‑view‑controller', ['model-view-controller'], True), ('How does MVC work?', ['Model View Controller', 'MVC'], True), ('How is decoupling useful?', ['Coupling'], False), ('Explain ＣＯＵＰＬＩＮＧ', ['coupling'], True), ('What is cou\u200bpling?', ['coupling'], True)])
def test_name_leak(query, names, expected):
    assert bool(name_leaks(query, names)) is expected

def test_sampling_split_deterministic_and_approved_margins():
    c, _ = fixtures()
    a = sample_plan(c, 42)
    assert a == sample_plan(list(reversed(c)), 42)
    assert a != sample_plan(c, 43)
    validate_plan(a)
    assert len(a['slots']) == 54
    assert sum((s['split'] == 'development' for s in a['slots'])) == 18
    table = a['allocation_table']
    extras = [r for r in table if r['type'] != 'OOS' and r['development'] == 2]
    assert len(extras) == 4 and {r['ka'] for r in extras} == set(KAS)
    for ka in KAS:
        for kind in TYPES:
            assert sum((s['ka'] == ka and s['type'] == kind for s in a['slots'])) == 4
    for ka in a['oos_kas']:
        assert next((r for r in table if r['ka'] == ka)) == dict(ka=ka, type='OOS', development=1, heldout=2)
    cid = c[0].concept_ids[0]
    b = sample_plan(c, excluded=[cid])
    assert all((cid not in v['concept_ids'] for v in b['candidates'].values()))
    a['seed'] += 1
    with pytest.raises(ValueError, match='integrity'):
        validate_plan(a)

def test_excludes_proposed_development_and_run_records(tmp_path):
    partition = tmp_path / 'assessment/ecd_research/partition'
    partition.mkdir(parents=True)
    (partition / 'p.json').write_text(json.dumps(dict(development_concepts_used=['a'], families=[dict(side='development', concepts=['b']), dict(side='heldout', concepts=['c'])])), encoding='utf-8')
    excluded, receipts = mcq_exclusions(tmp_path)
    assert excluded == {'a', 'b'} and receipts[0]['sha256']

def test_g2_single_sentence_t3_and_hashes():
    sentence = 'Alpha and Beta differ in the direction of their information dependency.'
    docs = {c: dict(name=c, aliases=[]) for c in ('Alpha', 'Beta')}
    bundles = [dict(concept_id=c, ka_id='KA03', outcome='passage', bundle_sha256=c, source_snapshot={}, sentences=[dict(id='E1', text=sentence, source_chunk_id='chunk', section='section', pdf_page_start=86, pdf_page_end=86)]) for c in docs]
    candidates = candidates_from_bundles(bundles, docs)
    pair = next((c for c in candidates if len(c.concept_ids) == 2))
    pair.validate()
    assert pair.sentence == sentence and len(pair.sources) == 2
    assert all((s['sentence_sha256'] == text_hash(sentence) for s in pair.sources))
    assert oos_name_collision(['ALPHA'], docs)
    assert not oos_name_collision(['Other topic'], docs)
    broken = replace(pair, sentence='Different evidence.')
    with pytest.raises(ValueError, match='hash'):
        broken.validate()

def test_generation_retries_twice_then_resamples_and_traces(tmp_path):
    candidates, _ = fixtures()
    plan = sample_plan(candidates)
    first = plan['slots'][0]
    target = plan['candidates'][first['candidate_queue'][0]]['names'][0]
    calls = []

    def provider(**kw):
        calls.append(kw)
        if len(calls) <= 3:
            return {'content': json.dumps({'query': f'Explain {target}?'})}
        return generator_provider(**kw)
    journal = Journal(tmp_path / 'trace.jsonl')
    queries = generate(plan, TracedClient(MODELS['generator'], provider, journal))
    assert len(queries) == 54 and len(calls) == 57
    assert queries[0]['source_id'] != first['candidate_queue'][0]
    assert sum((r['event'] == 'query_rejected' for r in journal.records())) == 3
    assert any((r['event'] == 'source_exhausted' for r in journal.records()))
    payload = json.loads(calls[0]['messages'][1]['content'])
    assert set(payload) == {'sentence', 'task'}
    assert len(known_gold(queries)) == 48
    assert all((len(v) == 2 for q, v in known_gold(queries).items() if '-T3-' in q))
    finished = [r for r in journal.records() if r['event'] == 'call_finished']
    assert all((r['cost_usd'] is None for r in finished))

def test_provider_failures_interrupts_and_disabled_paid_mode(tmp_path):
    j = Journal(tmp_path / 'trace.jsonl')

    def fail(**kw):
        raise RuntimeError('secret intentionally not logged')
    c = TracedClient(MODELS['qwen'], fail, j)
    with pytest.raises(RuntimeError):
        c.call([], purpose='test', parent_id='q', prompt_version='v1')
    assert 'secret' not in j.path.read_text(encoding='utf-8')
    assert not j.incomplete_calls()

    def interrupt(**kw):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        TracedClient(MODELS['qwen'], interrupt, j).call([], purpose='test', parent_id='q', prompt_version='v1')
    assert len(j.incomplete_calls()) == 1
    with pytest.raises(PermissionError):
        TracedClient(MODELS['qwen'], fail, j, mock=False)

def test_budget_caps_persist_and_unknown_price_blocks(tmp_path):
    j = Journal(tmp_path / 'budget.jsonl')
    caps = {'OpenAI': 0.01, 'DeepSeek': 0.01, 'OpenRouter': 0.01}
    b = Budget(j, caps)
    b.reserve(MODELS['qwen'], 1000, 100, 'one')
    with pytest.raises(ValueError, match='cap'):
        Budget(j, caps).reserve(MODELS['qwen'], 1000000, 1000, 'two')
    with pytest.raises(ValueError, match='Unknown tariff'):
        b.reserve(replace(MODELS['qwen'], input_per_million=None), 10, 10, 'three')
    assert sum(Budget(j).caps.values()) < 2

def test_staged_cost_caps_and_no_metadata_lookup():
    estimated = cost_report(MODELS['generator'])
    assert [s['stage'] for s in estimated['proposed_stages']] == ['A', 'B', 'C']
    assert estimated['proposed_stage_caps_total_usd'] == pytest.approx(1.55)
    assert all((sum(s['provider_caps_usd'].values()) == pytest.approx(s['cap_usd']) for s in estimated['proposed_stages']))
    assert estimated['openrouter_metadata_lookups'] == 0
    assert estimated['openrouter_metadata_lookup_cost_usd'] == 0

def test_pool_union_and_bm25_keeps_zero_score_results():
    runs = dict(hybrid=[('a', 1), ('b', 0.5)], embedding=[('b', 1), ('c', 0.5)], bm25=[('d', 0)])
    assert pool_union(runs) == ['a', 'b', 'c', 'd']
    assert pool_union(runs, top_k=1) == ['a', 'b', 'd']
    with pytest.raises(ValueError):
        pool_union({'hybrid': []})
    docs = {c: dict(name=c, text='unique ' + c, provenance_text='source ' + c) for c in ['a', 'b', 'c']}
    assert len(BM25(docs).rank('unseenword')) == 3

def test_engine_defaults_and_stage1_threshold():

    class Engine:
        node_ids = ['a', 'b']
        embedding_matrix = np.array([[1.0, 0.0], [0.0, 1.0]])

        def retrieve(self, query, **kwargs):
            assert kwargs == {}
            return {'stages': {'stage3_selection': {'selected_node_ids': ['a'], 'node_scores': {'a': {'score': 0.9}}}}}

        def _embed_query(self, query):
            return np.array([1.0, 0.0])

        def _stage1_entity_linking(self, sims, top_k, min_score):
            assert top_k == 2 and min_score == 0.4
            assert sims[0] == pytest.approx(1.0)
            return {'matched_concepts': [{'id': 'a', 'score': 1.0}]}
    docs = {c: dict(name=c, text=c, provenance_text='source ' + c) for c in ['a', 'b']}
    runs, _ = engine_rankings(Engine(), 'query', BM25(docs))
    assert runs['hybrid'] == [('a', 0.9)]

@pytest.mark.parametrize('raw', ['{}', '{"verdicts": []}', '{"verdicts": [{"concept_id": "a", "relevant": true}]}', '{"verdicts": [{"concept_id": "b", "relevant": 1}]}', '{"verdicts": [{"concept_id": "a", "relevant": 1}, {"concept_id": "a", "relevant": 0}]}', '```json\n{}\n```', '{"verdicts": [{"concept_id": "a", "relevant": "relevant"}]}'])
def test_batched_parser_rejects_partial_or_invalid(raw):
    with pytest.raises((ValueError, TypeError)):
        parse_verdicts(raw, ['a'])

def test_batched_judging_one_call_each_and_vote_math(tmp_path):
    docs = {c: dict(name=c, provenance_text='SWEBOK says ' + c) for c in ['a', 'b']}
    j = Journal(tmp_path / 'calls.jsonl')
    clients = [TracedClient(MODELS[k], judge_provider(i), j) for i, k in enumerate(['deepseek', 'qwen', 'llama'])]
    pairs = judge_query({'query_id': 'q', 'query': 'How does this work?'}, ['a', 'b'], docs, clients, 1)
    assert len(pairs) == 2 and sum((r['event'] == 'call_started' for r in j.records())) == 3
    assert majority([0, 1, 1]) == 1 and majority([0, 0, 1]) == 0
    assert fleiss_kappa([[0, 0, 0], [1, 1, 1]])['value'] == 1
    assert fleiss_kappa([[0, 0, 1], [1, 1, 0]])['value'] == pytest.approx(-1 / 3)
    assert fleiss_kappa([[1, 1, 1]])['value'] is None
    assert parse_verdicts('{"verdicts": [{"concept_id": "a", "relevant": 1}]}', ['a']) == {'a': 1}

def test_blind_audit_selection_and_split_only_override(tmp_path):
    panel = [dict(query_id=f'q{i}', concept_id='a', votes=[0, 1, 1] if i < 4 else [i % 2] * 3, label=1 if i < 4 else i % 2) for i in range(50)]
    selected = select_audit(panel, 91)
    assert selected == select_audit(list(reversed(panel)), 91)
    assert len(selected) == 34
    assert all((any((r['query_id'] == f'q{i}' for r in selected)) for i in range(4)))
    docs = {'a': dict(name='Alpha', provenance_text='SWEBOK source.')}
    queries = [dict(query_id=f'q{i}', query=f'Question {i}?') for i in range(50)]
    path = tmp_path / 'audit.csv'
    manifest = export_audit(path, panel, queries, docs, 91)
    with path.open(encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == COLUMNS
        rows = list(reader)
    assert all((r['relevant'] == '' and r['note'] == '' for r in rows))
    assert 'votes' not in path.read_text(encoding='utf-8')
    with path.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows([{**r, 'relevant': '0'} for r in rows])
    result = import_audit(path, manifest, panel)
    assert result['kappa']['n'] == 34
    assert all((p['label'] == 0 for p in result['panel'][:4]))
    assert result['panel'][5]['label'] == 1
    assert cohen_kappa([0, 1], [0, 1])['value'] == 1

def test_ranx_toy_qrels_and_empty_runs(tmp_path):
    gold = {'q1': {'a': 1}, 'q2': {'a': 1, 'b': 1}, 'q3': {'a': 1}}
    path = tmp_path / 'toy.qrels'
    write_qrels(path, gold)
    gold = read_qrels(path)
    runs = {'q1': [('x', 2), ('a', 1)], 'q2': [('a', 1)], 'q3': []}
    values = metric_values(gold, runs, ['mrr', 'recall@5', 'ndcg@10', 'precision@5'])
    assert values['mrr'] == {'q1': 0.5, 'q2': 1.0, 'q3': 0.0}
    assert values['recall@5']['q2'] == 0.5
    assert values['precision@5']['q1'] == 0.2
    assert values['ndcg@10']['q1'] == pytest.approx(1 / np.log2(3))
    with pytest.raises(ValueError, match='Missing run'):
        metric_values(gold, {'q1': []}, ['mrr'])

def test_metrics_grouping_bm25_na_bootstrap_and_missing_judgment():
    queries = [dict(query_id='q1', ka='KA03', type='T1', split='development', in_scope=True, concept_ids=['a']), dict(query_id='q2', ka='KA07', type='OOS', split='heldout', in_scope=False, concept_ids=['z'])]
    runs = {s: {'q1': [('a', 1)], 'q2': []} for s in ['hybrid', 'embedding', 'bm25']}
    panel = [dict(query_id='q1', concept_id='a', label=1)]
    result = report(queries, runs, panel, repetitions=100)
    na = [r for r in result['rows'] if r['system'] == 'bm25' and r['metric'] == 'correct_no_match_rate']
    assert all((r['mean'] is None and 'not applicable' in r['reason'] for r in na))
    zeros = [r for r in result['rows'] if r['metric'] == 'ndcg@10' and r['type'] == 'OOS']
    assert all((r['mean'] == 0.0 and r['n'] == 1 for r in zeros))
    assert result['zero_relevant_panel_queries'] == ['q2']
    assert bootstrap({'q1': 1.0}, queries, 1, 100) == bootstrap({'q1': 1.0}, queries, 1, 100)
    with pytest.raises(ValueError, match='Incomplete judgments'):
        report(queries, runs, [], repetitions=100)

def test_freeze_and_heldout_once_even_after_interrupt(tmp_path):
    candidates, docs = fixtures()
    plan = sample_plan(candidates)
    j = Journal(tmp_path / 'calls.jsonl')
    queries = generate(plan, TracedClient(MODELS['generator'], generator_provider, j))
    clients = [TracedClient(MODELS[k], judge_provider(i), j) for i, k in enumerate(['deepseek', 'qwen', 'llama'])]
    manifest = freeze(tmp_path, plan, queries, docs, {}, mock=True)

    def interrupted(query):
        raise KeyboardInterrupt
    with pytest.raises(ValueError, match='not sealed'):
        run_split(tmp_path, manifest, queries, docs, interrupted, clients, 'heldout', plan['seed'])
    write_json(tmp_path / 'development.runs.json', {})
    write_jsonl(tmp_path / 'development.panel.jsonl', [])
    Journal(tmp_path / 'development.jsonl').append('split_complete', split='development')
    seal_heldout(tmp_path, manifest)
    with pytest.raises(KeyboardInterrupt):
        run_split(tmp_path, manifest, queries, docs, interrupted, clients, 'heldout', plan['seed'])
    with pytest.raises(FileExistsError):
        run_split(tmp_path, manifest, queries, docs, interrupted, clients, 'heldout', plan['seed'])
    assert (tmp_path / 'heldout.started.json').exists()

def test_ka04_t3_shortfall_recorded_and_other_slots_continue(tmp_path):
    candidates, _ = fixtures()
    plan = sample_plan(candidates)
    short = next((s for s in plan['slots'] if s['ka'] == 'KA04' and s['type'] == 'T3'))
    short['candidate_queue'] = []
    plan['plan_sha256'] = digest({k: v for k, v in plan.items() if k != 'plan_sha256'})
    journal = Journal(tmp_path / 'shortfall.jsonl')
    queries = generate(plan, TracedClient(MODELS['generator'], generator_provider, journal))
    assert len(queries) == 53 and short['query_id'] not in {q['query_id'] for q in queries}
    assert any((q['ka'] == 'KA05' for q in queries))
    ending = journal.records()[-1]
    assert ending['event'] == 'generation_incomplete'
    assert ending['shortfalls'][0]['query_id'] == short['query_id']
    csv_path = tmp_path / 'review.csv'
    export_stage_a_csv(csv_path, queries)
    with csv_path.open(encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == ['query_id', 'KA', 'type', 'split', 'query', 'source sentence', 'keep', 'flag', 'reason']
        rows = list(reader)
        assert len(rows) == 53
        assert all((not r['keep'] and (not r['flag']) and (not r['reason']) for r in rows))
        assert all(('concept_ids' not in r for r in rows))
    with pytest.raises(ValueError, match='54'):
        freeze(tmp_path, plan, queries, {}, mock=True, config={})

def test_oos_subject_alias_collision_resamples(tmp_path):
    c, _ = fixtures()
    plan = sample_plan(c, pilot_names=['observable consequences'])
    j = Journal(tmp_path / 'calls.jsonl')
    with pytest.raises(ValueError, match='No valid source/query'):
        generate(plan, TracedClient(MODELS['generator'], generator_provider, j))
    rejected = [r for r in j.records() if r['event'] == 'query_rejected']
    assert rejected and all((r['reason'] == 'out_of_scope_subject_is_pilot_node_or_alias' for r in rejected))
    assert not any((r['event'] == 'query_accepted' and (not r['in_scope']) for r in j.records()))

def test_trace_retains_tokens_cost_and_prompt_hash(tmp_path):
    j = Journal(tmp_path / 'calls.jsonl')

    def provider(**kwargs):
        return dict(content='{"query": "test"}', usage=dict(prompt_tokens=25, completion_tokens=5), cost_usd=0.0001, model='resolved-model', id='response-id', provider='GMICloud')
    messages = [dict(role='user', content='Public SWEBOK evidence')]
    TracedClient(MODELS['qwen'], provider, j).call(messages, purpose='test', parent_id='q', prompt_version='v1')
    records = j.records()
    assert records[0]['prompt_sha256'] == digest(messages)
    assert records[1]['input_tokens'] == 25 and records[1]['output_tokens'] == 5
    assert records[1]['cost_usd'] == 0.0001 and records[1]['resolved_model'] == 'resolved-model'
    assert records[0]['settings']['extra_body']['provider'] == {'allow_fallbacks': False, 'max_price': {'prompt': 0.0875, 'completion': 0.35}, 'only': ['GMICloud']}
    assert records[1]['served_by_provider'] == 'GMICloud'

def test_deepseek_non_thinking_and_reasoning_hard_stop_on_first_response(tmp_path):
    j = Journal(tmp_path / 'deepseek.jsonl')
    calls = []

    def reasoning_response(**kwargs):
        calls.append(kwargs)
        return dict(content='{"verdicts": []}', usage={'prompt_tokens': 20, 'completion_tokens': 40, 'completion_tokens_details': {'reasoning_tokens': 17}}, cost_usd=0.0001)
    client = TracedClient(MODELS['deepseek'], reasoning_response, j)
    with pytest.raises(RuntimeError, match='reasoning despite disabled'):
        client.call([{'role': 'user', 'content': 'one query'}], purpose='judge', parent_id='q', prompt_version='v1')
    assert len(calls) == 1
    assert calls[0]['extra_body'] == {'thinking': {'type': 'disabled'}}
    assert j.records()[1]['reasoning_tokens'] == 17
    assert j.records()[-1]['event'] == 'reasoning_mode_violation'
    assert not j.incomplete_calls()

def test_deepseek_missing_reasoning_count_uses_b2_controls(tmp_path):

    def response_for(tokens):
        return lambda **kwargs: dict(content='{"verdicts": []}', usage=dict(prompt_tokens=20, completion_tokens=tokens), cost_usd=0.0001)
    accepted = Journal(tmp_path / 'accepted.jsonl')
    TracedClient(MODELS['deepseek'], response_for(236), accepted).call([{'role': 'user', 'content': 'one query'}], purpose='judge', parent_id='q', prompt_version='v1')
    verified = [r for r in accepted.records() if r['event'] == 'deepseek_nonthinking_verified']
    assert len(verified) == 1 and verified[0]['reasoning_tokens'] is None
    assert verified[0]['basis'] == 'disabled_no_content_at_most_1000_tokens'
    rejected = Journal(tmp_path / 'rejected.jsonl')
    with pytest.raises(RuntimeError, match='missing reasoning count'):
        TracedClient(MODELS['deepseek'], response_for(1001), rejected).call([{'role': 'user', 'content': 'one query'}], purpose='judge', parent_id='q', prompt_version='v1')
    assert rejected.records()[-1]['event'] == 'reasoning_mode_violation'

def test_kimi_pinned_provider_and_no_reasoning_content(tmp_path):
    journal = Journal(tmp_path / 'kimi.jsonl')

    def reasoning_response(**kwargs):
        assert kwargs['temperature'] == 0
        assert kwargs['response_format'] == {'type': 'json_object'}
        assert kwargs['extra_body']['provider'] == {'allow_fallbacks': False, 'max_price': {'prompt': 0.6, 'completion': 2.5}, 'only': ['Novita']}
        return dict(content='{"verdicts": []}', provider='Novita', reasoning_content='not allowed', usage=dict(prompt_tokens=20, completion_tokens=10))
    with pytest.raises(RuntimeError, match='Kimi returned reasoning content'):
        TracedClient(MODELS['kimi'], reasoning_response, journal).call([{'role': 'user', 'content': 'one query'}], purpose='judge', parent_id='q', prompt_version='v1')
    assert journal.records()[-1]['event'] == 'reasoning_mode_violation'

def test_openrouter_mismatch_or_missing_provider_stops(tmp_path):
    j = Journal(tmp_path / 'routing.jsonl')

    def wrong(**kwargs):
        return {'content': '{}', 'provider': 'DeepInfra'}
    with pytest.raises(RuntimeError, match='different provider'):
        TracedClient(MODELS['qwen'], wrong, j).call([], purpose='judge', parent_id='q', prompt_version='v1')
    assert j.records()[-1]['event'] == 'provider_mismatch'
    with pytest.raises(ValueError, match='omitted provider'):
        TracedClient(MODELS['qwen'], lambda **kw: {'content': '{}'}, j).call([], purpose='judge', parent_id='q', prompt_version='v1')
    assert j.records()[-2]['event'] == 'call_finished'
    assert j.records()[-2]['raw_output'] == '{}'

def test_complete_offline_fixture(tmp_path):
    result = run_mock(tmp_path / 'mock')
    assert result['queries'] == 54 and result['calls_started'] == 216
    assert result['panel_pairs'] > 0 and result['audit_rows'] >= 30
    assert result['mock'] is True
    assert (tmp_path / 'mock/stage_a_queries_for_review.csv').exists()
    assert (tmp_path / 'mock/stage_b_dev_audit.csv').exists()
    assert (tmp_path / 'mock/heldout.sealed.json').exists()

def test_stage_a_guard_reservation_and_blind_report(tmp_path):
    j = Journal(tmp_path / 'stage_a.jsonl')
    model = MODELS['generator']
    calls = []

    def fake(**kw):
        calls.append(kw)
        return dict(content='{"query": "What is the purpose?"}', usage=dict(prompt_tokens=30, completion_tokens=10), model=model.model_id, id='mock-openai-id')
    client = TracedClient(model, fake, j, mock=False, paid_stage_a=True, budget=Budget(j, {'OpenAI': 0.5}), input_bound=input_token_bound)
    raw, call_id = client.call([{'role': 'user', 'content': 'A source sentence.'}], purpose='query_generation', parent_id='q1', prompt_version='retrieval-query-v1', max_tokens=192)
    assert raw and call_id and (len(calls) == 1)
    assert j.records()[0]['event'] == 'budget_reserved'
    assert j.records()[-1]['cost_usd'] == pytest.approx(model.price(30, 10))
    with pytest.raises(PermissionError):
        client.call([], purpose='judge', parent_id='q1', prompt_version='v1', max_tokens=192)
    with pytest.raises(PermissionError):
        TracedClient(MODELS['deepseek'], fake, j, mock=False, paid_stage_a=True, budget=Budget(j, {'OpenAI': 0.5}), input_bound=input_token_bound)
    plan = sample_plan(fixtures()[0])
    report = stage_a_report(plan, j)
    assert report['generator_attempts'] == 1 and report['generated'] == 0
    assert report['unknown_cost_calls'] == 0 and report['actual_cost_usd'] is not None

def test_flag_replacement_next_seeded_source_once(tmp_path):
    plan = sample_plan(fixtures()[0])
    j = Journal(tmp_path / 'replacement.jsonl')
    client = TracedClient(MODELS['generator'], generator_provider, j)
    queries = generate(plan, client)
    used = {q['source_id'] for q in queries}
    choice = None
    for q in queries:
        slot = next((s for s in plan['slots'] if s['query_id'] == q['query_id']))
        tail = slot['candidate_queue'][slot['candidate_queue'].index(q['source_id']) + 1:]
        if any((s not in used for s in tail)):
            choice = (q, next((s for s in tail if s not in used)))
            break
    assert choice is not None
    old, next_source = choice
    updated = replace_flagged(plan, queries, old['query_id'], 'Not answerable', client)
    new = next((q for q in updated if q['query_id'] == old['query_id']))
    assert new['source_id'] == next_source
    assert (new['ka'], new['type'], new['split']) == (old['ka'], old['type'], old['split'])
    assert j.records()[-1]['event'] == 'replacement_accepted'
    with pytest.raises(ValueError, match='one replacement'):
        replace_flagged(plan, updated, old['query_id'], 'Flag again', client)

def test_v11_failing_v1_sources_and_leaks_are_fixtures():
    root = Path(__file__).resolve().parents[1]
    plan = json.loads((root / 'eval/retrieval_testset/artifacts/dry_run_verified/source_plan.json').read_text(encoding='utf-8'))
    cases = {q['query_id']: q for q in json.loads((root / 'eval/retrieval_testset/v1_failure_fixtures.json').read_text(encoding='utf-8'))}
    names = graph_names(plan, root / 'data/approved_for_neo4j.jsonl')
    for qid in ('Q-KA04-T1-1', 'Q-KA04-T1-4', 'Q-KA04-T4-1', 'Q-KA05-T1-1', 'Q-KA05-T1-4', 'Q-KA05-T4-3'):
        case = cases[qid]
        reasons = source_reasons(plan['candidates'][case['source_id']], names)
        assert any((r.startswith('gold_name_or_alias_absent:') for r in reasons)), qid
    assert 'anaphoric_start' in source_reasons(plan['candidates'][cases['Q-KA04-T4-2']['source_id']], names)
    assert 'no_supported_t3_contrast' in source_reasons(plan['candidates'][cases['Q-KA05-T3-3']['source_id']], names)
    for qid in ('Q-KA04-T2-3', 'Q-KA04-T4-3'):
        case = cases[qid]
        assert 'target_name_or_content_word_leak' in query_reasons(case['query'], plan['candidates'][case['source_id']], names, case['type'])
    assert leak_terms('How does an API-first strategy work?', ['API-first approach'])
    assert leak_terms('How do package managers help?', ['Package Managers'])
    assert leak_terms('How is prioritizing done?', ['prioritization'])
    assert not leak_terms('How does software testing work?', ['software', 'testing'])

def test_v11_source_filters_and_t3_query_contract():
    names = {'a': ['Alpha'], 'b': ['Beta']}
    base = {'concept_ids': ['a'], 'sentence': 'Alpha explains a full substantive technical idea with sufficient source words for review.'}
    assert not source_reasons(base, names)
    assert 'under_10_words' in source_reasons({**base, 'sentence': 'Alpha has a purpose.'}, names)
    assert 'anaphoric_start' in source_reasons({**base, 'sentence': 'In this approach, Alpha provides a substantive technical idea with many words.'}, names)
    assert 'cross_reference_only' in source_reasons({**base, 'sentence': 'See the Software Design KA03.'}, names)
    assert 'target_not_early_subject' in source_reasons({**base, 'sentence': 'Many methods provide a lengthy account of completely different technical details before Alpha is mentioned.'}, names)
    pair = {'concept_ids': ['a', 'b'], 'sentence': 'Alpha handles state, whereas Beta handles events in these distinct technical approaches.'}
    assert not source_reasons(pair, names)
    assert not source_reasons({'concept_ids': ['a', 'b'], 'sentence': 'Two types of technical methods are Alpha and Beta, each used for a distinct practical purpose.'}, names)
    assert 'no_supported_t3_contrast' in source_reasons({'concept_ids': ['a', 'b'], 'sentence': 'Alpha tools compute results using static or Beta methods across many software languages.'}, names)
    assert 't3_query_does_not_ask_difference_of_two' in query_reasons('What is one approach?', pair, names, 'T3')
    assert not query_reasons('How do the two described approaches differ?', pair, names, 'T3')

def test_v11_preflight_preserves_frozen_split_and_flags_unfillable(tmp_path):
    root = Path(__file__).resolve().parents[1]
    plan = json.loads((root / 'eval/retrieval_testset/artifacts/dry_run_verified/source_plan.json').read_text(encoding='utf-8'))
    revised, report = amend_plan(plan, root / 'data/approved_for_neo4j.jsonl')
    assert revised['seed'] == 20261018
    assert [(s['query_id'], s['ka'], s['type'], s['split']) for s in revised['slots']] == [(s['query_id'], s['ka'], s['type'], s['split']) for s in plan['slots']]
    assert all((s['candidate_queue'] == [c for c in old['candidate_queue'] if c in s['candidate_queue']] for s, old in zip(revised['slots'], plan['slots'])))
    assert {(r['KA'], r['type'], r['surviving_candidates']) for r in report['unfillable_cells']} == {('KA04', 'T3', 0)}
    assert next((r for r in report['cell_counts'] if r['KA'] == 'KA05' and r['type'] == 'T3'))['surviving_candidates'] == 10
    assert revised['generator_prompt_version'] == 'retrieval-query-v1.1'
    assert report['parent_plan_sha256'] == plan['plan_sha256']
    sample = [{'query_id': 'q', 'ka': 'KA03', 'type': 'T1', 'split': 'development', 'query': 'What is this?', 'source_sentence': 'Alpha has meaning.', 'concept_ids': ['a']}]
    path = tmp_path / 'gold-review.csv'
    export_stage_a_csv(path, sample, gold_names={'a': 'Alpha'})
    rows = list(csv.DictReader(path.open(encoding='utf-8', newline='')))
    assert rows[0]['gold concept name(s)'] == 'Alpha'
    assert rows[0]['keep'] == rows[0]['flag'] == rows[0]['reason'] == ''

def test_v11_source_gate_runs_before_any_model_call(tmp_path):
    root = Path(__file__).resolve().parents[1]
    plan = json.loads((root / 'eval/retrieval_testset/artifacts/dry_run_verified/source_plan.json').read_text(encoding='utf-8'))
    plan['generator_prompt_version'] = 'retrieval-query-v1.1'
    plan['v11_graph_names'] = graph_names(plan, root / 'data/approved_for_neo4j.jsonl')
    plan['plan_sha256'] = digest({k: v for k, v in plan.items() if k != 'plan_sha256'})
    j = Journal(tmp_path / 'precall.jsonl')
    with pytest.raises(ValueError, match='source gate failed before model call'):
        generate(plan, TracedClient(MODELS['generator'], generator_provider, j))
    assert not any((r['event'] == 'call_started' for r in j.records()))

def test_approved_50_slot_plan_and_stage_b_freeze_gate(tmp_path):
    root = Path(__file__).resolve().parents[1]
    pilot = json.loads((root / 'eval/retrieval_testset/artifacts/dry_run_verified/source_plan.json').read_text(encoding='utf-8'))
    preflight, _ = amend_plan(pilot, root / 'data/approved_for_neo4j.jsonl')
    plan = approve_ka04_structural_shortfall(preflight)
    assert len(plan['slots']) == 50
    assert sum((s['split'] == 'development' for s in plan['slots'])) == 17
    assert sum((s['split'] == 'heldout' for s in plan['slots'])) == 33
    assert sum((s['in_scope'] for s in plan['slots'])) == 44
    assert not any((s['ka'] == 'KA04' and s['type'] == 'T3' for s in plan['slots']))
    assert len(plan['structural_shortfall']['query_ids']) == 4
    validate_plan(plan)
    with pytest.raises(ValueError, match='Freeze requires all 50'):
        freeze(tmp_path, plan, [], {}, mock=True, config={})
    invalid = json.loads(json.dumps(plan))
    invalid['slots'].append(pilot['slots'][0])
    invalid['plan_sha256'] = digest({k: v for k, v in invalid.items() if k != 'plan_sha256'})
    with pytest.raises(ValueError, match='50 distinct fixed slots'):
        validate_plan(invalid)

def test_v11_generation_mock_completes_fifty_and_exports_gold_names(tmp_path):
    root = Path(__file__).resolve().parents[1]
    plan = json.loads((root / 'eval/retrieval_testset/artifacts/v11_approved_50/source_plan.json').read_text(encoding='utf-8'))
    validate_plan(plan)
    calls = []

    def fake(**kwargs):
        calls.append(kwargs)
        payload = json.loads(kwargs['messages'][1]['content'])
        number = len(calls)
        if 'two contrasted subjects' in payload['task']:
            query = f'How do the two described entities differ for case {number}?'
        else:
            query = f'What does the documented evidence show for case {number}?'
        result = {'query': query}
        if 'For this out-of-scope source' in kwargs['messages'][0]['content']:
            source = next((c for c in plan['candidates'].values() if c['sentence'] == payload['sentence'] and c['ka'] in plan['oos_kas'] and any((name_leaks(c['sentence'], [n]) for n in c['names']))))
            result['subject'] = next((n for n in source['names'] if name_leaks(source['sentence'], [n])))
        return {'content': json.dumps(result)}
    j = Journal(tmp_path / 'calls.jsonl')
    queries = generate(plan, TracedClient(MODELS['generator'], fake, j))
    assert len(queries) == 50 and len(calls) >= 50
    assert sum((q['split'] == 'development' for q in queries)) == 17
    assert sum((q['split'] == 'heldout' for q in queries)) == 33
    assert all((q['generator_prompt_version'] == 'retrieval-query-v1.1' for q in queries))
    path = tmp_path / 'v11_review.csv'
    export_stage_a_csv(path, queries, gold_names=plan['v11_gold_names'])
    rows = list(csv.DictReader(path.open(encoding='utf-8', newline='')))
    assert len(rows) == 50 and all((r['gold concept name(s)'] for r in rows))
    manifest = freeze(tmp_path / 'freeze', plan, queries, {}, config={}, mock=True)
    assert manifest['plan_sha256'] == plan['plan_sha256']

def test_v12_strict_majority_stems_exact_names_and_acronyms():
    assert not v12_leak_reasons('How are events handled?', ['Simple Event Processing'])
    assert 'name_stem_threshold_leak' in v12_leak_reasons('How are simple events handled?', ['Simple Event Processing'])
    assert 'name_stem_threshold_leak' in v12_leak_reasons('How does package management work?', ['Package Managers'])
    assert 'name_stem_threshold_leak' in v12_leak_reasons('What is online assessment?', ['Online Testing'])
    assert v12_leak_reasons('How does API-first work?', ['API-first approach'])
    assert not v12_leak_reasons('How does testing work?', ['Software Testing'])
    assert not v12_leak_reasons('What does ST mean?', ['Software Testing'])
    assert 'exact_name_or_alias_leak' in v12_leak_reasons('What is software testing?', ['Software Testing'])
    assert 'name_acronym_leak' in v12_leak_reasons('How does MVC work?', ['Model View Controller'])

@pytest.mark.parametrize('query', ['What distinguishes X from Y?', 'What is the distinction between X and Y?', 'How does X differ from Y?', 'What is the difference between X and Y?', 'Compare X and Y.', 'What is a comparison between X and Y?', 'Contrast X with Y.', 'X versus Y?', 'X vs Y?', 'How does X vary from Y?'])
def test_v12_t3_comparison_forms(query):
    assert t3_form_ok(query)

def test_v12_t3_noncomparison_rejected():
    assert not t3_form_ok('What is one approach?')

def test_v12_replay_all_saved_outputs_and_six_researcher_leaks():
    root = Path(__file__).resolve().parents[1]
    artifacts = root / 'eval/retrieval_testset/artifacts'
    plan = amend_v12_plan(json.loads((artifacts / 'v11_approved_50/source_plan.json').read_text(encoding='utf-8')))
    v11 = replay_v11(artifacts / 'stage_a_v11_50_live/stage_a_trace.jsonl', plan)
    v1 = replay_v1(artifacts / 'stage_a_20261018_live2/queries_internal.json', plan)
    assert len(v11) == 59 and sum((row['pass_query_gate'] for row in v11)) == 43
    assert len(v1) == 53 and sum((row['pass_query_gate'] for row in v1)) == 36
    flagged = {row['query_id']: row for row in v1 if row['query_id'] in FLAGGED_V1_IDS}
    assert set(flagged) == set(FLAGGED_V1_IDS)
    assert all((not row['pass_query_gate'] and row['reasons'] for row in flagged.values()))

def test_v12_records_every_shortfall_before_stopping(tmp_path):
    root = Path(__file__).resolve().parents[1]
    plan = amend_v12_plan(json.loads((root / 'eval/retrieval_testset/artifacts/v11_approved_50/source_plan.json').read_text(encoding='utf-8')))
    for slot in plan['slots']:
        slot['candidate_queue'] = []
    plan['plan_sha256'] = digest({k: v for k, v in plan.items() if k != 'plan_sha256'})
    validate_plan(plan)

    def forbidden(**_):
        raise AssertionError('No provider call is needed for empty source queues')
    journal = Journal(tmp_path / 'all_shortfalls.jsonl')
    assert generate(plan, TracedClient(MODELS['generator'], forbidden, journal)) == []
    rows = journal.records()
    shortfalls = [r for r in rows if r['event'] == 'query_shortfall']
    assert len(shortfalls) == 50
    assert shortfalls[-1]['query_id'] == plan['slots'][-1]['query_id']
    assert rows[-1]['event'] == 'generation_incomplete'

def test_v12_retry_prompt_names_rejected_query_rule_and_offending_words():
    candidate = {'concept_ids': ['c'], 'names': ['Domain-Specific Language']}
    reasons, offending = violation_details('What can a domain-specific notation express?', candidate, {'c': ['Domain-Specific Language']}, 'T1')
    prompt = retry_instruction('What can a domain-specific notation express?', reasons, offending)
    assert 'What can a domain-specific notation express?' in prompt
    assert 'name_stem_threshold_leak' in prompt
    assert 'domain' in prompt and 'specific' in prompt

def test_v12_identical_rejection_gets_one_uncounted_reask(tmp_path):
    root = Path(__file__).resolve().parents[1]
    plan = json.loads((root / 'eval/retrieval_testset/artifacts/v12_approved_50/source_plan.json').read_text(encoding='utf-8'))
    assert plan['plan_sha256'] == '6765e402499d4fc702120568d7b5e71249a1cfe967dc2ae6e722225abc1e8926'
    assert len(plan['slots']) == 50
    first = plan['slots'][0]
    first['candidate_queue'] = first['candidate_queue'][:1]
    for slot in plan['slots'][1:]:
        slot['candidate_queue'] = []
    plan['plan_sha256'] = digest({k: v for k, v in plan.items() if k != 'plan_sha256'})
    validate_plan(plan)
    outputs = ['What is software design?', 'What is software design?', 'What does this activity mean in a development project?']
    seen = []

    def fake(**kwargs):
        seen.append(kwargs)
        return {'content': json.dumps({'query': outputs[len(seen) - 1]})}
    journal = Journal(tmp_path / 'retries.jsonl')
    queries = generate(plan, TracedClient(MODELS['generator'], fake, journal))
    assert len(seen) == 3 and len(queries) == 1
    assert all((call['temperature'] == 0 for call in seen))
    assert queries[0]['query_id'] == first['query_id']
    assert queries[0]['generator_prompt_version'] == RETRY_PROMPT_VERSION
    assert [r['attempt'] for r in journal.records() if r['event'] == 'generation_attempt'][:3] == [0, 1, 1]
    rejected = [r for r in journal.records() if r['event'] == 'query_rejected']
    assert len(rejected) == 2 and rejected[1]['repeat_not_counted'] is True
    assert any((r['event'] == 'repeat_reask_allowed' for r in journal.records()))
    retry_payload = json.loads(seen[1]['messages'][1]['content'])
    assert retry_payload['retry_prompt_version'] == RETRY_PROMPT_VERSION
    assert 'What is software design?' in retry_payload['retry_instruction']
    assert 'exact_name_or_alias_leak' in retry_payload['retry_instruction']
    assert 'Software Design' in retry_payload['retry_instruction']

def test_v12_second_identical_repeat_exhausts_source(tmp_path):
    root = Path(__file__).resolve().parents[1]
    plan = json.loads((root / 'eval/retrieval_testset/artifacts/v12_approved_50/source_plan.json').read_text(encoding='utf-8'))
    plan['slots'][0]['candidate_queue'] = plan['slots'][0]['candidate_queue'][:1]
    for slot in plan['slots'][1:]:
        slot['candidate_queue'] = []
    plan['plan_sha256'] = digest({k: v for k, v in plan.items() if k != 'plan_sha256'})
    calls = []

    def repeated(**kwargs):
        calls.append(kwargs)
        return {'content': json.dumps({'query': 'What is software design?'})}
    journal = Journal(tmp_path / 'repeat_exhausted.jsonl')
    assert generate(plan, TracedClient(MODELS['generator'], repeated, journal)) == []
    rows = journal.records()
    assert len(calls) == 3
    assert sum((r['event'] == 'repeat_reask_allowed' for r in rows)) == 1
    assert sum((r['event'] == 'repeat_reask_exhausted' for r in rows)) == 1
    assert sum((r['event'] == 'query_shortfall' for r in rows)) == 50

def test_v12_full_fifty_slot_mock_and_gold_review_export(tmp_path):
    root = Path(__file__).resolve().parents[1]
    plan = json.loads((root / 'eval/retrieval_testset/artifacts/v12_approved_50/source_plan.json').read_text(encoding='utf-8'))
    validate_plan(plan)
    calls = []

    def fake(**kwargs):
        calls.append(kwargs)
        payload = json.loads(kwargs['messages'][1]['content'])
        number = len(calls)
        query = f'How do the two described entities differ for case {number}?' if 'two contrasted subjects' in payload['task'] else f'What does the cited passage establish for case {number}?'
        result = {'query': query}
        if 'For this out-of-scope source' in kwargs['messages'][0]['content']:
            source = next((c for c in plan['candidates'].values() if c['sentence'] == payload['sentence'] and c['ka'] in plan['oos_kas'] and any((name_leaks(c['sentence'], [n]) for n in c['names']))))
            result['subject'] = next((n for n in source['names'] if name_leaks(source['sentence'], [n])))
        return {'content': json.dumps(result)}
    journal = Journal(tmp_path / 'full_mock.jsonl')
    queries = generate(plan, TracedClient(MODELS['generator'], fake, journal))
    assert len(queries) == 50
    assert sum((q['split'] == 'development' for q in queries)) == 17
    assert sum((q['split'] == 'heldout' for q in queries)) == 33
    assert not any((r['event'] == 'query_shortfall' for r in journal.records()))
    path = tmp_path / 'review.csv'
    export_stage_a_csv(path, queries, gold_names=plan['v11_gold_names'])
    rows = list(csv.DictReader(path.open(encoding='utf-8', newline='')))
    assert len(rows) == 50 and all((r['gold concept name(s)'] for r in rows))

def test_v121_flagged_aliases_and_verbatim_copy_are_rejected():
    root = Path(__file__).resolve().parents[1]
    artifacts = root / 'eval/retrieval_testset/artifacts'
    plan = json.loads((artifacts / 'v12_approved_50/source_plan.json').read_text(encoding='utf-8'))
    queries = json.loads((artifacts / 'stage_a_v12_50_live_network/queries_internal.json').read_text(encoding='utf-8'))
    by_id = {q['query_id']: q for q in queries}
    for qid, expected_alias in (('Q-KA05-T1-4', 'Specialized heuristics'), ('Q-KA05-T2-4', 'domain testing techniques')):
        q = by_id[qid]
        candidate = plan['candidates'][q['source_id']]
        assert expected_alias in sentence_aliases(candidate['sentence'])
        reasons, offending, _ = replacement_violations(q['query'], candidate, plan['v11_graph_names'], q['type'])
        assert 'in_sentence_alias_leak' in reasons
        assert offending
    q = by_id['Q-KA05-T1-3']
    candidate = plan['candidates'][q['source_id']]
    reasons, offending, meta = replacement_violations(q['query'], candidate, plan['v11_graph_names'], q['type'])
    assert 'source_verbatim_5plus' in reasons
    assert meta['longest_verbatim_run'] == 6
    assert 'of software quality analysts and certifiers' in offending
    assert 'DSLs' in sentence_aliases('Domain-specific languages (DSLs) are used.')
    assert 'domain specific languages' in sentence_aliases('Domain-specific languages (DSLs) are used.')
    assert 'API' in sentence_aliases('An application programming interface (API) is used.')
    assert 'alternate term' in sentence_aliases('A method is also known as alternate term.')
    assert 'another phrase' in sentence_aliases('A method is sometimes called another phrase.')
    assert 'equivalent phrase' in sentence_aliases('A method, i.e., equivalent phrase, is used.')

def test_v121_overlap_and_review_shortfall_contract():
    root = Path(__file__).resolve().parents[1]
    artifacts = root / 'eval/retrieval_testset/artifacts'
    plan = approve_review_shortfall(json.loads((artifacts / 'v12_approved_50/source_plan.json').read_text(encoding='utf-8')))
    assert len(plan['slots']) == 49
    assert sum((s['split'] == 'development' for s in plan['slots'])) == 16
    assert sum((s['split'] == 'heldout' for s in plan['slots'])) == 33
    assert sum((s['ka'] == 'KA03' and s['type'] == 'T3' for s in plan['slots'])) == 3
    assert not any((s['query_id'] == 'Q-KA03-T3-2' for s in plan['slots']))
    assert longest_verbatim('A B C D E in a question', 'A B C D E in the source')[0] >= 5
    assert content_overlap('What is a graph relation?', 'A graph relation is represented.') == 1.0
    queries = json.loads((artifacts / 'stage_a_v12_50_live_network/queries_internal.json').read_text(encoding='utf-8'))
    rows, summary = overlap_partition([q for q in queries if q['query_id'] != 'Q-KA03-T3-2'])
    assert len(rows) == 49 and summary['low_count'] == 24 and (summary['high_count'] == 25)
    assert all((0 <= q['content_word_overlap'] <= 1 for q in rows))

def test_v121_five_replacements_and_freeze_mock(tmp_path):
    from eval.retrieval_testset.v121_replace import prepare, run, REPLACED_IDS
    root = Path(__file__).resolve().parents[1]
    artifacts = root / 'eval/retrieval_testset/artifacts'
    parent = artifacts / 'v12_approved_50/source_plan.json'
    original = artifacts / 'stage_a_v12_50_live_network/queries_internal.json'
    plan, queries, next_sources = prepare(parent, original)
    assert len(queries) == 49 and len(next_sources) == 5
    assert plan['plan_sha256'] == '4cf3650d48a781f2e791410c0d82887ab1e2ae5a7f93fc0c74925764ef5a3d8e'
    calls = []

    def fake(**kwargs):
        calls.append(kwargs)
        is_oos = 'For this out-of-scope source' in kwargs['messages'][0]['content']
        answer = {'query': f'What does the cited passage establish for case {len(calls)}?'}
        if is_oos:
            answer['subject'] = 'Legal Requirements'
        return {'content': json.dumps(answer)}
    output = tmp_path / 'v121_mock'
    report, freeze = run(root, parent, original, output, provider=fake, mock=True)
    assert report['status'] == 'complete' and len(report['replacements']) == 5
    assert report['calls_started'] == 5
    assert freeze['query_count'] == 49 and freeze['development_count'] == 16
    assert freeze['heldout_count'] == 33
    assert len(freeze['low_overlap_ids']) == 24
    assert len(freeze['high_overlap_ids']) == 25
    rows = list(csv.DictReader((output / 'freeze/queries_for_review.csv').open(encoding='utf-8')))
    assert len(rows) == 49 and sum((row['replaced'] == 'yes' for row in rows)) == 5
    assert {row['query_id'] for row in rows if row['replaced'] == 'yes'} == set(REPLACED_IDS)
    assert 'Q-KA03-T3-2' not in {row['query_id'] for row in rows}
    assert all((row['gold concept name(s)'] for row in rows))

def test_stage_b_paid_guards_and_smoke_require_explicit_zero_reasoning(tmp_path):
    from eval.retrieval_testset.stage_b import CAPS, input_bound, smoke_verified, costs
    journal = Journal(tmp_path / 'stage_b.jsonl')
    budget = Budget(journal, CAPS)

    def fake_for(name):

        def fake(**kwargs):
            assert kwargs['temperature'] == 0
            if name == 'deepseek':
                assert kwargs['extra_body'] == {'thinking': {'type': 'disabled'}}
            if name == 'kimi':
                assert kwargs['extra_body']['provider']['only'] == ['Novita']
                assert kwargs['extra_body']['provider']['allow_fallbacks'] is False
                assert kwargs['extra_body']['provider']['max_price'] == {'prompt': 0.6, 'completion': 2.5}
            return dict(content='{"verdicts": []}', model=MODELS[name].model_id, provider='Novita' if name == 'kimi' else 'DeepInfra' if name == 'llama' else None, usage=dict(prompt_tokens=20, completion_tokens=10, completion_tokens_details={'reasoning_tokens': 0}))
        return fake
    clients = [TracedClient(MODELS[name], fake_for(name), journal, mock=False, budget=budget, paid_stage_b=True, input_bound=input_bound) for name in ('deepseek', 'kimi', 'llama')]
    for client in clients:
        client.call([{'role': 'user', 'content': '{}'}], purpose='relevance_judgment', parent_id='Q-SMOKE', prompt_version='retrieval-relevance-v1', max_tokens=2048)
        journal.append('judge_valid', query_id='Q-SMOKE', call_id='last', votes={})
    for call_id in ('embedding-hybrid', 'embedding-stage1'):
        journal.append('call_started', call_id=call_id, parent_id='Q-SMOKE', provider='OpenAI')
        journal.append('call_finished', call_id=call_id, parent_id='Q-SMOKE', provider='OpenAI', cost_usd=1e-06, input_tokens=10, output_tokens=0)
    journal.append('query_complete', query_id='Q-SMOKE', pool_size=1)
    assert smoke_verified(journal, 'Q-SMOKE')['kimi_provider'] == 'Novita'
    assert costs(journal)['DeepSeek']['calls_finished'] == 1

    def variant(name, change):
        copy = Journal(tmp_path / (name + '.jsonl'))
        for original in journal.records():
            row = dict(original)
            change(row)
            with copy.path.open('a', encoding='utf-8') as handle:
                handle.write(json.dumps(row) + '\n')
        return copy

    def remove_reasoning_count(row):
        if row['event'] == 'call_finished' and row.get('provider') == 'DeepSeek':
            row.pop('reasoning_tokens', None)
    missing = variant('missing', remove_reasoning_count)
    assert smoke_verified(missing, 'Q-SMOKE')['deepseek_reasoning_tokens'] is None
    assert smoke_verified(missing, 'Q-SMOKE')['deepseek_reasoning_gate'] == 'missing_count_nonthinking_controls'

    def too_many_tokens(row):
        remove_reasoning_count(row)
        if row['event'] == 'call_finished' and row.get('provider') == 'DeepSeek':
            row['output_tokens'] = 1001
    with pytest.raises(ValueError, match='exceeds 1000'):
        smoke_verified(variant('too_many', too_many_tokens), 'Q-SMOKE')

    def thinking_enabled(row):
        remove_reasoning_count(row)
        if row['event'] == 'call_started' and row.get('provider') == 'DeepSeek':
            row['settings']['extra_body']['thinking']['type'] = 'enabled'
    with pytest.raises(ValueError, match='non-thinking request/content'):
        smoke_verified(variant('thinking_enabled', thinking_enabled), 'Q-SMOKE')

    def reasoning_content(row):
        remove_reasoning_count(row)
        if row['event'] == 'call_finished' and row.get('provider') == 'DeepSeek':
            row['reasoning_content_present'] = True
    with pytest.raises(ValueError, match='non-thinking request/content'):
        smoke_verified(variant('reasoning_content', reasoning_content), 'Q-SMOKE')

    def positive_reasoning(row):
        if row['event'] == 'call_finished' and row.get('provider') == 'DeepSeek':
            row['reasoning_tokens'] = 1
    with pytest.raises(ValueError, match='nonzero reasoning'):
        smoke_verified(variant('positive_reasoning', positive_reasoning), 'Q-SMOKE')
    missing_cost = Journal(tmp_path / 'missing_cost.jsonl')
    for row in journal.records():
        if row['event'] == 'call_finished' and row.get('provider') == 'OpenAI':
            row.pop('cost_usd', None)
        with missing_cost.path.open('a', encoding='utf-8') as handle:
            handle.write(json.dumps(row) + '\n')
    with pytest.raises(ValueError, match='complete embedding and judge cost records'):
        smoke_verified(missing_cost, 'Q-SMOKE')

def test_stage_b_embedding_response_without_id_is_traced(tmp_path):
    from types import SimpleNamespace
    from eval.retrieval_testset.stage_b import CAPS, MeteredEmbeddings
    response = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=12), data=[SimpleNamespace(embedding=[0.1, 0.2])], model='text-embedding-3-small')
    endpoint = SimpleNamespace(create=lambda **kwargs: response)
    journal = Journal(tmp_path / 'embedding.jsonl')
    metered = MeteredEmbeddings(SimpleNamespace(embeddings=endpoint), journal, Budget(journal, CAPS))
    metered.query_id = 'Q-SMOKE'
    assert metered.create(model='text-embedding-3-small', input=['sample query']) is response
    finished = [row for row in journal.records() if row['event'] == 'call_finished']
    assert len(finished) == 1
    assert finished[0]['response_id'] is None
    assert finished[0]['input_tokens'] == 12

def test_b3_q_ka03_t4_2_repairs_one_of_21_without_repeating_original_calls(tmp_path):
    from eval.retrieval_testset.judging import judge_query_b3, SYSTEM
    ids = [f'concept-{i:02d}' for i in range(21)]
    docs = {cid: dict(name=cid, provenance_text='SWEBOK evidence for ' + cid) for cid in ids}
    query = dict(query_id='Q-KA03-T4-2', query='How does this work?')
    journal = Journal(tmp_path / 'b3_recorded.jsonl')
    missing_id = []

    def original(name):

        def provider(**kwargs):
            payload = json.loads(kwargs['messages'][1]['content'])
            offered = [c['concept_id'] for c in payload['concepts']]
            if name == 'llama':
                missing_id.append(offered[-1])
                offered = offered[:-1]
            return dict(content=json.dumps({'verdicts': [dict(concept_id=cid, relevant=0) for cid in offered]}), provider='Novita' if name == 'kimi' else 'DeepInfra' if name == 'llama' else None, usage=dict(prompt_tokens=100, completion_tokens=100))
        return provider
    original_clients = [TracedClient(MODELS[name], original(name), journal) for name in ('deepseek', 'kimi', 'llama')]
    with pytest.raises(ValueError, match='Incomplete panel'):
        judge_query(query, ids, docs, original_clients, 20261018)
    prior = {}
    rows = journal.records()
    for start in [r for r in rows if r['event'] == 'call_started']:
        finished = next((r for r in rows if r['event'] == 'call_finished' and r['call_id'] == start['call_id']))
        prior[start['model_id']] = dict(call_id=start['call_id'], prompt_sha256=start['prompt_sha256'], prompt_version=start['prompt_version'], raw_output=finished['raw_output'])
    repair_calls = []

    def repair(**kwargs):
        repair_calls.append(kwargs)
        assert kwargs['messages'][0]['content'] == SYSTEM
        assert kwargs['temperature'] == 0
        assert kwargs['response_format'] == {'type': 'json_object'}
        payload = json.loads(kwargs['messages'][1]['content'])
        assert [c['concept_id'] for c in payload['concepts']] == missing_id
        return dict(content=json.dumps({'verdicts': [dict(concept_id=missing_id[0], relevant=1)]}), provider='DeepInfra', usage=dict(prompt_tokens=80, completion_tokens=25))

    def forbidden(**kwargs):
        raise AssertionError('Original valid judge call must not be repeated')
    clients = [TracedClient(MODELS[name], repair if name == 'llama' else forbidden, journal) for name in ('deepseek', 'kimi', 'llama')]
    panel, failed = judge_query_b3(query, ids, docs, clients, 20261018, prior_calls=prior)
    assert len(repair_calls) == 1 and failed == [] and (len(panel) == 21)
    assert all((len(p['votes']) == 3 and p['label'] in (0, 1) for p in panel))
    assert sum((r['event'] == 'judge_repair_started' for r in journal.records())) == 1
    assert sum((r['event'] == 'judge_repair_succeeded' for r in journal.records())) == 1

def test_b3_duplicate_unknown_and_failed_repair_two_judge_audit(tmp_path):
    from eval.retrieval_testset.judging import inspect_partial_verdicts, judge_query_b3
    partial = inspect_partial_verdicts(json.dumps({'verdicts': [{'concept_id': 'a', 'relevant': 0}, {'concept_id': 'a', 'relevant': 1}, {'concept_id': 'b', 'relevant': 1}, {'concept_id': 'alien', 'relevant': 0}]}), ['a', 'b'])
    assert partial['votes'] == {'b': 1} and partial['missing'] == ['a']
    assert set(partial['issues']) == {'missing', 'duplicate', 'unknown'}
    docs = {cid: dict(name=cid, provenance_text='SWEBOK evidence') for cid in ('a', 'b')}
    journal = Journal(tmp_path / 'failed_repair.jsonl')
    llama_calls = []

    def provider(name):

        def answer(**kwargs):
            offered = [c['concept_id'] for c in json.loads(kwargs['messages'][1]['content'])['concepts']]
            if name == 'llama':
                llama_calls.append(kwargs)
                if len(llama_calls) == 1:
                    offered = [cid for cid in offered if cid != 'b']
                else:
                    assert offered == ['b']
                    offered = ['a']
            labels = {'a': 0, 'b': 1} if name == 'deepseek' else {'a': 0, 'b': 0}
            return dict(content=json.dumps({'verdicts': [dict(concept_id=cid, relevant=labels[cid]) for cid in offered]}), provider='Novita' if name == 'kimi' else 'DeepInfra' if name == 'llama' else None, usage=dict(prompt_tokens=20, completion_tokens=10))
        return answer
    clients = [TracedClient(MODELS[name], provider(name), journal) for name in ('deepseek', 'kimi', 'llama')]
    panel, failed = judge_query_b3(dict(query_id='q', query='Question?'), ['a', 'b'], docs, clients, 1)
    assert len(llama_calls) == 2 and failed == [MODELS['llama'].model_id]
    by_id = {p['concept_id']: p for p in panel}
    assert by_id['a']['votes'] == [0, 0, None] and by_id['a']['label'] == 0
    assert by_id['b']['votes'] == [1, 0, None] and by_id['b']['label'] is None
    assert [p['concept_id'] for p in select_audit(panel, 1)] == ['b']
    audit = tmp_path / 'audit.csv'
    export_audit(audit, panel, [dict(query_id='q', query='Question?')], docs, 1)
    assert 'votes' not in audit.read_text(encoding='utf-8')
    assert journal.records()[-1]['event'] == 'judge_unresolved'

def test_b3_stops_after_fourth_query_with_failed_judge(tmp_path):
    from eval.retrieval_testset.stage_b import record_panel
    journal = Journal(tmp_path / 'failed_queries.jsonl')
    for qid in ('q1', 'q2', 'q3'):
        journal.append('query_judge_failed', query_id=qid, failed_models=['llama'])
    query = dict(query_id='q4')
    panel = [dict(query_id='q4', concept_id='a', votes=[0, 1, None], label=None)]
    with pytest.raises(RuntimeError, match='More than three queries'):
        record_panel(query, ['a'], panel, ['llama'], journal)
    assert journal.records()[-1]['event'] == 'b3_failed_query_limit_exceeded'

def test_b3_network_retry_of_recorded_no_response_call(tmp_path, monkeypatch):
    from eval.retrieval_testset import providers
    journal = Journal(tmp_path / 'network_retry.jsonl')
    delays = []
    monkeypatch.setattr(providers.time, 'sleep', delays.append)
    requests = []

    def endpoint(**kwargs):
        requests.append(kwargs)
        if len(requests) < 3:
            raise ConnectionError('no response')
        return dict(content='{"verdicts": []}', provider='DeepInfra', usage=dict(prompt_tokens=10, completion_tokens=10))
    client = TracedClient(MODELS['llama'], endpoint, journal)
    messages = [{'role': 'system', 'content': 'fixed rubric'}]
    raw, _ = client.call(messages, purpose='relevance_judgment', parent_id='q', prompt_version='repair', retry_previous_call_id='previous-failed-call')
    assert raw == '{"verdicts": []}'
    assert delays == [5, 20, 60]
    assert len(requests) == 3
    assert all((request == requests[0] for request in requests))
    retries = [r for r in journal.records() if r['event'] == 'network_retry']
    assert [r['retry_number'] for r in retries] == [1, 2, 3]
    assert [r['previous_call_id'] for r in retries][0] == 'previous-failed-call'
    assert all((r['cost_usd'] is None for r in journal.records() if r['event'] == 'call_failed'))

def test_b3_network_retry_stops_on_error_with_response(tmp_path, monkeypatch):
    from eval.retrieval_testset import providers
    journal = Journal(tmp_path / 'no_retry.jsonl')
    monkeypatch.setattr(providers.time, 'sleep', lambda delay: pytest.fail('unexpected retry'))

    class Rejected(Exception):
        response = object()
    calls = []

    def endpoint(**kwargs):
        calls.append(kwargs)
        raise Rejected('provider rejected request')
    client = TracedClient(MODELS['llama'], endpoint, journal)
    with pytest.raises(Rejected):
        client.call([{'role': 'system', 'content': 'rubric'}], purpose='relevance_judgment', parent_id='q', prompt_version='repair')
    assert len(calls) == 1
    assert not any((r['event'] == 'network_retry' for r in journal.records()))

def test_http_429_retries_with_retry_after_and_null_failed_cost(tmp_path, monkeypatch):
    import httpx
    from openai import RateLimitError
    from eval.retrieval_testset import providers
    journal = Journal(tmp_path / 'http_429.jsonl')
    delays = []
    monkeypatch.setattr(providers.time, 'sleep', delays.append)
    request = httpx.Request('POST', 'https://example.org/chat/completions')
    response = httpx.Response(429, request=request, headers={'Retry-After': '17'})
    calls = []

    def endpoint(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise RateLimitError('rate limited', response=response, body=None)
        return dict(content='{"verdicts": []}', provider='DeepInfra', usage=dict(prompt_tokens=10, completion_tokens=10))
    client = TracedClient(MODELS['llama'], endpoint, journal)
    client.call([{'role': 'system', 'content': 'rubric'}], purpose='relevance_judgment', parent_id='q', prompt_version='judge')
    assert len(calls) == 2 and calls[0] == calls[1] and (delays == [17])
    failed = next((r for r in journal.records() if r['event'] == 'call_failed'))
    retry = next((r for r in journal.records() if r['event'] == 'http_retry'))
    assert failed['cost_usd'] is None and failed['status_code'] == 429
    assert failed['no_response'] is False and failed['retry_after_seconds'] == 17
    assert retry['delay_source'] == 'retry_after' and retry['delay_seconds'] == 17

def test_http_5xx_uses_10_30_90_backoff_and_stops_after_three_retries(tmp_path, monkeypatch):
    import httpx
    from openai import InternalServerError
    from eval.retrieval_testset import providers
    journal = Journal(tmp_path / 'http_5xx.jsonl')
    delays = []
    monkeypatch.setattr(providers.time, 'sleep', delays.append)
    response = httpx.Response(503, request=httpx.Request('POST', 'https://example.org/chat'))
    calls = []

    def endpoint(**kwargs):
        calls.append(kwargs)
        raise InternalServerError('unavailable', response=response, body=None)
    client = TracedClient(MODELS['llama'], endpoint, journal)
    with pytest.raises(InternalServerError):
        client.call([{'role': 'system', 'content': 'rubric'}], purpose='relevance_judgment', parent_id='q', prompt_version='judge')
    assert len(calls) == 4 and delays == [10, 30, 90]
    assert [r['retry_number'] for r in journal.records() if r['event'] == 'http_retry'] == [1, 2, 3]
    assert all((r['cost_usd'] is None for r in journal.records() if r['event'] == 'call_failed'))

def test_no_imports_from_mcq_or_assessment_write_paths():
    root = Path(__file__).resolve().parents[1]
    files = list((root / 'eval/retrieval_testset').glob('*.py')) + list((root / 'scripts').glob('retrieval_testset_*.py'))
    for path in files:
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            names = [node.module or ''] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names] if isinstance(node, ast.Import) else []
            for name in names:
                assert not name.startswith(('agents', 'learner_model')), (path, name)
                assert not name.startswith('assessment') or name == 'assessment.ecd_evidence', (path, name)

def test_development_label_matching_uses_query_and_concept_id_not_row_order(tmp_path):
    import csv
    from eval.retrieval_testset.development_audit import SOURCE_COLUMNS, match_labels
    audit = tmp_path / 'audit.csv'
    source = tmp_path / 'labels.csv'
    audit_rows = [dict(query='q1', concept='Alpha [CONCEPT::Concept::1]', **{'provenance text': 'source a'}, relevant='', note=''), dict(query='q2', concept='Beta [CONCEPT::Concept::2]', **{'provenance text': 'source b'}, relevant='', note='')]
    with audit.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(audit_rows)
    source_rows = [dict(zip(SOURCE_COLUMNS, ['2', 'q2', 'Beta [CONCEPT::Concept::2]', 'source b', 'not_relevant', 'None'])), dict(zip(SOURCE_COLUMNS, ['1', 'q1', 'Alpha [CONCEPT::Concept::1]', 'source a', 'relevant', 'check']))]
    with source.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=SOURCE_COLUMNS)
        writer.writeheader()
        writer.writerows(source_rows)
    adapted, summary = match_labels(source, audit)
    assert [(r['query'], r['relevant']) for r in adapted] == [('q1', '1'), ('q2', '0')]
    assert adapted[0]['note'] == 'check' and adapted[1]['note'] == ''
    assert summary['rows'] == 2 and summary['provenance_text_differences'] == 0
    source_rows[0]['User Label (Original)'] = ''
    with source.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=SOURCE_COLUMNS)
        writer.writeheader()
        writer.writerows(source_rows)
    with pytest.raises(ValueError, match='Missing or invalid label'):
        match_labels(source, audit)
    source_rows[0]['User Label (Original)'] = 'not_relevant'
    source_rows[0]['Query'] = 'unmatched'
    with source.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=SOURCE_COLUMNS)
        writer.writeheader()
        writer.writerows(source_rows)
    with pytest.raises(ValueError, match='row match failed'):
        match_labels(source, audit)

def test_development_kappa_ci_is_seeded_query_cluster_bootstrap():
    from eval.retrieval_testset.development_audit import kappa_cluster_ci
    records = [dict(query_id='q1', panel_label_before=0, human_label=0), dict(query_id='q1', panel_label_before=1, human_label=0), dict(query_id='q2', panel_label_before=1, human_label=1), dict(query_id='q3', panel_label_before=0, human_label=1)]
    first = kappa_cluster_ci(records, 20261018, repetitions=100)
    assert first == kappa_cluster_ci(records, 20261018, repetitions=100)
    assert first['n_query_clusters'] == 3 and first['valid_replicates'] > 0
    assert first['ci95'][0] <= first['ci95'][1]

def test_three_judge_agreement_reports_fleiss_ac1_raw_and_vote_shares():
    from eval.retrieval_testset.agreement import panel_agreement
    rows = [dict(query_id='q1', votes=[0, 0, 0]), dict(query_id='q1', votes=[1, 1, 1]), dict(query_id='q2', votes=[0, 0, 1]), dict(query_id='q2', votes=[1, 1, 0])]
    result = panel_agreement(rows, seed=7, repetitions=100)
    assert result['n'] == 4 and result['complete_pairs'] == 4
    assert result['unanimous'] == 2 and result['split'] == 2
    assert result['unanimous_share'] == result['split_share'] == 0.5
    assert result['observed_agreement'] == pytest.approx(2 / 3)
    assert result['value'] == pytest.approx(1 / 3)
    assert result['gwet_ac1'] == pytest.approx(1 / 3)
    assert result == panel_agreement(rows, seed=7, repetitions=100)
    assert result['ci']['fleiss_kappa']['ci95'][0] <= result['ci']['fleiss_kappa']['ci95'][1]

def test_three_judge_agreement_excludes_incomplete_ballot_without_imputation():
    from eval.retrieval_testset.agreement import panel_agreement
    rows = [dict(query_id='q1', votes=[0, 0, 0]), dict(query_id='q2', votes=[0, 1, None])]
    result = panel_agreement(rows, seed=7, repetitions=20)
    assert result['complete_pairs'] == 1 and result['incomplete_pairs'] == 1
    assert result['incomplete_query_ids'] == ['q2']
    assert result['unanimous_share'] == 1
    assert result['value'] is None
    assert result['gwet_ac1'] == 1

def test_stage_c_exact_paid_caps_and_fixed_checkpoint_steps(tmp_path):
    from eval.retrieval_testset.stage_c import CAPS, next_block, exclusive_json
    assert [next_block(n) for n in (0, 8, 16, 24, 32)] == [8, 16, 24, 32, 33]
    with pytest.raises(ValueError):
        next_block(7)
    marker = tmp_path / 'heldout.started.json'
    exclusive_json(marker, dict(state='started', heldout_count=33))
    with pytest.raises(FileExistsError):
        exclusive_json(marker, dict(state='started', heldout_count=33))
    journal = Journal(tmp_path / 'trace.jsonl')
    budget = Budget(journal, CAPS)
    TracedClient(MODELS['kimi'], lambda **kw: None, journal, mock=False, budget=budget, paid_stage_c=True, input_bound=lambda messages: 100)
    with pytest.raises(PermissionError):
        TracedClient(MODELS['kimi'], lambda **kw: None, journal, mock=False, budget=Budget(journal, {'OpenAI': 0.02, 'DeepSeek': 0.28, 'OpenRouter': 0.41}), paid_stage_c=True, input_bound=lambda messages: 100)

def test_stage_c_checkpoint_rejects_started_or_failed_next_query():
    from eval.retrieval_testset.stage_c import validate_checkpoint
    queries = [dict(query_id=f'q{i}') for i in range(33)]
    rows = [dict(event='query_started', query_id=f'q{i}') for i in range(8)]
    rows += [dict(event='query_complete', query_id=f'q{i}') for i in range(8)]
    rows += [dict(event='checkpoint_reached', completed_queries=8)]
    validate_checkpoint(rows, queries, 8)
    with pytest.raises(ValueError, match='approved complete checkpoint'):
        validate_checkpoint(rows + [dict(event='query_started', query_id='q8')], queries, 8)
    with pytest.raises(ValueError, match='approved complete checkpoint'):
        validate_checkpoint(rows + [dict(event='provider_mismatch')], queries, 8)

def test_stage_c_panel_only_run_records_unresolved_two_judge_split(tmp_path, monkeypatch):
    from eval.retrieval_testset import stage_c

    class Engine:
        openai = type('OpenAIStub', (), {'query_id': None})()
    engine = Engine()
    query = dict(query_id='q', query='question')
    docs = {'c': dict(name='Concept', provenance_text='SWEBOK evidence')}
    rankings = {s: [('c', 1.0)] for s in ('hybrid', 'embedding', 'bm25')}
    monkeypatch.setattr(stage_c, 'engine_rankings', lambda *a: (rankings, {}))
    monkeypatch.setattr(stage_c, 'pool_union', lambda ranked: ['c'])
    monkeypatch.setattr(stage_c, 'judge_query_b3', lambda *a, **kw: ([dict(query_id='q', concept_id='c', votes=[0, 1, None], label=None)], [MODELS['llama'].model_id]))
    journal = Journal(tmp_path / 'heldout.jsonl')
    assert stage_c.run_one(query, engine, object(), docs, [], journal) is False
    events = [r['event'] for r in journal.records()]
    assert 'panel_label_unresolved' in events and 'query_unavailable' in events
    assert 'query_complete' not in events

def test_stage_c_model_mismatch_is_a_hard_stop(tmp_path):
    from eval.retrieval_testset.stage_c import CAPS
    journal = Journal(tmp_path / 'model_mismatch.jsonl')
    budget = Budget(journal, CAPS)

    def provider(**kwargs):
        return dict(content='{"verdicts": []}', model='wrong-model', provider='Novita', usage=dict(prompt_tokens=10, completion_tokens=10))
    client = TracedClient(MODELS['kimi'], provider, journal, mock=False, budget=budget, paid_stage_c=True, input_bound=lambda messages: 100)
    with pytest.raises(RuntimeError, match='model differs'):
        client.call([dict(role='system', content='rubric')], purpose='relevance_judgment', parent_id='q', prompt_version='retrieval-relevance-v1')
    assert any((r['event'] == 'model_mismatch' for r in journal.records()))

def test_stage_c_exhausted_transient_requires_third_retry():
    from eval.retrieval_testset.stage_c import exhausted_transient
    rows = [dict(event='call_started', call_id='x', parent_id='q', retry_number=3, provider='OpenRouter', model_id='llama'), dict(event='call_failed', call_id='x', parent_id='q', retryable=True, retry_kind='http_status', status_code=429, cost_usd=None)]
    assert exhausted_transient(rows, 'q')['status_code'] == 429
    assert exhausted_transient(rows, 'other') is None
    rows[0]['retry_number'] = 2
    assert exhausted_transient(rows, 'q') is None

def test_stage_c_approved_finish_skips_interim_checkpoints(tmp_path, monkeypatch):
    from eval.retrieval_testset import stage_c
    from scripts import retrieval_testset_stage_b_snapshot as snapshot_module
    snapshot = dict(status='verified', chunks_sha256='chunks', graph_sha256='graph')
    monkeypatch.setattr(snapshot_module, 'check', lambda: snapshot)
    queries = [dict(query_id=f'Q-{i}', split='heldout') for i in range(33)]
    monkeypatch.setattr(stage_c, 'heldout_queries', lambda root: queries)
    monkeypatch.setattr(stage_c, 'development_receipt', lambda root: dict(valid=True))
    monkeypatch.setattr(stage_c, 'load_g2', lambda root: (None, {'c': {}}, dict(chunks_sha256='chunks', graph_sha256='graph')))

    class Engine:
        node_ids = {'c'}
        embed_model = stage_c.EMBED_MODEL.model_id

        def close(self):
            pass
    monkeypatch.setattr(stage_c, 'make_clients', lambda *args: (Engine(), []))
    monkeypatch.setattr(stage_c, 'BM25', lambda docs: object())
    dev_dir = tmp_path / 'eval/retrieval_testset/artifacts' / stage_c.DEVELOPMENT
    dev_dir.mkdir(parents=True)
    (dev_dir / 'snapshot.json').write_text(json.dumps(snapshot), encoding='utf-8')
    output = tmp_path / 'eval/retrieval_testset/artifacts/finish_mock'
    output.mkdir(parents=True)
    config = stage_c.config_for(queries, snapshot, dict(valid=True))
    (output / 'config.json').write_text(json.dumps(config), encoding='utf-8')
    stage_c.exclusive_json(output / 'heldout.started.json', dict(config_sha256=digest(config)))
    journal = Journal(output / 'stage_c_trace.jsonl')
    journal.append('stage_c_started')
    for q in queries[:8]:
        journal.append('query_started', query_id=q['query_id'])
        journal.append('query_complete', query_id=q['query_id'])
    journal.append('checkpoint_reached', completed_queries=8)

    def fake_run(query, engine, bm25, docs, clients, journal):
        journal.append('query_started', query_id=query['query_id'])
        journal.append('query_complete', query_id=query['query_id'])
    monkeypatch.setattr(stage_c, 'run_one', fake_run)

    def fake_finalize(output, journal, queries):
        rows = journal.records()
        assert sum((r['event'] == 'query_complete' for r in rows)) == 33
        assert [r['completed_queries'] for r in rows if r['event'] == 'checkpoint_reached'] == [8]
        assert any((r['event'] == 'checkpoint_policy_amended' for r in rows))
        return dict(status='complete', completed_queries=33)
    monkeypatch.setattr(stage_c, 'finalize', fake_finalize)
    result = stage_c.execute(tmp_path, output, 8, finish_without_checkpoints=True)
    assert result == dict(status='complete', completed_queries=33)

def test_stage_c_mock_rehearsal_claims_before_first_retrieval_and_stops_at_eight(tmp_path, monkeypatch):
    from eval.retrieval_testset import stage_c
    from scripts import retrieval_testset_stage_b_snapshot as snapshot_module
    snapshot = dict(status='verified', chunks_sha256='chunks', graph_sha256='graph')
    monkeypatch.setattr(snapshot_module, 'check', lambda: snapshot)
    dev_dir = tmp_path / 'eval/retrieval_testset/artifacts' / stage_c.DEVELOPMENT
    dev_dir.mkdir(parents=True)
    (dev_dir / 'snapshot.json').write_text(json.dumps(snapshot), encoding='utf-8')
    queries = [dict(query_id=f'Q-{i}', split='heldout') for i in range(33)]
    monkeypatch.setattr(stage_c, 'heldout_queries', lambda root: queries)
    monkeypatch.setattr(stage_c, 'development_receipt', lambda root: dict(valid=True))
    monkeypatch.setattr(stage_c, 'load_g2', lambda root: (None, {'c': {}}, dict(chunks_sha256='chunks', graph_sha256='graph')))
    monkeypatch.setattr(stage_c, 'keys', lambda root: dict(available=True))

    class Engine:
        node_ids = {'c'}
        embed_model = stage_c.EMBED_MODEL.model_id

        def close(self):
            pass
    monkeypatch.setattr(stage_c, 'make_clients', lambda *args: (Engine(), []))
    monkeypatch.setattr(stage_c, 'BM25', lambda docs: object())
    output = tmp_path / 'eval/retrieval_testset/artifacts/stage_c_mock'
    visited = []

    def mocked_query(query, engine, bm25, docs, clients, journal):
        assert (output / 'heldout.started.json').exists()
        visited.append(query['query_id'])
        journal.append('query_started', query_id=query['query_id'], split='heldout')
        journal.append('query_complete', query_id=query['query_id'], pool_size=1)
    monkeypatch.setattr(stage_c, 'run_one', mocked_query)
    first = stage_c.execute(tmp_path, output, 0)
    assert first['completed_queries'] == 8 and visited == [f'Q-{i}' for i in range(8)]
    assert [r['completed_queries'] for r in Journal(output / 'stage_c_trace.jsonl').records() if r['event'] == 'checkpoint_reached'] == [8]
    with pytest.raises(FileExistsError):
        stage_c.execute(tmp_path, output, 0)
    second = stage_c.execute(tmp_path, output, 8)
    assert second['completed_queries'] == 16
    assert visited == [f'Q-{i}' for i in range(16)]

def test_stage_c_embedding_no_response_retries_same_call_with_null_failed_cost(tmp_path, monkeypatch):
    from eval.retrieval_testset import stage_b
    delays = []
    monkeypatch.setattr(stage_b.time, 'sleep', delays.append)
    attempts = []

    class Embeddings:

        def create(self, **kwargs):
            attempts.append(kwargs)
            if len(attempts) == 1:
                raise ConnectionError('no response')
            return type('Response', (), dict(usage=type('Usage', (), dict(prompt_tokens=9))(), data=[type('Datum', (), dict(embedding=[0.1, 0.2]))()], id='response', model=stage_b.EMBED_MODEL.model_id))()
    sdk = type('SDK', (), dict(embeddings=Embeddings()))()
    journal = Journal(tmp_path / 'embedding.jsonl')
    client = stage_b.MeteredEmbeddings(sdk, journal, Budget(journal, stage_c_caps()))
    client.query_id = 'Q-FIRST'
    client.create(model=stage_b.EMBED_MODEL.model_id, input=['one query'])
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    assert delays == [5]
    rows = journal.records()
    assert [r['event'] for r in rows if r['event'] == 'network_retry'] == ['network_retry']
    assert next((r for r in rows if r['event'] == 'call_failed'))['cost_usd'] is None
    assert next((r for r in rows if r['event'] == 'call_finished'))['cost_usd'] > 0

def stage_c_caps():
    from eval.retrieval_testset.stage_c import CAPS
    return CAPS

def test_stage_c_rehearses_recorded_first_embedding_recovery(tmp_path, monkeypatch):
    from eval.retrieval_testset import stage_c
    from scripts import retrieval_testset_stage_b_snapshot as snapshot_module
    snapshot = dict(status='verified', chunks_sha256='chunks', graph_sha256='graph')
    monkeypatch.setattr(snapshot_module, 'check', lambda: snapshot)
    queries = [dict(query_id=f'Q-{i}', query=f'query {i}', split='heldout') for i in range(33)]
    monkeypatch.setattr(stage_c, 'heldout_queries', lambda root: queries)
    monkeypatch.setattr(stage_c, 'development_receipt', lambda root: dict(valid=True))
    monkeypatch.setattr(stage_c, 'load_g2', lambda root: (None, {'c': {}}, dict(chunks_sha256='chunks', graph_sha256='graph')))

    class Engine:
        node_ids = {'c'}
        embed_model = stage_c.EMBED_MODEL.model_id
        openai = type('Embeddings', (), {'retry_previous': None})()

        def close(self):
            pass
    engine = Engine()
    monkeypatch.setattr(stage_c, 'make_clients', lambda *args: (engine, []))
    monkeypatch.setattr(stage_c, 'BM25', lambda docs: object())
    output = tmp_path / 'eval/retrieval_testset/artifacts/stage_c_recovery_mock'
    output.mkdir(parents=True)
    config = stage_c.config_for(queries, snapshot, dict(valid=True))
    (output / 'config.json').write_text(json.dumps(config), encoding='utf-8')
    stage_c.exclusive_json(output / 'heldout.started.json', dict(config_sha256=digest(config)))
    journal = Journal(output / 'stage_c_trace.jsonl')
    journal.append('stage_c_started')
    journal.append('query_started', query_id='Q-0', split='heldout')
    journal.append('budget_reserved', call_id='old', provider='OpenAI', reserved_usd=1e-06)
    journal.append('call_started', call_id='old', parent_id='Q-0', provider='OpenAI', model_id=stage_c.EMBED_MODEL.model_id, purpose='query_embedding', input=['query 0'])
    journal.append('call_failed', call_id='old', parent_id='Q-0', error_type='APIConnectionError', cost_usd=None)
    journal.append('query_failed', query_id='Q-0', error_type='APIConnectionError')
    visited = []

    def fake_run(query, engine, bm25, docs, clients, journal, *, resumed=False):
        qid = query['query_id']
        visited.append(qid)
        if resumed:
            assert qid == 'Q-0' and engine.openai.retry_previous['call_id'] == 'old'
            journal.append('query_resumed', query_id=qid)
            journal.append('network_retry', parent_id=qid, previous_call_id='old')
            journal.append('call_started', call_id='new', parent_id=qid, provider='OpenAI')
            journal.append('call_finished', call_id='new', parent_id=qid, provider='OpenAI', cost_usd=1e-06, input_tokens=10, output_tokens=0)
        else:
            journal.append('query_started', query_id=qid)
        journal.append('query_complete', query_id=qid)
    monkeypatch.setattr(stage_c, 'run_one', fake_run)
    result = stage_c.resume_first_embedding_network_failure(tmp_path, output)
    assert result['completed_queries'] == 8 and visited == [f'Q-{i}' for i in range(8)]
    rows = journal.records()
    stage_c.validate_checkpoint(rows, queries, 8)
    assert result['costs']['OpenAI']['unknown_cost_calls'] == 1
