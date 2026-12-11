"""Approved one-shot Stage C held-out runner with eight-query checkpoints."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from .agreement import panel_agreement
from .core import canonical, digest
from .judging import PROMPT_VERSION, SYSTEM, judge_query_b3
from .metrics import report, write_qrels
from .providers import Budget, Journal, MODELS, TracedClient
from .ranking import BM25, engine_rankings, pool_union
from .sources import load_g2
from .stage_b import EMBED_MODEL, FREEZE_HASH, QUERY_SET_HASH, SEED, MeteredEmbeddings, chat_provider, input_bound, keys
CAPS = {'OpenAI': 0.02, 'DeepSeek': 0.28, 'OpenRouter': 0.4}
CHECKPOINTS = (8, 16, 24, 32)
JUDGE_NAMES = ('deepseek', 'kimi', 'llama')
DEVELOPMENT = 'stage_b_dev_16_live_kimi_20261019'

def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def heldout_queries(root):
    folder = Path(root) / 'eval/retrieval_testset/artifacts/stage_a_v121_49_replacements_live/freeze'
    manifest = json.loads((folder / 'freeze.json').read_text(encoding='utf-8'))
    queries = [json.loads(line) for line in (folder / 'queries_internal.jsonl').read_text(encoding='utf-8').splitlines()]
    if manifest['freeze_sha256'] != FREEZE_HASH or manifest['query_set_sha256'] != QUERY_SET_HASH or digest(queries) != QUERY_SET_HASH or (len(queries) != 49):
        raise ValueError('Frozen 49-query collection changed')
    heldout = [q for q in queries if q['split'] == 'heldout']
    if len(heldout) != 33 or sum((q['split'] == 'development' for q in queries)) != 16:
        raise ValueError('Stage C requires exactly 16 development and 33 held-out queries')
    return heldout

def development_receipt(root):
    folder = Path(root) / 'eval/retrieval_testset/artifacts' / DEVELOPMENT
    trace = [json.loads(line) for line in (folder / 'stage_b_trace.jsonl').read_text(encoding='utf-8').splitlines()]
    if not any((r['event'] == 'stage_b_complete' and r.get('metrics_computed') is False for r in trace)):
        raise ValueError('Stage B completion receipt is missing')
    analysis = json.loads((folder / 'development_analysis.v1.json').read_text(encoding='utf-8'))
    agreement = json.loads((folder / 'development_panel_agreement.v1.json').read_text(encoding='utf-8'))
    if analysis['matching']['rows'] != 55 or analysis['heldout_evaluated'] or analysis['development_query_count'] != 16 or (agreement['n'] != 291):
        raise ValueError('Development audit or panel agreement is incomplete')
    return dict(trace_sha256=sha256(folder / 'stage_b_trace.jsonl'), qrels_sha256=sha256(folder / 'development_qrels_revised.v1.qrels'), analysis_sha256=sha256(folder / 'development_analysis.v1.json'), panel_agreement_sha256=sha256(folder / 'development_panel_agreement.v1.json'), panel_human_kappa=analysis['kappa']['value'])

def config_for(queries, snapshot, receipt):
    return dict(stage='C', query_set_sha256=QUERY_SET_HASH, freeze_sha256=FREEZE_HASH, heldout_query_ids=[q['query_id'] for q in queries], seed=SEED, caps=CAPS, snapshot=snapshot, development_receipt=receipt, embedding_model=EMBED_MODEL.model_id, judge_models=[MODELS[name].model_id for name in JUDGE_NAMES], judge_prompt_version=PROMPT_VERSION, judge_prompt_sha256=digest(SYSTEM), temperature=0, max_judge_output_tokens=2048, kimi_provider='Novita', openrouter_fallbacks=False, metric_roles=dict(primary=['mrr', 'recall@5'], secondary=['ndcg@10', 'precision@5']), heldout_labels='panel majority only; no human override', human_audit_scope='55 development pairs only', overlap_membership='frozen 49-query median', b3='one same-judge repair; no missing-vote default', checkpoint_size=8)

def exclusive_json(path, value):
    """Durably claim the held-out split before engine construction/retrieval."""
    with Path(path).open('x', encoding='utf-8') as handle:
        handle.write(canonical(value) + '\n')
        handle.flush()
        os.fsync(handle.fileno())

def next_block(from_completed):
    if from_completed not in (0, *CHECKPOINTS):
        raise ValueError('Stage C can advance only from an approved checkpoint')
    return min(from_completed + 8, 33)

def costs(journal):
    rows = journal.records()
    output = {}
    for provider in CAPS:
        started = [r for r in rows if r['event'] == 'call_started' and r.get('provider') == provider]
        finished = [r for r in rows if r['event'] == 'call_finished' and r.get('provider') == provider]
        output[provider] = dict(calls_started=len(started), calls_finished=len(finished), usage_priced_usd=round(sum((r['cost_usd'] for r in finished if r.get('cost_usd') is not None)), 9), unknown_cost_calls=len(started) - sum((r.get('cost_usd') is not None for r in finished)), reserved_usd=round(sum((r['reserved_usd'] for r in rows if r['event'] == 'budget_reserved' and r['provider'] == provider)), 9), cap_usd=CAPS[provider])
    return output

def validate_checkpoint(rows, queries, from_completed):
    if from_completed == 0:
        if rows:
            raise ValueError('New Stage C trace already contains events')
        return
    started = [r['query_id'] for r in rows if r['event'] == 'query_started']
    complete = [r['query_id'] for r in rows if r['event'] == 'query_complete']
    expected = [q['query_id'] for q in queries[:from_completed]]
    marks = [r['completed_queries'] for r in rows if r['event'] == 'checkpoint_reached']
    recovered = [r for r in rows if r['event'] == 'network_retry_resume_started']
    recovered_first = len(recovered) == 1 and recovered[0]['query_id'] == queries[0]['query_id'] and any((r['event'] == 'query_resumed' and r['query_id'] == queries[0]['query_id'] for r in rows))
    failures = [r for r in rows if r['event'] == 'query_failed']
    acceptable_failures = not failures or (recovered_first and len(failures) == 1 and (failures[0]['query_id'] == queries[0]['query_id']) and (failures[0]['error_type'] == 'APIConnectionError'))
    if started != expected or complete != expected or marks != list(range(8, from_completed + 1, 8)) or (not acceptable_failures) or any((r['event'] in ('panel_label_unresolved', 'provider_mismatch', 'provider_unverified', 'reasoning_mode_violation', 'cost_record_incomplete', 'b3_failed_query_limit_exceeded', 'stage_c_complete') for r in rows)):
        raise ValueError('Stage C trace is not at the approved complete checkpoint')
    started_calls = {r['call_id'] for r in rows if r['event'] == 'call_started'}
    ended_calls = {r['call_id'] for r in rows if r['event'] in ('call_finished', 'call_failed')}
    if started_calls != ended_calls:
        raise ValueError('Stage C has an incomplete provider call')
    retries = {r.get('previous_call_id') for r in rows if r['event'] in ('network_retry', 'http_retry')}
    recovered_calls = {r['previous_call_id'] for r in recovered} if recovered_first else set()
    failed = [r for r in rows if r['event'] == 'call_failed']
    if any((not (r.get('retryable') is True and r['call_id'] in retries or (r['call_id'] in recovered_calls and r.get('error_type') == 'APIConnectionError' and (r.get('cost_usd') is None) and (r['call_id'] in retries))) for r in failed)):
        raise ValueError('Stage C contains an unapproved failed provider call')
    if any((r.get('cost_usd') is None or r.get('input_tokens') is None or r.get('output_tokens') is None for r in rows if r['event'] == 'call_finished')):
        raise ValueError('Stage C has an incomplete successful cost record')
    if any((r['event'] == 'panel_pair' and r.get('label') is None for r in rows)):
        raise ValueError('Stage C has an unresolved panel label')
    if len({r['query_id'] for r in rows if r['event'] == 'query_judge_failed'}) > 3:
        raise ValueError('B-3 failed-judge limit exceeded')

def make_clients(root, journal, budget):
    from openai import OpenAI
    from retrieval.engine import RetrievalEngine
    secret = keys(root)
    engine = RetrievalEngine()
    engine.openai = MeteredEmbeddings(OpenAI(api_key=secret['OPENAI_API_KEY'], max_retries=0, timeout=60), journal, budget)
    providers = {'deepseek': chat_provider(secret['DEEPSEEK_API_KEY'], MODELS['deepseek'].base_url), 'kimi': chat_provider(secret['OPENROUTER_API_KEY'], MODELS['kimi'].base_url), 'llama': chat_provider(secret['OPENROUTER_API_KEY'], MODELS['llama'].base_url)}
    clients = [TracedClient(MODELS[name], providers[name], journal, mock=False, budget=budget, paid_stage_c=True, input_bound=input_bound) for name in JUDGE_NAMES]
    return (engine, clients)

def run_one(query, engine, bm25, documents, clients, journal, *, resumed=False):
    qid = query['query_id']
    journal.append('query_resumed' if resumed else 'query_started', query_id=qid, split='heldout')
    engine.openai.query_id = qid
    try:
        rankings, retrieval_trace = engine_rankings(engine, query['query'], bm25)
        pool = pool_union(rankings)
        if not pool or any((cid not in documents for rows in rankings.values() for cid, _ in rows)):
            raise ValueError('Empty pool or retrieval node outside frozen corpus')
        journal.append('retrieval_finished', query_id=qid, runs=rankings, trace=retrieval_trace, pool=pool)
        panel, failed_models = judge_query_b3(query, pool, documents, clients, SEED, stop_on_repair_failure=False)
        if len(panel) != len(pool):
            raise ValueError('B-3 panel length differs from frozen retrieval pool')
        if failed_models:
            journal.append('query_judge_failed', query_id=qid, failed_models=failed_models)
            affected = {r['query_id'] for r in journal.records() if r['event'] == 'query_judge_failed'}
            if len(affected) > 3:
                journal.append('b3_failed_query_limit_exceeded', query_id=qid, affected_queries=sorted(affected))
                raise ValueError('More than three B-3 failed-judge queries')
        for pair in panel:
            journal.append('panel_pair', **pair)
        unresolved = [p['concept_id'] for p in panel if p['label'] is None]
        if unresolved:
            journal.append('panel_label_unresolved', query_id=qid, concept_ids=unresolved)
            journal.append('query_unavailable', query_id=qid, reason='no_two_of_three_judge_majority', failed_judges=failed_models, unresolved_concepts=unresolved)
            return False
        journal.append('query_complete', query_id=qid, pool_size=len(pool), failed_judges=failed_models)
        return True
    except Exception as exc:
        journal.append('query_failed', query_id=qid, error_type=type(exc).__name__)
        raise
    finally:
        engine.openai.query_id = None

def finalize(output, journal, queries):
    rows = journal.records()
    complete = [r['query_id'] for r in rows if r['event'] == 'query_complete']
    unavailable = {r['query_id']: r for r in rows if r['event'] == 'query_unavailable'}
    expected = [q['query_id'] for q in queries]
    if len(complete) + len(unavailable) != 33 or set(complete) & set(unavailable) or set(complete) | set(unavailable) != set(expected) or (complete != [qid for qid in expected if qid in set(complete)]):
        raise ValueError('Held-out outcomes do not cover the frozen 33 queries once each')
    eligible = [q for q in queries if q['query_id'] in set(complete)]
    complete_ids = set(complete)
    runs = {system: {r['query_id']: r['runs'][system] for r in rows if r['event'] == 'retrieval_finished' and r['query_id'] in complete_ids} for system in ('hybrid', 'embedding', 'bm25')}
    panel = [r for r in rows if r['event'] == 'panel_pair']
    eligible_panel = [p for p in panel if p['query_id'] in complete_ids]
    if any((p['label'] is None for p in eligible_panel)):
        raise ValueError('A completed held-out query lacks a panel majority label')
    agreement = panel_agreement(panel)
    metrics = report(eligible, runs, eligible_panel, SEED)
    if any((r['split'] != 'heldout' for r in metrics['rows'])):
        raise ValueError('Final metrics contain development rows')
    metrics['coverage'] = dict(expected_queries=33, evaluated_queries=len(eligible), excluded_query_ids=sorted(unavailable), exclusions={qid: row['reason'] for qid, row in sorted(unavailable.items())}, policy='Never impute a failed retrieval or unresolved panel label as a negative; metrics condition on completed queries and report coverage explicitly.')
    output = Path(output)
    (output / 'heldout_runs_internal.json').write_text(json.dumps(runs, indent=2) + '\n', encoding='utf-8')
    (output / 'heldout_panel_internal.jsonl').write_text(''.join((canonical(p) + '\n' for p in panel)), encoding='utf-8')
    write_qrels(output / 'heldout_qrels_panel_only.qrels', metrics['per_query_panel_gold'])
    (output / 'heldout_agreement.json').write_text(json.dumps(agreement, indent=2) + '\n', encoding='utf-8')
    (output / 'heldout_metrics.json').write_text(json.dumps(metrics, indent=2) + '\n', encoding='utf-8')
    journal.append('stage_c_complete', heldout_count=33, evaluated_queries=len(eligible), excluded_query_ids=sorted(unavailable), label_policy='panel majority only; no human override', metric_roles=dict(primary=['mrr', 'recall@5'], secondary=['ndcg@10', 'precision@5']))
    return dict(status='complete', completed_queries=33, evaluated_queries=len(eligible), excluded_query_ids=sorted(unavailable), costs=costs(journal), agreement=agreement)

def exhausted_transient(rows, query_id):
    """A verdict-free network/429/5xx call exhausted the three allowed retries."""
    starts = {r['call_id']: r for r in rows if r['event'] == 'call_started' and r.get('parent_id') == query_id}
    failures = [r for r in rows if r['event'] == 'call_failed' and r.get('parent_id') == query_id]
    if not failures:
        return None
    last = failures[-1]
    started = starts.get(last['call_id'])
    if not started or last.get('retryable') is not True or started.get('retry_number') != 3 or (last.get('cost_usd') is not None):
        return None
    return dict(query_id=query_id, failed_call_id=last['call_id'], provider=started['provider'], model_id=started['model_id'], retry_kind=last.get('retry_kind'), status_code=last.get('status_code'), cost_usd=None)

def execute(root, output, from_completed, *, finish_without_checkpoints=False):
    """Run exactly the next approved block; never revisit a completed query."""
    from scripts.retrieval_testset_stage_b_snapshot import check
    root, output = (Path(root), Path(output))
    if finish_without_checkpoints and from_completed != 8:
        raise ValueError('The approved no-further-checkpoint amendment starts at 8/33')
    target = 33 if finish_without_checkpoints else next_block(from_completed)
    if not output.resolve().is_relative_to((root / 'eval/retrieval_testset').resolve()):
        raise ValueError('Stage C output must remain under retrieval_testset')
    snapshot = check()
    queries = heldout_queries(root)
    receipt = development_receipt(root)
    development_snapshot = json.loads((root / 'eval/retrieval_testset/artifacts' / DEVELOPMENT / 'snapshot.json').read_text(encoding='utf-8'))
    if snapshot != development_snapshot:
        raise ValueError('Stage C live snapshot differs from Stage B development')
    _, documents, source_snapshot = load_g2(root)
    if source_snapshot != dict(chunks_sha256=snapshot['chunks_sha256'], graph_sha256=snapshot['graph_sha256']):
        raise ValueError('Stage C source corpus differs from frozen snapshot')
    config = config_for(queries, snapshot, receipt)
    if from_completed == 0:
        if output.exists():
            raise FileExistsError('Stage C output already exists; one-shot start only')
        keys(root)
        output.mkdir(parents=True, exist_ok=False)
        (output / 'snapshot.json').write_text(json.dumps(snapshot, indent=2) + '\n', encoding='utf-8')
        (output / 'config.json').write_text(json.dumps(config, indent=2) + '\n', encoding='utf-8')
        exclusive_json(output / 'heldout.started.json', dict(state='started', utc=datetime.now(timezone.utc).isoformat(), query_set_sha256=QUERY_SET_HASH, freeze_sha256=FREEZE_HASH, config_sha256=digest(config), heldout_count=33))
        journal = Journal(output / 'stage_c_trace.jsonl')
        journal.append('stage_c_started', heldout_count=33, caps=CAPS, query_set_sha256=QUERY_SET_HASH, marker='heldout.started.json')
    else:
        if not output.exists() or not (output / 'heldout.started.json').exists():
            raise FileNotFoundError('Stage C start marker is missing')
        previous = json.loads((output / 'config.json').read_text(encoding='utf-8'))
        if previous != config:
            raise ValueError('Stage C frozen config/snapshot or development receipt changed')
        marker = json.loads((output / 'heldout.started.json').read_text(encoding='utf-8'))
        if marker['config_sha256'] != digest(config):
            raise ValueError('Held-out start marker does not match config')
        journal = Journal(output / 'stage_c_trace.jsonl')
        validate_checkpoint(journal.records(), queries, from_completed)
        if journal.incomplete_calls():
            raise ValueError('Stage C has an incomplete provider call')
        for provider, detail in costs(journal).items():
            if detail['reserved_usd'] > CAPS[provider]:
                raise ValueError('Stage C provider reservation exceeded cap')
        journal.append('checkpoint_continued', from_completed=from_completed, target_completed=target)
        if finish_without_checkpoints:
            journal.append('checkpoint_policy_amended', from_completed=8, target_completed=33, interim_checkpoints=False, approved_by='researcher instruction on 2026-10-22', max_queries_with_exhausted_transient=2, max_queries_with_failed_judge=3, no_label_imputation=True)
    budget = Budget(journal, CAPS)
    engine = None
    try:
        engine, clients = make_clients(root, journal, budget)
        if set(engine.node_ids) != set(documents) or engine.embed_model != EMBED_MODEL.model_id:
            raise ValueError('RetrievalEngine corpus/model differs from frozen snapshot')
        bm25 = BM25(documents)
        for query in queries[from_completed:target]:
            try:
                run_one(query, engine, bm25, documents, clients, journal)
            except Exception:
                terminal = exhausted_transient(journal.records(), query['query_id'])
                if terminal is None or not finish_without_checkpoints:
                    raise
                journal.append('query_unavailable', **terminal, reason='transient_exhausted_after_three_retries')
                exhausted = {r['query_id'] for r in journal.records() if r['event'] == 'query_unavailable' and r.get('reason') == 'transient_exhausted_after_three_retries'}
                if len(exhausted) >= 3:
                    journal.append('transient_failure_limit_exceeded', affected_queries=sorted(exhausted), limit=3)
                    raise RuntimeError('Three held-out queries exhausted transient retries')
        if target in CHECKPOINTS and (not finish_without_checkpoints):
            journal.append('checkpoint_reached', completed_queries=target, last_query_id=queries[target - 1]['query_id'])
    finally:
        if engine is not None:
            engine.close()
        (output / 'costs.json').write_text(json.dumps(costs(journal), indent=2) + '\n', encoding='utf-8')
    if target == 33:
        return finalize(output, journal, queries)
    return dict(status='checkpoint', completed_queries=target, costs=costs(journal))

def resume_first_embedding_network_failure(root, output):
    """Retry only the already-recorded, verdict-free first embedding failure."""
    from scripts.retrieval_testset_stage_b_snapshot import check
    root, output = (Path(root), Path(output))
    if not output.resolve().is_relative_to((root / 'eval/retrieval_testset').resolve()):
        raise ValueError('Stage C output must remain under retrieval_testset')
    snapshot = check()
    queries = heldout_queries(root)
    receipt = development_receipt(root)
    expected = config_for(queries, snapshot, receipt)
    if json.loads((output / 'config.json').read_text(encoding='utf-8')) != expected:
        raise ValueError('Stage C config changed after the first attempt')
    marker = json.loads((output / 'heldout.started.json').read_text(encoding='utf-8'))
    if marker['config_sha256'] != digest(expected):
        raise ValueError('Held-out start marker changed after the first attempt')
    _, documents, source_snapshot = load_g2(root)
    if source_snapshot != dict(chunks_sha256=snapshot['chunks_sha256'], graph_sha256=snapshot['graph_sha256']):
        raise ValueError('Frozen G2 corpus changed')
    journal = Journal(output / 'stage_c_trace.jsonl')
    rows = journal.records()
    first = queries[0]
    if [r['query_id'] for r in rows if r['event'] == 'query_started'] != [first['query_id']]:
        raise ValueError('Expected only the first held-out query to have started')
    if [r['query_id'] for r in rows if r['event'] == 'query_failed'] != [first['query_id']] or any((r['event'] in ('retrieval_finished', 'panel_pair', 'query_complete', 'checkpoint_reached', 'network_retry_resume_started') for r in rows)):
        raise ValueError('Prior first-query failure has progressed beyond embedding')
    started = [r for r in rows if r['event'] == 'call_started']
    failed = [r for r in rows if r['event'] == 'call_failed']
    if len(started) != 1 or len(failed) != 1 or started[0]['call_id'] != failed[0]['call_id'] or (started[0]['provider'] != 'OpenAI') or (started[0]['model_id'] != EMBED_MODEL.model_id) or (started[0]['purpose'] != 'query_embedding') or (started[0]['input'] != [first['query']]) or (failed[0]['error_type'] != 'APIConnectionError') or (failed[0]['cost_usd'] is not None) or ([r['event'] for r in rows if r['event'] == 'stage_c_started'] != ['stage_c_started']) or journal.incomplete_calls():
        raise ValueError('Prior call is not the single verdict-free network failure')
    if costs(journal)['OpenAI']['unknown_cost_calls'] != 1:
        raise ValueError('First failed embedding call lacks unknown-cost reservation')
    journal.append('network_retry_resume_started', query_id=first['query_id'], previous_call_id=started[0]['call_id'], retry_number=1, reason='APIConnectionError before response; historical cost null', target_checkpoint=8)
    budget = Budget(journal, CAPS)
    engine = None
    try:
        engine, clients = make_clients(root, journal, budget)
        if set(engine.node_ids) != set(documents) or engine.embed_model != EMBED_MODEL.model_id:
            raise ValueError('RetrievalEngine corpus/model differs from frozen snapshot')
        engine.openai.retry_previous = dict(call_id=started[0]['call_id'], kind='network_no_response', status_code=None, retry_after_seconds=None)
        bm25 = BM25(documents)
        run_one(first, engine, bm25, documents, clients, journal, resumed=True)
        for query in queries[1:8]:
            run_one(query, engine, bm25, documents, clients, journal)
        journal.append('checkpoint_reached', completed_queries=8, last_query_id=queries[7]['query_id'])
    finally:
        if engine is not None:
            engine.close()
        (output / 'costs.json').write_text(json.dumps(costs(journal), indent=2) + '\n', encoding='utf-8')
    return dict(status='checkpoint', completed_queries=8, costs=costs(journal))
