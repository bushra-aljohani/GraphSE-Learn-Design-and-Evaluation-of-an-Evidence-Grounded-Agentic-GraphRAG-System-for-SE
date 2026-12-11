"""Export a G6 research run from its traces (offline; no model calls).

Writes into ``assessment/ecd_research/<run_id>/``:
- ``export.json``: every start (including failures, abstentions and skips), with
  the evidence, every specification candidate and its validator result, every
  model attempt (first attempts included: raw output, parse/validation outcome,
  tokens, cost, latency), the final item, the judge verdict and release record;
- ``questions.md``: the same, readable;
- ``review_blind.jsonl`` and ``review_key.json``: material for later blinded
  human review. Items get opaque review IDs and a seeded option order; the arm,
  answer key and judge verdict are only in the key file.
- ``metrics.json``: coverage and screening counts, kept separate from any
  semantic-quality claim.

    python -m scripts.export_ecd_research_run g6-dev-1 [more run ids ...]
"""
from __future__ import annotations
import hashlib
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from eval import cost_ledger
from scripts.run_ecd_research_batch import OUT, trace_events

def _attempts(rows):
    out = []
    for start in (e for e in rows if e['event_type'] == 'attempt_started'):
        mine = [e for e in rows if e.get('attempt_id') == start['attempt_id']]
        get = lambda kind: next((e for e in mine if e['event_type'] == kind), None)
        finished, error, response = (get('attempt_finished'), get('attempt_error'), get('provider_response'))
        out.append({'attempt_id': start['attempt_id'], 'stage': start.get('call_stage') or 'item', 'attempt_kind': start['attempt_kind'], 'attempt_number': start['attempt_number'], 'raw_output': response and response['raw_output'], 'parsed_output': (get('parsed_output') or {}).get('parsed_output'), 'validated_output': (get('validation_passed') or {}).get('validated_output'), 'error': error and {k: error.get(k) for k in ('stage', 'outcome', 'exception_type', 'reason', 'status_code')}, 'outcome': finished and finished['outcome'], 'model': (get('provider_started') or {}).get('model'), 'returned_model': response and response.get('returned_model'), 'input_tokens': finished and finished['input_tokens'], 'output_tokens': finished and finished['output_tokens'], 'cost_usd': finished and finished['cost_usd'], 'provider_latency_ms': finished and finished['provider_latency_ms']})
    return out
_INDEX = None

def _cell(concept_id):
    """KA and stratum from the G2 evidence index, so both arms are comparable by cell."""
    global _INDEX
    from assessment.ecd_evidence import SourceIndex, expand_concept
    _INDEX = _INDEX or SourceIndex.from_root(ROOT)
    bundle = expand_concept(_INDEX.concepts[concept_id], _INDEX)
    return (bundle.ka_id, bundle.stratum, _INDEX.concepts[concept_id]['name'])

def record(row: dict) -> dict:
    ka, stratum, name = _cell(row['concept_id'])
    row = {**row, 'ka_id': row.get('ka_id') or ka, 'stratum': row.get('stratum') or stratum, 'concept_name': row.get('concept_name') or name}
    trace_id = row.get('trace_id')
    rows = trace_events(trace_id) if trace_id else []
    summary = cost_ledger.reconstruct_generation(rows, trace_id) if rows else None
    get = lambda kind: [e for e in rows if e['event_type'] == kind]
    bundle = next(iter(get('evidence_bundle')), None)
    lookup = next(iter(get('spec_lookup')), None)
    research = next(iter(get('research_item_recorded')), None)
    sentences = (lookup or {}).get('spec', {}).get('sentences') or (bundle or {}).get('bundle', {}).get('sentences')
    return {'run_id': row['run_id'], 'arm': row['arm'], 'concept_id': row['concept_id'], 'concept_name': row.get('concept_name'), 'ka_id': row.get('ka_id'), 'stratum': row.get('stratum'), 'spec_path': row.get('spec_path'), 'status': row['status'], 'reason': row.get('reason'), 'acceptance_status': row.get('acceptance_status'), 'trace_id': trace_id, 'trace_complete': bool(summary and summary['trace_complete']), 'evidence': {'outcome': (bundle or {}).get('outcome'), 'stratum': (bundle or {}).get('stratum'), 'bundle_sha256': (lookup or {}).get('spec', {}).get('bundle_sha256') or (bundle or {}).get('bundle_sha256'), 'sentences': sentences, 'semantic_sufficiency': 'unassessed'}, 'spec_events': [{k: e.get(k) for k in ('event_type', 'origin', 'spec', 'failures', 'reason_code', 'reason', 'evidence_outcome', 'reasons', 'check')} for e in rows if e['event_type'] in ('spec_lookup', 'spec_validated', 'spec_rejected', 'spec_abstained', 'spec_ineligible')], 'attempts': _attempts(rows), 'final_item': research and research['item'], 'final_spec': research and research.get('spec'), 'judge': research and research.get('judge'), 'judge_status': research and research.get('judge_status'), 'release': next(iter(get('release_decision')), None), 'stages': summary and summary['stages'], 'known_cost_usd': summary and summary['known_cost_usd'], 'cost_complete': bool(summary and summary['cost_complete'])}

def _review_rows(records, seed):
    blind, key = ([], {})
    for r in sorted((r for r in records if r['final_item']), key=lambda r: hashlib.sha256(f"{seed}:{r['trace_id']}".encode()).hexdigest()):
        item = r['final_item']
        review_id = 'R' + hashlib.sha256(f"{seed}:{r['trace_id']}".encode()).hexdigest()[:10]
        order = list(range(len(item['options'])))
        random.Random(f'{seed}:{review_id}').shuffle(order)
        spec = r['final_spec']
        blind.append({'review_id': review_id, 'concept_name': r['concept_name'], 'ka_id': r['ka_id'], 'question': item['question'], 'options': [item['options'][i] for i in order], 'evidence_sentences': r['evidence']['sentences'] or [], 'specification': spec and {k: spec[k] for k in ('claim', 'claim_support', 'expected_evidence', 'task')}})
        key[review_id] = {'run_id': r['run_id'], 'arm': r['arm'], 'spec_path': r['spec_path'], 'trace_id': r['trace_id'], 'concept_id': r['concept_id'], 'stratum': r['stratum'], 'option_order': order, 'correct_option': order.index(item['correct_index']), 'explanation': item['explanation'], 'support_quote': item['support_quote'], 'judge': r['judge'], 'acceptance_status': r['acceptance_status']}
    return (blind, key)

def metrics(records):
    by = lambda keys: dict(sorted(Counter((' | '.join((str(r.get(k)) for k in keys)) for r in records)).items()))
    m = {'starts': len(records), 'status_by_arm': by(('arm', 'status')), 'status_by_arm_ka_stratum': by(('arm', 'ka_id', 'stratum', 'status')), 'acceptance_by_arm': by(('arm', 'acceptance_status')), 'spec_rule_failures': dict(Counter((f.split(':')[0] for r in records for e in r['spec_events'] if e['event_type'] == 'spec_rejected' for f in e['failures'] or []))), 'item_validation_failures': dict(Counter(((a['error'] or {}).get('reason') for r in records for a in r['attempts'] if a['stage'] == 'item' and a['outcome'] == 'rejected'))), 'judge_decisions': dict(Counter(((r['judge'] or {}).get('decision') for r in records if r['arm'] == 'ecd' and r['status'] == 'recorded'))), 'judge_key_agreement': dict(Counter((str((r['judge'] or {}).get('key_agreement')) for r in records if r['judge']))), 'first_attempt_outcomes': dict(Counter((f"{a['stage']}:{a['outcome']}" for r in records for a in r['attempts'] if a['attempt_kind'] == 'initial')))}
    stage = defaultdict(lambda: {'calls': 0, 'input_tokens': 0, 'output_tokens': 0, 'cost_usd': 0.0, 'latency_ms': []})
    for r in records:
        for a in r['attempts']:
            if a['outcome'] is None or (a['input_tokens'] is None and a['cost_usd'] in (None, 0.0)):
                continue
            s = stage[f"{r['arm']}:{a['stage']}"]
            s['calls'] += 1
            s['input_tokens'] += a['input_tokens'] or 0
            s['output_tokens'] += a['output_tokens'] or 0
            s['cost_usd'] += a['cost_usd'] or 0.0
            if a['provider_latency_ms'] is not None:
                s['latency_ms'].append(a['provider_latency_ms'])
    m['usage_by_stage'] = {k: {**{x: v[x] for x in ('calls', 'input_tokens', 'output_tokens')}, 'cost_usd': round(v['cost_usd'], 6), 'median_latency_ms': sorted(v['latency_ms'])[len(v['latency_ms']) // 2] if v['latency_ms'] else None} for k, v in sorted(stage.items())}
    m['known_cost_usd'] = round(sum((r['known_cost_usd'] or 0 for r in records)), 6)
    m['all_costs_complete'] = all((r['cost_complete'] for r in records if r['trace_id']))
    return m

def _md(records):
    lines = ['# G6 development outputs (preliminary; not an evaluation)', '']
    for r in records:
        lines += [f"## {r['concept_name']} ({r['concept_id']}): {r['arm']} / {r['spec_path'] or '-'}", f"KA {r['ka_id']} · stratum {r['stratum']} · status **{r['status']}** · acceptance {r['acceptance_status']}" + (f" · reason: {r['reason']}" if r['reason'] else ''), '']
        if r['evidence']['sentences']:
            lines += ['Evidence:'] + [f"- {s['id']} (p.{s['pdf_page_start']}) {s['text']}" for s in r['evidence']['sentences']] + ['']
        spec = r['final_spec'] or next((e['spec'] for e in reversed(r['spec_events']) if e.get('spec')), None)
        if spec:
            lines += [f"Claim: {spec['claim']} (support {spec['claim_support']})", f"Assumptions: {spec['task']['assumptions']}", f"Distractor targets: {spec['task']['distractor_targets']}", '']
        for e in r['spec_events']:
            if e['event_type'] in ('spec_rejected', 'spec_abstained'):
                lines.append(f"- {e['event_type']}: {e.get('failures') or e.get('reason_code')} {e.get('reason') or ''}")
        item = r['final_item']
        if item:
            lines += ['', '```', item['question']] + [f"{('*' if i == item['correct_index'] else ' ')} {chr(65 + i)}. {o}" for i, o in enumerate(item['options'])] + ['```', f"Explanation: {item['explanation']}", f"Support: {item['support_quote']}"]
        if r['judge']:
            j = r['judge']
            lines.append(f"Judge (advisory): {j['decision']}, own answer {chr(65 + j['independent_answer_index'])}, key agreement {j['key_agreement']}, min score {min((s for s in j['scores'].values() if s != 'n/a'))}, defects {len(j['defects'])}: {j['rationale']}")
        lines += ['']
    return '\n'.join(lines)

def export(run_ids: list[str], out: Path=OUT, seed: str='g6-review-v1') -> dict:
    allrecs = []
    for run_id in run_ids:
        target = out / run_id
        rows = [json.loads(l) for l in (target / 'results.jsonl').read_text(encoding='utf-8').splitlines()]
        records = [record(r) for r in rows]
        allrecs += records
        (target / 'export.json').write_text(json.dumps(records, indent=1, ensure_ascii=False), encoding='utf-8')
        (target / 'questions.md').write_text(_md(records), encoding='utf-8')
        (target / 'metrics.json').write_text(json.dumps(metrics(records), indent=1), encoding='utf-8')
    blind, key = _review_rows(allrecs, seed)
    base = out / run_ids[0]
    with (base / 'review_blind.jsonl').open('w', encoding='utf-8') as f:
        for row in blind:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
    (base / 'review_key.json').write_text(json.dumps(key, indent=1, ensure_ascii=False), encoding='utf-8')
    return metrics(allrecs)
if __name__ == '__main__':
    print(json.dumps(export(sys.argv[1:]), indent=1))
