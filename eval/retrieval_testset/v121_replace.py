"""Researcher-approved Stage A review replacements; OpenAI generation only."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
from .core import normalized, validate_plan
from .dry_run import generator_model
from .generation import replace_flagged
from .providers import Budget, Journal, MODELS, TracedClient
from .stage_a import input_token_bound, openai_provider
from .v121 import REVIEW_SHORTFALL_ID, approve_review_shortfall
from .v121_freeze import REPLACED_IDS, freeze_final
PARENT_HASH = '6765e402499d4fc702120568d7b5e71249a1cfe967dc2ae6e722225abc1e8926'
PLAN_HASH = '4cf3650d48a781f2e791410c0d82887ab1e2ae5a7f93fc0c74925764ef5a3d8e'
CAP_USD = 0.5
REVIEW_REASONS = {'Q-KA05-T1-4': 'specialized heuristics is a source-sentence alias leaked by the query', 'Q-KA05-T2-4': 'domain testing techniques is a source-sentence alias leaked by the query', 'Q-KA05-T1-3': 'generic Testing gold; vague query; six-word source copy', 'Q-KA03-T1-3': 'definition slot was phrased as a comparison', 'Q-OOS-KA14-2': 'design objectives and trade-offs overlap pilot Software Design'}

def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def prepare(parent_path, original_path):
    parent_path, original_path = (Path(parent_path), Path(original_path))
    parent = json.loads(parent_path.read_text(encoding='utf-8'))
    original = json.loads(original_path.read_text(encoding='utf-8'))
    if parent['plan_sha256'] != PARENT_HASH or len(original) != 50:
        raise ValueError('Unexpected approved Stage A parent plan or collection')
    plan = approve_review_shortfall(parent)
    if plan['plan_sha256'] != PLAN_HASH:
        raise ValueError('Approved 49-slot plan hash changed')
    validate_plan(plan)
    original_by_id = {q['query_id']: q for q in original}
    if len(original_by_id) != 50 or set(original_by_id) != {s['query_id'] for s in parent['slots']}:
        raise ValueError('Original collection does not match the parent plan')
    if any((q['plan_sha256'] != PARENT_HASH or q.get('mock') for q in original)):
        raise ValueError('Original collection is not the approved paid Stage A output')
    queries = [{**original_by_id[s['query_id']], 'original_generation_plan_sha256': PARENT_HASH, 'plan_sha256': PLAN_HASH, 'replaced': False} for s in plan['slots']]
    used = {q['source_id'] for q in queries}
    next_sources = {}
    for query_id in REPLACED_IDS:
        old = next((q for q in queries if q['query_id'] == query_id))
        slot = next((s for s in plan['slots'] if s['query_id'] == query_id))
        queue = slot['candidate_queue']
        remainder = queue[queue.index(old['source_id']) + 1:]
        next_id = next((source_id for source_id in remainder if source_id not in used), None)
        if not next_id:
            raise ValueError(f'No unused same-cell replacement source for {query_id}')
        next_sources[query_id] = next_id
        used.add(next_id)
    return (plan, queries, next_sources)

def write_preflight(parent_path, original_path, output_dir):
    output_dir = Path(output_dir)
    if output_dir.exists():
        raise FileExistsError(output_dir)
    plan, queries, expected = prepare(parent_path, original_path)
    output_dir.mkdir(parents=True, exist_ok=False)
    (output_dir / 'source_plan.json').write_text(json.dumps(plan, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    decision = dict(status='pre_registered_before_replacement_calls', seed=plan['seed'], parent_plan_sha256=PARENT_HASH, plan_sha256=PLAN_HASH, query_count=49, development_count=16, heldout_count=33, removed=plan['review_shortfall'], structural_shortfall=plan['structural_shortfall'], replacement_ids=list(REPLACED_IDS), replacement_reasons=REVIEW_REASONS, next_unused_same_cell_sources=expected, original_queries_sha256=file_hash(original_path), stage_b_gate='researcher confirmation after complete 49-query freeze')
    (output_dir / 'preflight.json').write_text(json.dumps(decision, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    return decision

def replacement_report(journal, plan, expected, error=None):
    rows = journal.records()
    finished = [r for r in rows if r['event'] == 'call_finished']
    started = [r for r in rows if r['event'] == 'call_started']
    costs = [r.get('cost_usd') for r in finished]
    unknown = len(started) - sum((c is not None for c in costs))
    return dict(plan_sha256=plan['plan_sha256'], seed=plan['seed'], expected_next_sources=expected, approved_reasons=REVIEW_REASONS, replacements=[dict(query_id=r['query_id'], old_source_id=r['old_source_id'], new_source_id=r['new_source_id']) for r in rows if r['event'] == 'replacement_accepted'], shortfalls=[r for r in rows if r['event'] == 'replacement_shortfall'], calls_started=len(started), calls_finished=len(finished), incomplete_calls=len(journal.incomplete_calls()), rejections_by_rule=dict(Counter((reason for r in rows if r['event'] == 'query_rejected' for reason in r['reason'].split(',')))), usage_priced_cost_usd=round(sum((c for c in costs if c is not None)), 9), usage_cost_complete=unknown == 0, billed_cost_usd=None, unknown_cost_calls=unknown, cap_usd=CAP_USD, status='complete' if len([r for r in rows if r['event'] == 'replacement_accepted']) == 5 and error is None else 'incomplete', error_type=type(error).__name__ if error else None)

def run(root, parent_path, original_path, output_dir, *, provider=None, mock=False):
    root, output_dir = (Path(root), Path(output_dir))
    if output_dir.exists():
        raise FileExistsError(output_dir)
    if not mock and (not output_dir.resolve().is_relative_to((root / 'eval/retrieval_testset').resolve())):
        raise ValueError('Output must remain under eval/retrieval_testset')
    plan, queries, expected = prepare(parent_path, original_path)
    if generator_model(root) != MODELS['generator']:
        raise ValueError('Configured extractor model/tariff differs from frozen plan')
    if provider is None:
        from dotenv import dotenv_values
        key = os.environ.get('OPENAI_API_KEY') or dotenv_values(root / '.env').get('OPENAI_API_KEY')
        if not key:
            raise ValueError('OPENAI_API_KEY is unavailable')
        provider = openai_provider(key)
    output_dir.mkdir(parents=True, exist_ok=False)
    (output_dir / 'source_plan.json').write_text(json.dumps(plan, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    journal = Journal(output_dir / 'replacement_trace.jsonl')
    journal.append('replacement_batch_authorized', plan_sha256=PLAN_HASH, parent_plan_sha256=PARENT_HASH, seed=plan['seed'], removed_query_id=REVIEW_SHORTFALL_ID, review_reasons=REVIEW_REASONS, expected_next_sources=expected, model_id=MODELS['generator'].model_id, cap_usd=CAP_USD, restriction='five OpenAI query replacements only; no retrieval or judging')
    client = TracedClient(MODELS['generator'], provider, journal, mock=mock, budget=None if mock else Budget(journal, {'OpenAI': CAP_USD}), paid_stage_a=not mock, input_bound=input_token_bound if not mock else None)
    error = None
    try:
        for query_id in REPLACED_IDS:
            queries = replace_flagged(plan, queries, query_id, REVIEW_REASONS[query_id], client)
            accepted = next((q for q in queries if q['query_id'] == query_id))
            if not accepted.get('replaced') or accepted['source_id'] != expected[query_id]:
                raise RuntimeError(f'Approved one-source replacement failed: {query_id}')
            if normalized(accepted['query']) == normalized(next((q['query'] for q in json.loads(Path(original_path).read_text(encoding='utf-8')) if q['query_id'] == query_id))):
                raise RuntimeError(f'Replacement repeated original query: {query_id}')
    except BaseException as exc:
        error = exc
        journal.append('replacement_batch_stopped', error_type=type(exc).__name__)
    finally:
        report = replacement_report(journal, plan, expected, error)
        (output_dir / 'replacement_report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        (output_dir / 'queries_partial.json').write_text(json.dumps(queries, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    if error:
        raise error
    manifest = freeze_final(output_dir / 'freeze', plan, queries, original_queries_sha256=file_hash(original_path), replacement_trace_sha256=file_hash(output_dir / 'replacement_trace.jsonl'), review_reasons=REVIEW_REASONS)
    report['freeze_sha256'] = manifest['freeze_sha256']
    (output_dir / 'replacement_report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    return (report, manifest)
