"""Approved Stage A only: frozen-plan OpenAI query generation and blind review export."""
from __future__ import annotations
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from .core import validate_plan
from .dry_run import generator_model
from .generation import export_stage_a_csv, generate
from .providers import Budget, Journal, MODELS, TracedClient
PILOT_PLAN_SHA256 = '28407c689df8d9b2be632f60907b4cb6c463e15a233cb8deac84ea5cacb524bd'
PLAN_SHA256 = '6765e402499d4fc702120568d7b5e71249a1cfe967dc2ae6e722225abc1e8926'
SEED = 20261018
CAP_USD = 0.5

def input_token_bound(messages):
    """Offline upper bound: each text token consumes at least one UTF-8 byte."""
    return sum((len(m['content'].encode('utf-8')) + len(m['role'].encode('utf-8')) for m in messages)) + 256

def openai_provider(api_key):
    from openai import OpenAI
    sdk = OpenAI(api_key=api_key, max_retries=0, timeout=60)

    def complete(**kwargs):
        response = sdk.chat.completions.create(**kwargs)
        usage = response.usage
        if usage is None:
            raise RuntimeError('OpenAI response omitted usage; stop to protect cost cap')
        return dict(content=response.choices[0].message.content or '', id=response.id, model=response.model, usage=dict(prompt_tokens=usage.prompt_tokens, completion_tokens=usage.completion_tokens, completion_tokens_details=usage.completion_tokens_details.model_dump() if usage.completion_tokens_details else None))
    return complete

def stage_a_report(plan, journal, error=None):
    rows = journal.records()
    queries = [r for r in rows if r['event'] == 'query_accepted']
    started = [r for r in rows if r['event'] == 'call_started']
    finished = [r for r in rows if r['event'] == 'call_finished']
    failed = [r for r in rows if r['event'] == 'call_failed']
    counts = Counter(((q['ka'], q['type'], q['split']) for q in queries))
    attempted_ids = {r['query_id'] for r in rows if r['event'] == 'generation_attempt'}
    explicit_shortfall_ids = {r['query_id'] for r in rows if r['event'] == 'query_shortfall'}
    slots_by_id = {s['query_id']: s for s in plan['slots']}
    visited_ids = attempted_ids | explicit_shortfall_ids
    attempted_counts = Counter(((slots_by_id[q]['ka'], slots_by_id[q]['type'], slots_by_id[q]['split']) for q in visited_ids))
    shortage_counts = Counter(((slots_by_id[q]['ka'], slots_by_id[q]['type'], slots_by_id[q]['split']) for q in explicit_shortfall_ids))
    cells = []
    for item in plan['allocation_table']:
        for split in ('development', 'heldout'):
            expected = item[split]
            actual = counts[item['ka'], item['type'], split]
            key = (item['ka'], item['type'], split)
            cells.append(dict(KA=item['ka'], type=item['type'], split=split, expected=expected, actual=actual, exhausted=shortage_counts[key], not_attempted=expected - attempted_counts[key], remaining_to_target=expected - actual))
    costs = [r.get('cost_usd') for r in finished]
    unknown = len(started) - len([c for c in costs if c is not None])
    return dict(stage='A', seed=plan['seed'], plan_sha256=plan['plan_sha256'], model_id=MODELS['generator'].model_id, cap_usd=CAP_USD, generated=len(queries), expected=len(plan['slots']), by_split=dict(Counter((q['split'] for q in queries))), cells=cells, shortfalls=[r for r in rows if r['event'] == 'query_shortfall'], stopped_on_query_id=None if plan.get('generator_prompt_version') == 'retrieval-query-v1.2' else next(iter(sorted(explicit_shortfall_ids)), None), exhausted_query_ids=sorted(explicit_shortfall_ids), attempted_slots=len(visited_ids), unattempted_slots=len(plan['slots']) - len(visited_ids), generator_attempts=len(started), calls_finished=len(finished), calls_failed=len(failed), calls_incomplete=len(journal.incomplete_calls()), retry_prompt_version='retrieval-query-v1.2-retry-v1' if plan.get('generator_prompt_version') == 'retrieval-query-v1.2' else None, exact_repeat_rejections=sum((r['event'] == 'query_rejected' and r.get('repeat_not_counted') for r in rows)), name_leak_rejections=sum((r['event'] == 'query_rejected' and r.get('reason') == 'name_or_alias_leak' for r in rows)), all_rejections=dict(Counter((r['reason'] for r in rows if r['event'] == 'query_rejected'))), rejection_rules=dict(Counter((rule for r in rows if r['event'] == 'query_rejected' for rule in r['reason'].split(',')))), usage_priced_cost_usd=round(sum((c for c in costs if c is not None)), 9), unknown_cost_calls=unknown, actual_cost_usd=round(sum(costs), 9) if unknown == 0 else None, cost_basis='OpenAI reported token usage x published uncached tariff; provider invoice may differ for cached inputs', reserved_usd=round(sum((r['reserved_usd'] for r in rows if r['event'] == 'budget_reserved')), 9), structural_shortfall=plan.get('structural_shortfall'), status='complete' if len(queries) == len(plan['slots']) and error is None else 'shortfall' if any((r['event'] == 'query_shortfall' for r in rows)) else 'interrupted', error_type=type(error).__name__ if error else None, generated_utc=datetime.now(timezone.utc).isoformat())

def run_stage_a(root, plan_path, output_dir):
    root, plan_path, output_dir = (Path(root), Path(plan_path), Path(output_dir))
    if output_dir.exists():
        raise FileExistsError(f'Output already exists: {output_dir}')
    if not output_dir.resolve().is_relative_to((root / 'eval/retrieval_testset').resolve()):
        raise ValueError('Output must remain under eval/retrieval_testset')
    plan = json.loads(plan_path.read_text(encoding='utf-8'))
    validate_plan(plan)
    if plan['seed'] != SEED or plan['plan_sha256'] != PLAN_SHA256 or len(plan['slots']) != 50 or (plan.get('generator_prompt_version') != 'retrieval-query-v1.2'):
        raise ValueError('Frozen Stage A plan does not match approval')
    if generator_model(root) != MODELS['generator']:
        raise ValueError('Configured extractor model/tariff differs from frozen plan')
    from dotenv import dotenv_values
    key = os.environ.get('OPENAI_API_KEY') or dotenv_values(root / '.env').get('OPENAI_API_KEY')
    if not key:
        raise ValueError('OPENAI_API_KEY is unavailable')
    output_dir.mkdir(parents=True, exist_ok=False)
    journal = Journal(output_dir / 'stage_a_trace.jsonl')
    journal.append('stage_a_authorized', plan_sha256=PLAN_SHA256, seed=SEED, model_id=MODELS['generator'].model_id, cap_usd=CAP_USD, retry_prompt_version='retrieval-query-v1.2-retry-v1', restriction='OpenAI v1.2 query generation only; no retrieval or judging')
    client = TracedClient(MODELS['generator'], openai_provider(key), journal, mock=False, budget=Budget(journal, {'OpenAI': CAP_USD}), paid_stage_a=True, input_bound=input_token_bound)
    error = None
    try:
        generate(plan, client)
    except BaseException as exc:
        error = exc
        journal.append('stage_a_stopped', error_type=type(exc).__name__)
    finally:
        accepted = [r for r in journal.records() if r['event'] == 'query_accepted']
        export_stage_a_csv(output_dir / 'queries_for_review.csv', accepted, gold_names=plan['v11_gold_names'])
        report = stage_a_report(plan, journal, error)
        (output_dir / 'stage_a_report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        (output_dir / 'queries_internal.json').write_text(json.dumps(accepted, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    if error:
        raise error
    return report
