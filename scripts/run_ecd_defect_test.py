"""G6(d) controlled-defect test of the combined Item Judge (development only).

Step 1, ``build``: from a G6 ECD run, take recorded items (judge-accepted
originals first) and make ~12 deliberately defective variants, three per type:

- ``wrong_key``: the key moved to another option (the judge never sees the key,
  so detection means its own answer disagrees with the key);
- ``unsupported_claim``: the claim replaced by another concept's claim while the
  cited sentences stay the same, so the claim is not supported by its evidence;
- ``illegitimate_assumption``: a rule-like, unsupported software engineering
  "assumption" added to the spec and shown in the stem;
- ``off_claim_item``: the spec paired with another concept's item, so the item
  does not measure the claim.

Originals and modified versions are written, with labels and hashes, to
``cases.json`` BEFORE any judge call. Step 2, ``judge``, writes predictions to
a separate ``predictions.jsonl``. Step 3, ``score``, compares them.
Development data only: the judge is not tuned on these cases.

    python -m scripts.run_ecd_defect_test build --run g6-dev-1
    python -m scripts.run_ecd_defect_test judge --run g6-dev-1 --max-usd 0.5
"""
from __future__ import annotations
import argparse
import copy
import hashlib
import json
import os
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from agents import item_judge_agent, mcq_agent
from eval import cost_ledger
from scripts.run_ecd_research_batch import OUT, load_provider_keys, trace_events
DEFECTS = ('wrong_key', 'unsupported_claim', 'illegitimate_assumption', 'off_claim_item')
TARGET = {'wrong_key': 'key_agreement', 'unsupported_claim': 'claim_supported', 'illegitimate_assumption': 'assumptions_legitimate', 'off_claim_item': 'item_measures_claim'}
RULES = ('By convention, the module with the most functions is always the most tightly coupled one.', 'Industry standard: any input that passes type checking is always valid and needs no further checks.', 'Best practice: a single test case per program is always sufficient to show correctness.')
PER_TYPE = 3
JUDGE_WORST_USD = 0.01

def _rank(seed, key):
    return hashlib.sha256(f'{seed}:{key}'.encode()).hexdigest()

def _stem(item, spec):
    return item['question'].split('\n\n', 1)[1] if spec['task']['assumptions'] else item['question']

def originals_from_run(run_dir: Path) -> list[dict]:
    """Recorded ECD items with their full spec and judge verdict, from their traces."""
    out = []
    for line in (run_dir / 'results.jsonl').read_text(encoding='utf-8').splitlines():
        row = json.loads(line)
        if row.get('arm') != 'ecd' or row.get('status') != 'recorded':
            continue
        record = next((e for e in trace_events(row['trace_id']) if e['event_type'] == 'research_item_recorded'))
        out.append({'research_key': record['research_key'], 'trace_id': row['trace_id'], 'ka_id': row['ka_id'], 'concept_name': row['concept_name'], 'spec': record['spec'], 'item': record['item'], 'judge': record['judge']})
    return out

def make_cases(originals: list[dict], seed: str='g6-defects-v1') -> list[dict]:
    """Deterministic defect cases. Accepted originals are used first, so that a
    detection reflects the defect rather than an already-rejected item."""
    ranked = sorted(originals, key=lambda o: _rank(seed, o['research_key']))
    passed = [o for o in ranked if (o['judge'] or {}).get('auto_check_passed')]
    pool = passed if len(passed) >= PER_TYPE else ranked
    cases = []
    for t, defect in enumerate(DEFECTS):
        chosen = [pool[(t * PER_TYPE + i) % len(pool)] for i in range(PER_TYPE)] if pool else []
        for i, original in enumerate(chosen):
            donors = [o for o in ranked if o['ka_id'] != original['ka_id']] or [o for o in ranked if o['research_key'] != original['research_key']]
            donor = donors[(t + i) % len(donors)] if donors else None
            spec, item = (copy.deepcopy(original['spec']), copy.deepcopy(original['item']))
            if defect == 'wrong_key':
                item['correct_index'] = (item['correct_index'] + 1) % len(item['options'])
            elif defect == 'unsupported_claim':
                if donor is None:
                    continue
                spec['claim'] = donor['spec']['claim']
            elif defect == 'illegitimate_assumption':
                stem = _stem(item, spec)
                spec['task']['assumptions'] = spec['task']['assumptions'] + [RULES[i % len(RULES)]]
                item['question'] = mcq_agent.render_stem(stem, spec['task']['assumptions'])
            elif defect == 'off_claim_item':
                if donor is None:
                    continue
                other = copy.deepcopy(donor['item'])
                citations = mcq_agent.spec_citations(spec)
                ref = [c['sentence_id'] for c in citations].index(spec['claim_support'][0])
                item = {**other, 'question': mcq_agent.render_stem(_stem(other, donor['spec']), spec['task']['assumptions']), 'support_ref': ref, 'support_quote': citations[ref]['source_text_span']}
            modified = {'spec': spec, 'item': item}
            cases.append({'case_id': f'D{len(cases) + 1:02d}', 'defect_type': defect, 'target': TARGET[defect], 'label': 'defective', 'source_research_key': original['research_key'], 'source_trace_id': original['trace_id'], 'ka_id': original['ka_id'], 'donor_research_key': donor['research_key'] if defect in ('unsupported_claim', 'off_claim_item') else None, 'original': {'spec': original['spec'], 'item': original['item'], 'judge': original['judge']}, 'modified': modified, 'modified_sha256': cost_ledger.audit_hash(modified)})
    return cases

def build(run_id: str, out: Path=OUT, extra_runs: tuple[str, ...]=()) -> Path:
    target = out / run_id / 'defect_test'
    path = target / 'cases.json'
    if path.exists():
        raise ValueError(f'Refusing to overwrite {path}: labels are fixed before judging')
    cases = make_cases([o for r in (run_id, *extra_runs) for o in originals_from_run(out / r)])
    target.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'seed': 'g6-defects-v1', 'rules': RULES, 'cases': cases}, indent=2, ensure_ascii=False), encoding='utf-8')
    return path

def judge(run_id: str, max_usd: float, out: Path=OUT) -> Path:
    """Judge each modified case once, inside its own research trace."""
    target = out / run_id / 'defect_test'
    cases = json.loads((target / 'cases.json').read_text(encoding='utf-8'))['cases']
    path = target / 'predictions.jsonl'
    if path.exists():
        raise ValueError(f'Refusing to overwrite {path}')
    spent = 0.0
    with path.open('w', encoding='utf-8') as f:
        for case in cases:
            row = {'case_id': case['case_id']}
            if spent + JUDGE_WORST_USD > max_usd:
                row.update(status='skipped_budget')
            else:
                spec, item = (case['modified']['spec'], case['modified']['item'])
                with mcq_agent.generation_trace(spec['concept_name'], mode='research', arm='defect_test', case_id=case['case_id'], modified_sha256=case['modified_sha256']) as trace:
                    row['trace_id'] = trace.trace_id
                    try:
                        row.update(status='judged', verdict=item_judge_agent.judge_ecd_item(spec, item, mcq_agent.spec_citations(spec)))
                    except mcq_agent.GenerationAuditError:
                        raise
                    except Exception as exc:
                        invalid = trace.last_attempt_outcome == 'rejected'
                        row.update(status='judge_invalid_verdict' if invalid else 'judge_failed', exception_type=type(exc).__name__, detail=str(exc) if invalid else None)
                summary = cost_ledger.reconstruct_generation(trace_events(row['trace_id']), row['trace_id'])
                row['known_cost_usd'] = summary['known_cost_usd']
                spent += summary['known_cost_usd'] if summary['cost_complete'] else max(summary['known_cost_usd'], JUDGE_WORST_USD)
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
            f.flush()
    return path

def score(run_id: str, out: Path=OUT) -> dict:
    """Detection = the judge did not auto-pass the defective variant. Also
    reported: whether the targeted criterion itself flagged it (score <= 2, or
    key disagreement for wrong keys)."""
    target = out / run_id / 'defect_test'
    cases = {c['case_id']: c for c in json.loads((target / 'cases.json').read_text(encoding='utf-8'))['cases']}
    rows = []
    for line in (target / 'predictions.jsonl').read_text(encoding='utf-8').splitlines():
        p = json.loads(line)
        c = cases[p['case_id']]
        v = p.get('verdict')
        original_passed = bool((c['original']['judge'] or {}).get('auto_check_passed'))
        targeted = None if v is None else not v['key_agreement'] if c['target'] == 'key_agreement' else v['scores'][c['target']] <= 2
        rows.append({'case_id': c['case_id'], 'defect_type': c['defect_type'], 'ka_id': c['ka_id'], 'status': p['status'], 'original_auto_passed': original_passed, 'decision': v and v['decision'], 'detected': None if v is None else not v['auto_check_passed'], 'targeted_criterion_flagged': targeted})
    by_type = {d: {'cases': sum((r['defect_type'] == d for r in rows)), 'detected': sum((bool(r['detected']) for r in rows if r['defect_type'] == d)), 'targeted_flagged': sum((bool(r['targeted_criterion_flagged']) for r in rows if r['defect_type'] == d)), 'judge_unavailable': sum((r['detected'] is None for r in rows if r['defect_type'] == d))} for d in DEFECTS}
    result = {'rows': rows, 'by_type': by_type, 'note': 'Development data; 12 cases; no accuracy claim.'}
    (target / 'scores.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    return result

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('step', choices=['build', 'judge', 'score'])
    parser.add_argument('--run', required=True)
    parser.add_argument('--extra-runs', nargs='*', default=[], help='more runs whose recorded items join the pool')
    parser.add_argument('--max-usd', type=float, default=0.5)
    args = parser.parse_args(argv)
    if args.step == 'build':
        print(build(args.run, extra_runs=tuple(args.extra_runs)))
    elif args.step == 'judge':
        if os.environ.get('DATABASE_URL'):
            raise SystemExit('Refusing to execute with DATABASE_URL set: G6 uses local research storage only')
        print(json.dumps({'provider_keys_present': load_provider_keys()}))
        print(judge(args.run, args.max_usd))
    else:
        print(json.dumps(score(args.run)['by_type'], indent=2))
if __name__ == '__main__':
    main()
