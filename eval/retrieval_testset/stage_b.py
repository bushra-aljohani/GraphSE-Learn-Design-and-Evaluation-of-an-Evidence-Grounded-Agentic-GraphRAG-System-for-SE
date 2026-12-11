"""Approved Stage B development-only live retrieval, panel, and blinded audit."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import time
import uuid
import numpy as np
from dotenv import dotenv_values
from .audit import export_audit
from .core import canonical, digest
from .judging import PROMPT_VERSION as JUDGE_PROMPT_VERSION, SYSTEM as JUDGE_PROMPT
from .judging import REPAIR_PROMPT_VERSION, REPAIR_INSTRUCTION
from .judging import inspect_partial_verdicts, judge_query_b3
from .providers import Budget, Journal, MODELS, Model, TracedClient, NETWORK_BACKOFF_SECONDS, HTTP_BACKOFF_SECONDS, retry_classification
from .ranking import BM25, engine_rankings, pool_union
from .sources import load_g2
CAPS = {'OpenAI': 0.01, 'DeepSeek': 0.16, 'OpenRouter': 0.18}
QUERY_SET_HASH = 'fea28082a54fdc43f6f9a588d71b3dabb63deed382f55ab4957503c2765f5760'
FREEZE_HASH = '2889bab341c73791f96ceec5211da45d7fccf62dbbaf9279dbed7d618bc86c17'
SEED = 20261018
EMBED_MODEL = Model('OpenAI', 'OpenAI', 'text-embedding-3-small', 0.02, 0)

def input_bound(messages):
    return sum((len(m['role'].encode('utf-8')) + len(m['content'].encode('utf-8')) for m in messages)) + 256

class MeteredEmbeddings:
    """Drop-in embeddings endpoint with durable cost receipts and no SDK retries."""

    def __init__(self, sdk, journal, budget):
        self.sdk, self.journal, self.budget = (sdk, journal, budget)
        self.embeddings = self
        self.query_id = None
        self.retry_previous = None

    def create(self, *, model, input):
        if model != EMBED_MODEL.model_id or not isinstance(input, list) or len(input) != 1:
            raise ValueError('Unexpected Stage B embedding request')
        if self.query_id is None:
            raise ValueError('Embedding call lacks a query trace ID')
        bound = len(input[0].encode('utf-8')) + 256
        previous = self.retry_previous
        self.retry_previous = None
        start_retry = 1 if previous else 0
        for retry_number in range(start_retry, 4):
            if retry_number:
                if previous['kind'] == 'http_status':
                    delay = previous['retry_after_seconds'] if previous['retry_after_seconds'] is not None else HTTP_BACKOFF_SECONDS[retry_number - 1]
                    event = 'http_retry'
                else:
                    delay = NETWORK_BACKOFF_SECONDS[retry_number - 1]
                    event = 'network_retry'
                self.journal.append(event, parent_id=self.query_id, model_id=model, previous_call_id=previous['call_id'], retry_number=retry_number, delay_seconds=delay, status_code=previous.get('status_code'), delay_source='retry_after' if event == 'http_retry' and previous['retry_after_seconds'] is not None else 'fixed_backoff', reason=previous['kind'])
                time.sleep(delay)
            call_id = str(uuid.uuid4())
            self.budget.reserve(EMBED_MODEL, bound, 0, call_id)
            self.journal.append('call_started', call_id=call_id, parent_id=self.query_id, purpose='query_embedding', provider='OpenAI', family='OpenAI', model_id=model, input=input, input_bound=bound, retry_number=retry_number, retry_of_call_id=previous['call_id'] if previous else None)
            try:
                response = self.sdk.embeddings.create(model=model, input=input)
            except Exception as exc:
                classification = retry_classification(exc)
                self.journal.append('call_failed', call_id=call_id, parent_id=self.query_id, provider='OpenAI', model_id=model, error_type=type(exc).__name__, cost_usd=None, input_tokens=None, output_tokens=None, no_response=getattr(exc, 'response', None) is None, retryable=classification is not None, retry_kind=classification['kind'] if classification else None, status_code=classification['status_code'] if classification else getattr(exc, 'status_code', None), retry_after_raw=classification['retry_after_raw'] if classification else None, retry_after_seconds=classification['retry_after_seconds'] if classification else None)
                if classification is None or retry_number == 3:
                    raise
                previous = dict(call_id=call_id, **classification)
                continue
            break
        usage = response.usage
        tokens = usage.prompt_tokens if usage else None
        cost = EMBED_MODEL.price(tokens, 0) if tokens is not None else None
        vector = np.asarray(response.data[0].embedding, dtype=np.float32)
        self.journal.append('call_finished', call_id=call_id, parent_id=self.query_id, provider='OpenAI', raw_output_ref='embedding_vector_sha256', embedding_sha256=hashlib.sha256(vector.tobytes()).hexdigest(), embedding_dimensions=len(vector), response_id=getattr(response, 'id', None), resolved_model=response.model, input_tokens=tokens, output_tokens=0, cost_usd=cost, cost_basis='tariff_estimate_from_provider_usage' if cost is not None else 'unknown')
        if cost is None:
            raise RuntimeError('Embedding response omitted usage; stop Stage B')
        if response.model != model:
            self.journal.append('model_mismatch', call_id=call_id, parent_id=self.query_id, expected=model, actual=response.model)
            raise RuntimeError('Embedding response model differs from frozen model')
        return response

def chat_provider(api_key, base_url):
    from openai import OpenAI
    sdk = OpenAI(api_key=api_key, base_url=base_url, max_retries=0, timeout=90)

    def complete(**kwargs):
        response = sdk.chat.completions.create(**kwargs)
        data = response.model_dump()
        usage = data.get('usage') or {}
        message = (data.get('choices') or [{}])[0].get('message') or {}
        reported = usage.get('cost')
        return dict(content=message.get('content') or '', id=data.get('id'), model=data.get('model'), provider=data.get('provider'), usage=usage, reasoning_content=message.get('reasoning_content'), cost_usd=reported if isinstance(reported, (int, float)) else None, cost_basis='provider_reported' if isinstance(reported, (int, float)) else None)
    return complete

def load_frozen(root):
    folder = Path(root) / 'eval/retrieval_testset/artifacts/stage_a_v121_49_replacements_live/freeze'
    manifest = json.loads((folder / 'freeze.json').read_text(encoding='utf-8'))
    queries = [json.loads(line) for line in (folder / 'queries_internal.jsonl').read_text(encoding='utf-8').splitlines()]
    if manifest['freeze_sha256'] != FREEZE_HASH or manifest['query_set_sha256'] != QUERY_SET_HASH or digest(queries) != QUERY_SET_HASH or (len(queries) != 49):
        raise ValueError('Stage B frozen query set changed')
    dev = [q for q in queries if q['split'] == 'development']
    if len(dev) != 16:
        raise ValueError('Stage B requires exactly 16 development queries')
    return (manifest, dev)

def keys(root):
    env = dotenv_values(Path(root) / '.env')
    result = {name: os.environ.get(name) or env.get(name) for name in ('OPENAI_API_KEY', 'DEEPSEEK_API_KEY', 'OPENROUTER_API_KEY')}
    if any((not value for value in result.values())):
        raise ValueError('A Stage B provider credential is missing')
    return result

def make_clients(root, journal, budget):
    from openai import OpenAI
    from retrieval.engine import RetrievalEngine
    secret = keys(root)
    engine = RetrievalEngine()
    engine.openai = MeteredEmbeddings(OpenAI(api_key=secret['OPENAI_API_KEY'], max_retries=0, timeout=60), journal, budget)
    providers = {'deepseek': chat_provider(secret['DEEPSEEK_API_KEY'], MODELS['deepseek'].base_url), 'kimi': chat_provider(secret['OPENROUTER_API_KEY'], MODELS['kimi'].base_url), 'llama': chat_provider(secret['OPENROUTER_API_KEY'], MODELS['llama'].base_url)}
    clients = [TracedClient(MODELS[name], providers[name], journal, mock=False, budget=budget, paid_stage_b=True, input_bound=input_bound) for name in ('deepseek', 'kimi', 'llama')]
    return (engine, clients)

def run_one(query, engine, bm25, documents, clients, journal):
    qid = query['query_id']
    journal.append('query_started', query_id=qid, split='development')
    engine.openai.query_id = qid
    try:
        ranked, trace = engine_rankings(engine, query['query'], bm25)
        pool = pool_union(ranked)
        if any((cid not in documents for rows in ranked.values() for cid, _ in rows)):
            raise ValueError('Retrieval returned a node outside frozen corpus')
        journal.append('retrieval_finished', query_id=qid, runs=ranked, trace=trace, pool=pool)
        panel, failed_models = judge_query_b3(query, pool, documents, clients, SEED, stop_on_repair_failure=True)
        record_panel(query, pool, panel, failed_models, journal)
        return panel
    except Exception as exc:
        journal.append('query_failed', query_id=qid, error_type=type(exc).__name__)
        raise
    finally:
        engine.openai.query_id = None

def record_panel(query, pool, panel, failed_models, journal):
    if not pool or len(panel) != len(pool):
        raise ValueError('Smoke/development panel is empty or incomplete')
    qid = query['query_id']
    if failed_models:
        journal.append('query_judge_failed', query_id=qid, failed_models=failed_models)
        affected = {r['query_id'] for r in journal.records() if r['event'] == 'query_judge_failed'}
        if len(affected) > 3:
            journal.append('b3_failed_query_limit_exceeded', query_id=qid, affected_queries=sorted(affected), limit=3)
            raise RuntimeError('More than three queries have a failed judge; stop run')
    for pair in panel:
        journal.append('panel_pair', **pair)
    journal.append('query_complete', query_id=qid, pool_size=len(pool), failed_judges=failed_models)

def smoke_verified(journal, qid):
    rows = journal.records()
    if not any((r['event'] == 'query_complete' and r['query_id'] == qid for r in rows)):
        raise ValueError('Smoke query is incomplete')
    started = [r for r in rows if r['event'] == 'call_started' and r.get('parent_id') == qid]
    finished = [r for r in rows if r['event'] == 'call_finished' and r.get('parent_id') == qid]
    expected_providers = Counter({'OpenAI': 2, 'DeepSeek': 1, 'OpenRouter': 2})
    if Counter((r['provider'] for r in started)) != expected_providers or Counter((r['provider'] for r in finished)) != expected_providers or {r['call_id'] for r in started} != {r['call_id'] for r in finished} or any((r.get('cost_usd') is None or r.get('input_tokens') is None or r.get('output_tokens') is None for r in finished)):
        raise ValueError('Smoke requires complete embedding and judge cost records')
    calls = [r for r in rows if r['event'] == 'call_finished' and r.get('parent_id') == qid and (r.get('provider') in ('DeepSeek', 'OpenRouter'))]
    if len(calls) != 3:
        raise ValueError('Smoke requires three judge responses')
    deepseek = next((r for r in calls if r['provider'] == 'DeepSeek'))
    kimi = next((r for r in calls if r.get('model_id') == MODELS['kimi'].model_id))
    deepseek_request = next((r for r in started if r['call_id'] == deepseek['call_id']))
    thinking = ((deepseek_request.get('settings') or {}).get('extra_body') or {}).get('thinking')
    if thinking != {'type': 'disabled'} or deepseek.get('reasoning_content_present'):
        raise ValueError('DeepSeek non-thinking request/content gate failed')
    reasoning_tokens = deepseek.get('reasoning_tokens')
    if reasoning_tokens is None:
        if deepseek['output_tokens'] > 1000:
            raise ValueError('DeepSeek missing reasoning count exceeds 1000 completion tokens')
    elif reasoning_tokens != 0:
        raise ValueError('DeepSeek reported nonzero reasoning tokens')
    if kimi.get('served_by_provider') != 'Novita' or kimi.get('reasoning_content_present'):
        raise ValueError('Kimi provider or non-thinking gate failed')
    if any((r['provider'] == 'OpenRouter' and (not r.get('served_by_provider')) for r in calls)):
        raise ValueError('OpenRouter serving provider missing')
    if len([r for r in rows if r['event'] == 'judge_valid' and r['query_id'] == qid]) != 3:
        raise ValueError('Smoke does not have three valid verdict sets')
    return dict(query_id=qid, deepseek_reasoning_tokens=reasoning_tokens, deepseek_reasoning_gate='explicit_zero' if reasoning_tokens == 0 else 'missing_count_nonthinking_controls', kimi_provider='Novita', all_three_verdict_sets_valid=True, pool_size=next((r['pool_size'] for r in rows if r['event'] == 'query_complete' and r['query_id'] == qid)))

def costs(journal):
    rows = journal.records()
    result = {}
    for provider in CAPS:
        started = [r for r in rows if r['event'] == 'call_started' and r['provider'] == provider]
        finished = [r for r in rows if r['event'] == 'call_finished' and r.get('provider') == provider]
        unknown = len(started) - sum((r.get('cost_usd') is not None for r in finished))
        result[provider] = dict(calls_started=len(started), calls_finished=len(finished), usage_priced_usd=round(sum((r['cost_usd'] for r in finished if r.get('cost_usd') is not None)), 9), unknown_cost_calls=unknown, cap_usd=CAPS[provider], reserved_usd=round(sum((r['reserved_usd'] for r in rows if r['event'] == 'budget_reserved' and r['provider'] == provider)), 9))
    return result

def execute(root, output, phase):
    from scripts.retrieval_testset_stage_b_snapshot import check
    root, output = (Path(root), Path(output))
    if phase not in ('smoke', 'remaining'):
        raise ValueError('Stage B phase must be smoke or remaining')
    if phase == 'smoke' and output.exists():
        raise FileExistsError(output)
    if phase == 'remaining' and (not output.exists()):
        raise FileNotFoundError(output)
    if not output.resolve().is_relative_to((root / 'eval/retrieval_testset').resolve()):
        raise ValueError('Stage B output must remain under retrieval_testset')
    snapshot = check()
    manifest, development = load_frozen(root)
    _, documents, source_snapshot = load_g2(root)
    if source_snapshot != dict(chunks_sha256=snapshot['chunks_sha256'], graph_sha256=snapshot['graph_sha256']):
        raise ValueError('Stage B corpus differs from snapshot check')
    if phase == 'smoke':
        output.mkdir(parents=True, exist_ok=False)
        (output / 'snapshot.json').write_text(json.dumps(snapshot, indent=2) + '\n', encoding='utf-8')
        config = dict(stage='B', query_set_sha256=QUERY_SET_HASH, freeze_sha256=FREEZE_HASH, development_query_ids=[q['query_id'] for q in development], seed=SEED, caps=CAPS, embedding_model='text-embedding-3-small', judge_models=[MODELS[k].model_id for k in ('deepseek', 'kimi', 'llama')], judge_prompt_version=JUDGE_PROMPT_VERSION, judge_prompt_sha256=digest(JUDGE_PROMPT), temperature=0, max_judge_output_tokens=2048, kimi_provider='Novita', openrouter_fallbacks=False)
        (output / 'config.json').write_text(json.dumps(config, indent=2) + '\n', encoding='utf-8')
    else:
        config = json.loads((output / 'config.json').read_text(encoding='utf-8'))
        if config['query_set_sha256'] != QUERY_SET_HASH or config['freeze_sha256'] != FREEZE_HASH or config['development_query_ids'] != [q['query_id'] for q in development]:
            raise ValueError('Stage B configuration changed after smoke')
    journal = Journal(output / 'stage_b_trace.jsonl')
    budget = Budget(journal, CAPS)
    rows = journal.records()
    if phase == 'smoke':
        if rows:
            raise ValueError('Smoke output journal unexpectedly exists')
        journal.append('stage_b_started', caps=CAPS, query_set_sha256=QUERY_SET_HASH, freeze_sha256=FREEZE_HASH, development_count=16)
        subset = development[:1]
    else:
        if journal.incomplete_calls():
            raise ValueError('Stage B has incomplete provider calls; no automatic rerun')
        done = [r['query_id'] for r in rows if r['event'] == 'query_complete']
        if done != [development[0]['query_id']] or not any((r['event'] == 'smoke_verified' for r in rows)):
            raise ValueError('Smoke is not the sole complete query; no automatic rerun')
        if any((r['event'] in ('query_started', 'query_failed') and r['query_id'] != development[0]['query_id'] for r in rows)):
            raise ValueError('Remaining run previously started; manual audit needed')
        previous = json.loads((output / 'snapshot.json').read_text(encoding='utf-8'))
        if previous != snapshot:
            raise ValueError('Live snapshot changed after smoke')
        journal.append('remaining_started', count=15)
        subset = development[1:]
    engine = None
    try:
        engine, clients = make_clients(root, journal, budget)
        if set(engine.node_ids) != set(documents) or engine.embed_model != 'text-embedding-3-small':
            raise ValueError('RetrievalEngine corpus/model does not match frozen snapshot')
        bm25 = BM25(documents)
        for query in subset:
            run_one(query, engine, bm25, documents, clients, journal)
            if phase == 'smoke':
                verified = smoke_verified(journal, query['query_id'])
                journal.append('smoke_verified', **verified)
                (output / 'smoke.json').write_text(json.dumps(verified, indent=2) + '\n', encoding='utf-8')
    finally:
        if engine is not None:
            engine.close()
        (output / 'costs.json').write_text(json.dumps(costs(journal), indent=2) + '\n', encoding='utf-8')
    if phase == 'smoke':
        return dict(phase='smoke', smoke=json.loads((output / 'smoke.json').read_text(encoding='utf-8')), costs=costs(journal))
    return finalize_development(output, journal, development, documents)

def finalize_development(output, journal, development, documents):
    output = Path(output)
    rows = journal.records()
    completed = [r['query_id'] for r in rows if r['event'] == 'query_complete']
    if completed != [q['query_id'] for q in development]:
        raise ValueError('Development run did not complete all 16 fixed queries')
    panel = [r for r in rows if r['event'] == 'panel_pair']
    runs = {system: {r['query_id']: r['runs'][system] for r in rows if r['event'] == 'retrieval_finished'} for system in ('hybrid', 'embedding', 'bm25')}
    (output / 'development_runs_internal.json').write_text(json.dumps(runs, indent=2) + '\n', encoding='utf-8')
    (output / 'panel_internal.jsonl').write_text(''.join((canonical(p) + '\n' for p in panel)), encoding='utf-8')
    mapping = export_audit(output / 'development_audit.csv', panel, development, documents, SEED)
    (output / 'audit_identity_internal.json').write_text(json.dumps(mapping, indent=2) + '\n', encoding='utf-8')
    repair_events = [r for r in rows if r['event'] in ('judge_repair_needed', 'judge_repair_started', 'judge_repair_succeeded', 'judge_repair_failed', 'judge_repair_provider_failed', 'judge_unresolved', 'query_judge_failed')]
    (output / 'b3_repair_log.jsonl').write_text(''.join((canonical(r) + '\n' for r in repair_events)), encoding='utf-8')
    retry_events = [r for r in rows if r['event'] in ('network_retry', 'http_retry', 'b3_network_retry_resumed', 'http_retry_resume_started')]
    (output / 'network_retry_log.jsonl').write_text(''.join((canonical(r) + '\n' for r in retry_events)), encoding='utf-8')
    affected = sorted({r['query_id'] for r in repair_events if r['event'] == 'judge_repair_started'})
    failed_queries = sorted({r['query_id'] for r in repair_events if r['event'] == 'query_judge_failed'})
    by_judge = {}
    for model_id in [MODELS[k].model_id for k in ('deepseek', 'kimi', 'llama')]:
        model_events = [r for r in repair_events if r.get('model_id') == model_id]
        by_judge[model_id] = dict(repair_calls=sum((r['event'] == 'judge_repair_started' for r in model_events)), successful_repairs=sum((r['event'] == 'judge_repair_succeeded' for r in model_events)), failed_repairs=sum((r['event'] == 'judge_repair_failed' for r in model_events)), affected_queries=sorted({r['query_id'] for r in model_events if r['event'] == 'judge_repair_started'}), failed_queries=sorted({r['query_id'] for r in model_events if r['event'] == 'judge_unresolved'}))
    report = dict(status='development_complete_pending_human_audit', development_queries=16, judged_pairs=len(panel), audit_rows=mapping['n'], b3=dict(repair_calls=sum((r['event'] == 'judge_repair_started' for r in rows)), successful_repairs=sum((r['event'] == 'judge_repair_succeeded' for r in rows)), failed_repairs=sum((r['event'] == 'judge_repair_failed' for r in rows)), affected_queries=affected, failed_judge_queries=failed_queries, by_judge=by_judge), retries=dict(network=sum((r['event'] == 'network_retry' for r in rows)), http=sum((r['event'] == 'http_retry' for r in rows)), affected_queries=sorted({r['parent_id'] for r in retry_events if r['event'] in ('network_retry', 'http_retry')})), costs=costs(journal), metrics_computed=False, generated_utc=datetime.now(timezone.utc).isoformat())
    (output / 'stage_b_report_internal.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    journal.append('stage_b_complete', development_queries=16, audit_rows=mapping['n'], metrics_computed=False)
    return report

def resume_b3(root, output):
    """Continue the single approved partial development run; never replay paid calls."""
    from scripts.retrieval_testset_stage_b_snapshot import check
    root, output = (Path(root), Path(output))
    if not output.resolve().is_relative_to((root / 'eval/retrieval_testset').resolve()):
        raise ValueError('Stage B output must remain under retrieval_testset')
    snapshot = check()
    _, development = load_frozen(root)
    _, documents, source_snapshot = load_g2(root)
    if source_snapshot != dict(chunks_sha256=snapshot['chunks_sha256'], graph_sha256=snapshot['graph_sha256']):
        raise ValueError('Stage B corpus differs from snapshot check')
    config = json.loads((output / 'config.json').read_text(encoding='utf-8'))
    if config['query_set_sha256'] != QUERY_SET_HASH or config['freeze_sha256'] != FREEZE_HASH or config['caps'] != CAPS or (config['development_query_ids'] != [q['query_id'] for q in development]) or (config['judge_models'] != [MODELS[k].model_id for k in ('deepseek', 'kimi', 'llama')]) or (config['judge_prompt_version'] != JUDGE_PROMPT_VERSION) or (config['judge_prompt_sha256'] != digest(JUDGE_PROMPT)) or (json.loads((output / 'snapshot.json').read_text(encoding='utf-8')) != snapshot):
        raise ValueError('B-3 resume configuration or snapshot changed')
    journal = Journal(output / 'stage_b_trace.jsonl')
    rows = journal.records()
    if journal.incomplete_calls() or any((r['event'] in ('provider_mismatch', 'provider_unverified', 'reasoning_mode_violation', 'cost_record_incomplete', 'stage_b_complete') for r in rows)):
        raise ValueError('B-3 resume trace contains an incomplete or unsafe prior attempt')
    prior_resumes = [r for r in rows if r['event'] == 'b3_resume_started']
    if len(prior_resumes) != 1:
        raise ValueError('Expected exactly one recorded B-3 resume attempt')
    retry_starts = [r for r in rows if r['event'] == 'call_started' and r.get('prompt_version') == REPAIR_PROMPT_VERSION]
    retry_failures = [r for r in rows if r['event'] == 'call_failed' and r.get('call_id') in {s['call_id'] for s in retry_starts}]
    if len(retry_starts) != 1 or len(retry_failures) != 1 or retry_failures[0].get('error_type') not in ('APIConnectionError', 'APITimeoutError') or any((r['event'] == 'call_finished' and r.get('call_id') == retry_starts[0]['call_id'] for r in rows)) or (retry_starts[0].get('model_id') != MODELS['llama'].model_id) or (retry_starts[0].get('parent_id') != 'Q-KA03-T4-2') or (len([r for r in rows if r['event'] == 'judge_repair_provider_failed']) != 1):
        raise ValueError('Recorded B-3 repair is not an eligible no-response network retry')
    completed = [r['query_id'] for r in rows if r['event'] == 'query_complete']
    started = [r['query_id'] for r in rows if r['event'] == 'query_started']
    pending = development[3]
    if completed != [q['query_id'] for q in development[:3]] or started != [q['query_id'] for q in development[:4]] or [r['query_id'] for r in rows if r['event'] == 'query_failed'] != [pending['query_id']] or (not any((r['event'] == 'smoke_verified' for r in rows))) or (not any((r['event'] == 'remaining_started' for r in rows))):
        raise ValueError('B-3 resume requires exactly the recorded Q-KA03-T4-2 failure')
    retrieved = [r for r in rows if r['event'] == 'retrieval_finished' and r['query_id'] == pending['query_id']]
    if len(retrieved) != 1 or pending['query_id'] != 'Q-KA03-T4-2':
        raise ValueError('B-3 pending retrieval is not the approved case')
    pool = retrieved[0]['pool']
    original_starts = [r for r in rows if r['event'] == 'call_started' and r.get('parent_id') == pending['query_id'] and (r.get('model_id') in config['judge_models']) and (r.get('prompt_version') == JUDGE_PROMPT_VERSION)]
    original_call_ids = {r['call_id'] for r in original_starts}
    original_finishes = [r for r in rows if r['event'] == 'call_finished' and r.get('parent_id') == pending['query_id'] and (r.get('call_id') in original_call_ids)]
    if len(original_starts) != 3 or len(original_finishes) != 3 or {r['call_id'] for r in original_starts} != {r['call_id'] for r in original_finishes}:
        raise ValueError('B-3 resume requires exactly three completed original judges')
    prior_calls = {}
    for start in original_starts:
        finish = next((r for r in original_finishes if r['call_id'] == start['call_id']))
        if finish.get('cost_usd') is None or finish.get('input_tokens') is None or finish.get('output_tokens') is None or (start.get('prompt_version') != JUDGE_PROMPT_VERSION):
            raise ValueError('Original judge trace has incomplete cost or prompt data')
        prior_calls[start['model_id']] = dict(call_id=start['call_id'], prompt_sha256=start['prompt_sha256'], prompt_version=start['prompt_version'], raw_output=finish['raw_output'])
    if set(prior_calls) != set(config['judge_models']):
        raise ValueError('Original judge models differ from frozen panel')
    missing = inspect_partial_verdicts(prior_calls[MODELS['llama'].model_id]['raw_output'], pool)
    if len(pool) != 21 or len(missing['missing']) != 1 or missing['duplicate'] or missing['unknown'] or (missing['issues'] != ['missing']):
        raise ValueError('Recorded Llama verdict does not match the approved B-3 repair case')
    for provider, detail in costs(journal).items():
        expected_unknown = 1 if provider == 'OpenRouter' else 0
        if detail['unknown_cost_calls'] != expected_unknown or detail['reserved_usd'] > CAPS[provider]:
            raise ValueError('Prior Stage B provider cost is incomplete or above cap')
    journal.append('b3_network_retry_resumed', query_id=pending['query_id'], failed_repair_call_id=retry_starts[0]['call_id'], retry_number=1, checkpoint_after_completed=4)
    budget = Budget(journal, CAPS)
    engine = None
    try:
        engine, clients = make_clients(root, journal, budget)
        if set(engine.node_ids) != set(documents) or engine.embed_model != EMBED_MODEL.model_id:
            raise ValueError('RetrievalEngine corpus/model differs from frozen snapshot')
        try:
            journal.append('query_resumed', query_id=pending['query_id'], reused_original_judge_calls=True)
            panel, failed_models = judge_query_b3(pending, pool, documents, clients, SEED, prior_calls=prior_calls, retry_prior_repair={MODELS['llama'].model_id: dict(call_id=retry_starts[0]['call_id'], prompt_sha256=retry_starts[0]['prompt_sha256'])}, stop_on_repair_failure=True)
            record_panel(pending, pool, panel, failed_models, journal)
            journal.append('checkpoint_reached', completed_queries=4, last_query_id=pending['query_id'])
        except Exception as exc:
            journal.append('query_resume_failed', query_id=pending['query_id'], error_type=type(exc).__name__)
            raise
    finally:
        if engine is not None:
            engine.close()
        (output / 'costs.json').write_text(json.dumps(costs(journal), indent=2) + '\n', encoding='utf-8')
    return dict(status='checkpoint', completed_queries=4, costs=costs(journal))

def continue_checkpoint(root, output, from_completed):
    """Run only the next four approved development queries."""
    from scripts.retrieval_testset_stage_b_snapshot import check
    root, output = (Path(root), Path(output))
    if from_completed not in (4, 8, 12):
        raise ValueError('Checkpoint continuation must start at 4, 8, or 12')
    target_completed = from_completed + 4
    if not output.resolve().is_relative_to((root / 'eval/retrieval_testset').resolve()):
        raise ValueError('Stage B output must remain under retrieval_testset')
    snapshot = check()
    _, development = load_frozen(root)
    _, documents, source_snapshot = load_g2(root)
    if source_snapshot != dict(chunks_sha256=snapshot['chunks_sha256'], graph_sha256=snapshot['graph_sha256']):
        raise ValueError('Stage B corpus differs from snapshot check')
    config = json.loads((output / 'config.json').read_text(encoding='utf-8'))
    if config['query_set_sha256'] != QUERY_SET_HASH or config['freeze_sha256'] != FREEZE_HASH or config['caps'] != CAPS or (config['development_query_ids'] != [q['query_id'] for q in development]) or (config['judge_models'] != [MODELS[k].model_id for k in ('deepseek', 'kimi', 'llama')]) or (config['judge_prompt_version'] != JUDGE_PROMPT_VERSION) or (config['judge_prompt_sha256'] != digest(JUDGE_PROMPT)) or (json.loads((output / 'snapshot.json').read_text(encoding='utf-8')) != snapshot):
        raise ValueError('Stage B checkpoint configuration or snapshot changed')
    journal = Journal(output / 'stage_b_trace.jsonl')
    rows = journal.records()
    if journal.incomplete_calls() or any((r['event'] in ('provider_mismatch', 'provider_unverified', 'reasoning_mode_violation', 'cost_record_incomplete', 'stage_b_complete', 'judge_repair_failed', 'b3_failed_query_limit_exceeded') for r in rows)):
        raise ValueError('Stage B trace contains an incomplete or unsafe call')
    completed = [r['query_id'] for r in rows if r['event'] == 'query_complete']
    started = [r['query_id'] for r in rows if r['event'] == 'query_started']
    checkpoints = [r for r in rows if r['event'] == 'checkpoint_reached']
    failed_calls = [r for r in rows if r['event'] == 'call_failed']
    if completed != [q['query_id'] for q in development[:from_completed]] or started != completed or len(checkpoints) != from_completed // 4 or ([r.get('completed_queries') for r in checkpoints] != list(range(4, from_completed + 1, 4))) or any((r.get('last_query_id') != development[r['completed_queries'] - 1]['query_id'] for r in checkpoints)) or (not any((r['event'] == 'judge_repair_succeeded' and r.get('query_id') == development[3]['query_id'] for r in rows))):
        raise ValueError('Stage B is not at the requested approved checkpoint')

    def eligible_failure(row):
        status = row.get('status_code')
        return row.get('no_response') is True or (row.get('no_response') is None and row.get('error_type') in ('APIConnectionError', 'APITimeoutError')) or status == 429 or (isinstance(status, int) and 500 <= status <= 599) or (row.get('error_type') == 'RateLimitError' and row.get('no_response') is False)
    if any((not eligible_failure(r) for r in failed_calls)):
        raise ValueError('A failed provider call was not eligible for retry')
    retry_sources = {r.get('previous_call_id') for r in rows if r['event'] in ('network_retry', 'http_retry')}
    if any((r['call_id'] not in retry_sources for r in failed_calls)):
        raise ValueError('A failed provider call was not followed by an approved retry')
    finished = [r for r in rows if r['event'] == 'call_finished']
    if any((r.get('cost_usd') is None or r.get('input_tokens') is None or r.get('output_tokens') is None for r in finished)):
        raise ValueError('A completed provider call has incomplete accounting')
    for provider, detail in costs(journal).items():
        expected_unknown = sum((r.get('provider') == provider for r in failed_calls))
        if detail['unknown_cost_calls'] != expected_unknown or detail['reserved_usd'] > CAPS[provider]:
            raise ValueError('Stage B cost record or cap changed')
    budget = Budget(journal, CAPS)
    engine = None
    try:
        engine, clients = make_clients(root, journal, budget)
        if set(engine.node_ids) != set(documents) or engine.embed_model != EMBED_MODEL.model_id:
            raise ValueError('RetrievalEngine corpus/model differs from frozen snapshot')
        journal.append('checkpoint_continued', from_completed=from_completed, target_completed=target_completed, approved_query_count=4)
        bm25 = BM25(documents)
        for query in development[from_completed:target_completed]:
            run_one(query, engine, bm25, documents, clients, journal)
        journal.append('checkpoint_reached', completed_queries=target_completed, last_query_id=development[target_completed - 1]['query_id'])
    finally:
        if engine is not None:
            engine.close()
        (output / 'costs.json').write_text(json.dumps(costs(journal), indent=2) + '\n', encoding='utf-8')
    if target_completed == 16:
        return finalize_development(output, journal, development, documents)
    return dict(status='checkpoint', completed_queries=target_completed, costs=costs(journal))

def resume_http_429_at_query_10(root, output):
    """Reuse completed query-10 work, retry its 429 Llama call, stop at 12/16."""
    from scripts.retrieval_testset_stage_b_snapshot import check
    root, output = (Path(root), Path(output))
    if not output.resolve().is_relative_to((root / 'eval/retrieval_testset').resolve()):
        raise ValueError('Stage B output must remain under retrieval_testset')
    snapshot = check()
    _, development = load_frozen(root)
    _, documents, source_snapshot = load_g2(root)
    if source_snapshot != dict(chunks_sha256=snapshot['chunks_sha256'], graph_sha256=snapshot['graph_sha256']):
        raise ValueError('Stage B corpus differs from snapshot check')
    config = json.loads((output / 'config.json').read_text(encoding='utf-8'))
    if config['query_set_sha256'] != QUERY_SET_HASH or config['freeze_sha256'] != FREEZE_HASH or config['caps'] != CAPS or (config['development_query_ids'] != [q['query_id'] for q in development]) or (config['judge_models'] != [MODELS[k].model_id for k in ('deepseek', 'kimi', 'llama')]) or (config['judge_prompt_version'] != JUDGE_PROMPT_VERSION) or (config['judge_prompt_sha256'] != digest(JUDGE_PROMPT)) or (json.loads((output / 'snapshot.json').read_text(encoding='utf-8')) != snapshot):
        raise ValueError('Stage B configuration or snapshot changed')
    journal = Journal(output / 'stage_b_trace.jsonl')
    rows = journal.records()
    if journal.incomplete_calls() or any((r['event'] in ('provider_mismatch', 'provider_unverified', 'reasoning_mode_violation', 'cost_record_incomplete', 'stage_b_complete', 'judge_repair_failed', 'b3_failed_query_limit_exceeded', 'http_retry_resume_started') for r in rows)):
        raise ValueError('Stage B trace contains an incomplete or unsafe attempt')
    pending = development[9]
    completed = [r['query_id'] for r in rows if r['event'] == 'query_complete']
    started = [r['query_id'] for r in rows if r['event'] == 'query_started']
    checkpoints = [r.get('completed_queries') for r in rows if r['event'] == 'checkpoint_reached']
    if completed != [q['query_id'] for q in development[:9]] or started != [q['query_id'] for q in development[:10]] or checkpoints != [4, 8] or (pending['query_id'] != 'Q-KA05-T1-4') or ([r['query_id'] for r in rows if r['event'] == 'query_failed'] != [development[3]['query_id'], pending['query_id']]):
        raise ValueError('Stage B is not at the recorded query-10 HTTP 429 stop')
    retrieved = [r for r in rows if r['event'] == 'retrieval_finished' and r['query_id'] == pending['query_id']]
    if len(retrieved) != 1:
        raise ValueError('Query-10 retrieval record missing or duplicated')
    pool = retrieved[0]['pool']
    starts = [r for r in rows if r['event'] == 'call_started' and r.get('parent_id') == pending['query_id'] and (r.get('prompt_version') == JUDGE_PROMPT_VERSION) and (r.get('model_id') in config['judge_models'])]
    if len(starts) != 3 or {r['model_id'] for r in starts} != set(config['judge_models']):
        raise ValueError('Query-10 judge calls differ from frozen panel')
    judge_call_ids = {r['call_id'] for r in starts}
    finishes = {r['call_id']: r for r in rows if r['event'] == 'call_finished' and r.get('call_id') in judge_call_ids}
    failures = {r['call_id']: r for r in rows if r['event'] == 'call_failed' and r.get('call_id') in judge_call_ids}
    llama_start = next((r for r in starts if r['model_id'] == MODELS['llama'].model_id))
    llama_failure = failures.get(llama_start['call_id'])
    if len(finishes) != 2 or len(failures) != 1 or llama_start['call_id'] in finishes or (llama_failure is None) or (llama_failure.get('error_type') != 'RateLimitError') or (llama_failure.get('no_response') is not False) or any((r['event'] == 'http_retry' for r in rows)):
        raise ValueError('Query-10 Llama call is not the recorded verdict-free HTTP 429')
    prior_calls = {}
    for start in starts:
        if start['model_id'] == MODELS['llama'].model_id:
            continue
        finish = finishes.get(start['call_id'])
        if finish is None or any((finish.get(k) is None for k in ('cost_usd', 'input_tokens', 'output_tokens', 'raw_output'))):
            raise ValueError('Query-10 prior judge receipt is incomplete')
        prior_calls[start['model_id']] = dict(call_id=start['call_id'], prompt_sha256=start['prompt_sha256'], prompt_version=start['prompt_version'], raw_output=finish['raw_output'])
    if set(prior_calls) != {MODELS['deepseek'].model_id, MODELS['kimi'].model_id}:
        raise ValueError('Query-10 valid prior judge calls are missing')
    all_failed = [r for r in rows if r['event'] == 'call_failed']
    if len(all_failed) != 2 or all_failed[-1]['call_id'] != llama_start['call_id']:
        raise ValueError('An additional provider call failed before HTTP retry')
    for provider, detail in costs(journal).items():
        expected_unknown = 2 if provider == 'OpenRouter' else 0
        if detail['unknown_cost_calls'] != expected_unknown or detail['reserved_usd'] > CAPS[provider]:
            raise ValueError('Prior Stage B cost record or cap changed')
    journal.append('http_retry_resume_started', query_id=pending['query_id'], previous_call_id=llama_start['call_id'], status_code=429, retry_after_known=False, reason='legacy 429 response header not recorded', checkpoint_after_completed=12)
    budget = Budget(journal, CAPS)
    engine = None
    try:
        engine, clients = make_clients(root, journal, budget)
        if set(engine.node_ids) != set(documents) or engine.embed_model != EMBED_MODEL.model_id:
            raise ValueError('RetrievalEngine corpus/model differs from frozen snapshot')
        try:
            journal.append('query_resumed', query_id=pending['query_id'], reused_retrieval=True, reused_judge_models=list(prior_calls))
            panel, failed_models = judge_query_b3(pending, pool, documents, clients, SEED, prior_calls=prior_calls, retry_prior_initial={MODELS['llama'].model_id: dict(call_id=llama_start['call_id'], prompt_sha256=llama_start['prompt_sha256'], retry_kind='http_status', status_code=429, retry_after_seconds=None)}, stop_on_repair_failure=True)
            record_panel(pending, pool, panel, failed_models, journal)
        except Exception as exc:
            journal.append('query_resume_failed', query_id=pending['query_id'], error_type=type(exc).__name__)
            raise
        bm25 = BM25(documents)
        for query in development[10:12]:
            run_one(query, engine, bm25, documents, clients, journal)
        journal.append('checkpoint_reached', completed_queries=12, last_query_id=development[11]['query_id'])
    finally:
        if engine is not None:
            engine.close()
        (output / 'costs.json').write_text(json.dumps(costs(journal), indent=2) + '\n', encoding='utf-8')
    return dict(status='checkpoint', completed_queries=12, costs=costs(journal))
