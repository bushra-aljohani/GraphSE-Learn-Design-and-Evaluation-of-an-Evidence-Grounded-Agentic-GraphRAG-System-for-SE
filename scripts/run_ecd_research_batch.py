"""Offline ECD research batch (research mode only).

Dry run by default: plans paths, model calls and a cost ceiling with NO model
call. ``--execute`` runs the pipeline under a hard budget cap and writes
research outputs to ``assessment/ecd_research/<run_id>/``; nothing is written
to the student question bank, and nothing is served by Quiz Me.

    python -m scripts.run_ecd_research_batch --sample                 # G6 sample plan
    python -m scripts.run_ecd_research_batch --sample --execute --max-usd 3 --run-id g6-dev-1
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from agents import item_judge_agent, mcq_agent
from assessment.ecd_evidence import expand_concept
from assessment.ecd_pipeline import MAX_ITEM_ATTEMPTS, MAX_SPEC_ATTEMPTS, Pipeline, legacy_citations, run_legacy_baseline
from eval import cost_ledger
OUT = ROOT / 'assessment/ecd_research'
STRATA = ('rich', 'expandable', 'sparse', 'insufficient')
KAS = ('KA03', 'KA04', 'KA05')
OUTPUT_TOKENS = {'spec': 450, 'item': 300, 'judge': 450, 'judge_v4': 800}
CHARS_PER_TOKEN = 4

def select_sample(pipeline: Pipeline, per_cell: int=2, seed: str='g6-dev-v1', exclude=frozenset(), strata=STRATA) -> list[str]:
    """Deterministic stratified sample: ``per_cell`` concepts for each KA x
    stratum, never the nine reviewed concepts (added separately) or ``exclude``."""
    cells: dict[tuple[str, str], list[str]] = {}
    for cid, concept in pipeline.index.concepts.items():
        if cid in pipeline.reference_ids or cid in exclude:
            continue
        bundle = expand_concept(concept, pipeline.index)
        cells.setdefault((bundle.ka_id, bundle.stratum), []).append(cid)
    rank = lambda cid: hashlib.sha256(f'{seed}:{cid}'.encode()).hexdigest()
    return [cid for ka in KAS for stratum in strata for cid in sorted(cells.get((ka, stratum), []), key=rank)[:per_cell]]

def used_concepts(run_ids, out: Path=OUT) -> set[str]:
    """Every concept started in earlier research runs (development data)."""
    return {json.loads(l)['concept_id'] for r in run_ids for l in (out / r / 'results.jsonl').read_text(encoding='utf-8').splitlines()}

def _tokens(text: str) -> int:
    return len(text) // CHARS_PER_TOKEN + 1

def estimate(pipeline: Pipeline, concept_id: str, spec_source: str='auto', arm: str='ecd') -> dict:
    """Typical and worst-case calls and a cost ceiling for one concept, from
    prompt sizes and the pricing table. An estimate for budgeting, not a measurement."""
    concept = pipeline.index.concepts[concept_id]
    judge_model = item_judge_agent.ECD_JUDGE_MODEL if getattr(pipeline, 'design', 'knowledge-v3') == 'knowledge-v3' else os.environ.get('JUDGE_MODEL', 'deepseek-chat')
    author_rate, judge_rate = (cost_ledger.PRICING[mcq_agent.MODEL], cost_ledger.PRICING[judge_model])
    cost = lambda rate, tin, tout: (tin * rate[0] + tout * rate[1]) / 1000000
    if arm == 'legacy':
        evidence = json.dumps(legacy_citations(pipeline.index, concept_id))
        one = cost(author_rate, _tokens(mcq_agent.PROMPT + evidence), OUTPUT_TOKENS['item'])
        return {'path': 'legacy', 'typical_calls': 1, 'worst_calls': MAX_ITEM_ATTEMPTS, 'worst_usd': round(one * MAX_ITEM_ATTEMPTS, 6)}
    path = pipeline.path(concept_id, spec_source)
    if path in ('ineligible', 'mention_only'):
        return {'path': path, 'typical_calls': 0, 'worst_calls': 0, 'worst_usd': 0.0}
    bundle = expand_concept(concept, pipeline.index)
    sentences = pipeline.reviewed[concept_id].sentences if path == 'reviewed' else bundle.sentences
    evidence = json.dumps([s.model_dump() for s in sentences], ensure_ascii=False)
    knowledge = getattr(pipeline, 'design', 'knowledge-v3') == 'knowledge-v3'
    spec_prompt, item_prompt, judge_prompt, rubric = (mcq_agent.SPEC_PROMPT, mcq_agent.ECD_PROMPT, item_judge_agent.ECD_SYSTEM, item_judge_agent.ECD_RUBRIC) if knowledge else (mcq_agent.SPEC_PROMPT_V2, mcq_agent.ECD_PROMPT_V1, item_judge_agent.ECD_SYSTEM_V2, item_judge_agent.ECD_RUBRIC_V2)
    spec_in = _tokens(spec_prompt + evidence)
    item_in = _tokens(item_prompt + evidence) + OUTPUT_TOKENS['spec']
    judge_in = _tokens(judge_prompt + json.dumps(rubric) + evidence) + 2 * OUTPUT_TOKENS['item']
    spec_calls = 0 if path == 'reviewed' else MAX_SPEC_ATTEMPTS
    worst = spec_calls * cost(author_rate, spec_in + 200, OUTPUT_TOKENS['spec']) + MAX_ITEM_ATTEMPTS * cost(author_rate, item_in, OUTPUT_TOKENS['item']) + cost(judge_rate, judge_in, OUTPUT_TOKENS['judge_v4' if knowledge else 'judge'])
    return {'path': path, 'typical_calls': (0 if path == 'reviewed' else 1) + 2, 'worst_calls': spec_calls + MAX_ITEM_ATTEMPTS + 1, 'worst_usd': round(worst, 6)}

def trace_events(trace_id: str) -> list[dict]:
    if not cost_ledger.DB_PATH.exists():
        return []
    conn = sqlite3.connect(cost_ledger.DB_PATH.as_uri() + '?mode=ro', uri=True)
    try:
        return [json.loads(r[0]) for r in conn.execute("SELECT request_json FROM runs WHERE category='MCQTrace' AND ref_id=? ORDER BY id", (trace_id,))]
    finally:
        conn.close()

def run_batch(pipeline: Pipeline, concept_ids: list[str], *, max_usd: float, run_id: str, arms=('ecd',), spec_source: str='auto', out: Path=OUT) -> dict:
    """Execute under a hard cap: a concept starts only if the spend so far plus
    its worst-case ceiling stays within ``max_usd``. Unknown usage counts at its
    ceiling. Every start is accounted for, including failures and skips."""
    target = out / run_id
    if target.exists():
        raise ValueError(f'Refusing to reuse research output {target}')
    keys = {'OPENAI_API_KEY'} | ({'DEEPSEEK_API_KEY'} if 'ecd' in arms else set())
    missing = sorted((k for k in keys if not os.environ.get(k)))
    if missing:
        raise RuntimeError(f"Missing provider credentials: {', '.join(missing)}")
    target.mkdir(parents=True)
    spent, rows = (0.0, [])
    stopped = None
    out_file = (target / 'results.jsonl').open('w', encoding='utf-8')

    def keep(row):
        rows.append(row)
        out_file.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n')
        out_file.flush()
    for cid in concept_ids:
        for arm in arms:
            plan = estimate(pipeline, cid, spec_source, 'legacy' if arm == 'legacy' else 'ecd')
            row = {'run_id': run_id, 'concept_id': cid, 'arm': arm, 'planned': plan}
            if stopped is None and spent + plan['worst_usd'] > max_usd:
                stopped = 'budget'
            if stopped:
                keep({**row, 'status': f'skipped_{stopped}'})
                continue
            try:
                result = run_legacy_baseline(pipeline, cid) if arm == 'legacy' else pipeline.run(cid, spec_source=spec_source)
            except Exception as exc:
                result = {'status': 'failed', 'exception_type': type(exc).__name__, 'trace_id': getattr(exc, 'ecd_trace_id', None)}
            trace_id = result.get('trace_id')
            summary = cost_ledger.reconstruct_generation(trace_events(trace_id), trace_id) if trace_id and trace_events(trace_id) else None
            known = summary['known_cost_usd'] if summary else 0.0
            charged = known if summary and summary['cost_complete'] else max(known, plan['worst_usd'])
            spent += charged
            tokens = _tokens_used(trace_events(trace_id)) if trace_id else {}
            keep({**row, **result, 'trace_complete': bool(summary and summary['trace_complete']), 'stages': summary['stages'] if summary else None, 'known_cost_usd': known, 'charged_usd': charged, 'reported_tokens': tokens})
            if known > plan['worst_usd']:
                stopped = 'estimate_exceeded'
    out_file.close()
    report = {'run_id': run_id, 'finished_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'max_usd': max_usd, 'charged_usd': round(spent, 6), 'budget_stopped': bool(stopped), 'stop_reason': stopped, 'reported_tokens': _sum_tokens((r.get('reported_tokens') for r in rows)), 'cost_basis': 'token usage reported by the providers x the local pricing table; not a provider invoice', 'concepts': len(concept_ids), 'arms': list(arms), 'status_counts': _count(rows, 'status'), 'source_snapshot': pipeline.index.snapshot, 'note': 'Research outputs only; never served to students, never written to the question bank.'}
    (target / 'summary.json').write_text(json.dumps(report, indent=2, sort_keys=True), encoding='utf-8')
    return report

def _tokens_used(events: list[dict]) -> dict:
    """Provider-reported token usage per stage (missing usage stays counted as unknown)."""
    out: dict = {}
    for e in events:
        if e['event_type'] == 'attempt_finished' and e.get('provider_called'):
            row = out.setdefault(e.get('call_stage') or 'item', {'input_tokens': 0, 'output_tokens': 0, 'calls': 0, 'unknown_usage_calls': 0})
            row['calls'] += 1
            if e.get('input_tokens') is None or e.get('output_tokens') is None:
                row['unknown_usage_calls'] += 1
            else:
                row['input_tokens'] += e['input_tokens']
                row['output_tokens'] += e['output_tokens']
    return out

def _sum_tokens(items) -> dict:
    total: dict = {}
    for tokens in items:
        for stage, row in (tokens or {}).items():
            agg = total.setdefault(stage, {k: 0 for k in row})
            for k, v in row.items():
                agg[k] = agg.get(k, 0) + v
    return total

def load_provider_keys(root: Path=ROOT) -> dict[str, bool]:
    """Load ONLY the two provider keys from the project's .env into this process
    when the shell lacks them. Values are never printed, and nothing else (such as
    DATABASE_URL) is loaded, so research records stay in local storage."""
    wanted = ('OPENAI_API_KEY', 'DEEPSEEK_API_KEY')
    if any((not os.environ.get(k) for k in wanted)) and (root / '.env').exists():
        from dotenv import dotenv_values
        values = dotenv_values(root / '.env')
        for k in wanted:
            if not os.environ.get(k) and values.get(k):
                os.environ[k] = values[k]
    return {k: bool(os.environ.get(k)) for k in wanted}

def _count(rows, key):
    out: dict = {}
    for r in rows:
        out[f"{r['arm']}:{r.get(key)}"] = out.get(f"{r['arm']}:{r.get(key)}", 0) + 1
    return dict(sorted(out.items()))

def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--concepts', nargs='*', default=[])
    parser.add_argument('--sample', action='store_true', help='add the stratified G6 sample and the nine reviewed concepts')
    parser.add_argument('--per-cell', type=int, default=2)
    parser.add_argument('--seed', default='g6-dev-v1')
    parser.add_argument('--strata', nargs='+', default=list(STRATA), choices=list(STRATA))
    parser.add_argument('--exclude-runs', nargs='*', default=[], help='never sample concepts started in these runs')
    parser.add_argument('--no-reviewed', action='store_true', help='with --sample, leave out the nine reviewed concepts')
    parser.add_argument('--arms', nargs='+', default=['ecd'], choices=['ecd', 'legacy'])
    parser.add_argument('--spec-source', default='auto', choices=['auto', 'derive'])
    parser.add_argument('--design', default='knowledge-v3', choices=['knowledge-v3', 'application-v2'], help='knowledge-v3 (current, D1-D5) or the retired application-v2 design')
    parser.add_argument('--execute', action='store_true', help='make real model calls (needs --max-usd and --run-id)')
    parser.add_argument('--max-usd', type=float)
    parser.add_argument('--run-id')
    args = parser.parse_args(argv)
    pipeline = Pipeline(design=args.design)
    sample = select_sample(pipeline, args.per_cell, args.seed, used_concepts(args.exclude_runs), tuple(args.strata)) if args.sample else []
    ids = list(args.concepts) + ([] if args.no_reviewed or not args.sample else sorted(pipeline.reference_ids)) + sample
    ids = list(dict.fromkeys(ids))
    plans = [{'concept_id': c, 'arm': a, **estimate(pipeline, c, args.spec_source, 'legacy' if a == 'legacy' else 'ecd')} for c in ids for a in args.arms]
    print(json.dumps({'concepts': len(ids), 'planned_runs': len(plans), 'worst_calls': sum((p['worst_calls'] for p in plans)), 'typical_calls': sum((p['typical_calls'] for p in plans)), 'worst_usd': round(sum((p['worst_usd'] for p in plans)), 4), 'paths': _count([{'arm': p['arm'], 'status': p['path']} for p in plans], 'status')}, indent=2))
    if not args.execute:
        print('Dry run: no model calls were made.')
        return
    if args.max_usd is None or not args.run_id:
        raise SystemExit('--execute needs --max-usd and --run-id')
    if os.environ.get('DATABASE_URL'):
        raise SystemExit('Refusing to execute with DATABASE_URL set: G6 uses local research storage only')
    print(json.dumps({'provider_keys_present': load_provider_keys(), 'author_model': mcq_agent.MODEL, 'judge_model': os.environ.get('JUDGE_MODEL', 'deepseek-chat')}))
    print(json.dumps(run_batch(pipeline, ids, max_usd=args.max_usd, run_id=args.run_id, arms=tuple(args.arms), spec_source=args.spec_source), indent=2))
if __name__ == '__main__':
    main()
