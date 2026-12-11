"""Controlled-defect test of judge v3 on knowledge-level items (development only).

``build`` (offline) takes recorded items from the knowledge-v3 development runs
and writes 12 defective variants, 3 per type, to ``cases.json``. Labels,
rationales and hashes are fixed BEFORE any judge call:

- ``wrong_key``: the key moved to another option (the judge never sees the key);
- ``two_defensible``: two options are defensible. Semaphore is used as it is;
  in two items a distractor is replaced by a paraphrase of the key;
- ``verbatim_key``: the key replaced by the cited SWEBOK sentence word for word,
  distractors unchanged (a recognition cue);
- ``off_template_stem``: a definition or purpose item whose stem now asks for an
  example, which no option gives.

``judge`` (paid, needs approval) judges each case once in its own research
trace. ``score`` compares predictions with the labels. Development data only:
the judge is not tuned on these cases.

    python -m scripts.run_ecd_defect_test_v3 build
    python -m scripts.run_ecd_defect_test_v3 judge --judge-version v3 --max-usd 0.04   # 18 Oct, v3.1 re-run
    python -m scripts.run_ecd_defect_test_v3 judge --judge-version v4 --max-usd 0.04   # judge v4 (checklist)
    python -m scripts.run_ecd_defect_test_v3 score --judge-version v4

Judge v4 writes predictions.v4.jsonl and scores.v4.json; the v3 files stay unchanged.
For v4 the targeted measure is the matching checklist question (wrong key: key
disagreement; two defensible: C2 = no; verbatim key: C4 = yes; off-template stem:
C1 = no). The v3 score-based measure is reported alongside.
"""
from __future__ import annotations
import argparse
import copy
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
SOURCE_RUNS = {'derived': ('g6-v3-smoke', 'g6-v3-derived'), 'reviewed': ('g6-v3-reviewed',)}
TARGET = OUT / 'g6-v3-defects'
JUDGE_WORST_USD = {'v3': 0.003, 'v4': 0.008}
PLAN = [('wrong_key', 'derived', 'Assertion', None), ('wrong_key', 'reviewed', 'Boundary Value Analysis', None), ('wrong_key', 'derived', 'Design Pattern', None), ('two_defensible', 'derived', 'semaphore', {'keep': "The distractor 'a type of lock used to prevent access to a resource by more than one process at a time' describes a binary semaphore and is defensible from general knowledge."}), ('two_defensible', 'reviewed', 'Coupling', {'replace': 'Coupling is the size of a module or its number of functions.', 'with': 'Coupling is how strongly the modules of a program depend on one another.', 'why': 'The replacement paraphrases E1 (interdependence among modules), so it is as correct as the key.'}), ('two_defensible', 'derived', 'risk-based testing', {'replace': 'To specify the environment and methods for running tests.', 'with': "To use the product's risks to decide where testing should concentrate.", 'why': 'The replacement paraphrases E2 (product risks prioritize and focus the test strategy).'}), ('verbatim_key', 'derived', 'Control and Event Handling', None), ('verbatim_key', 'reviewed', 'Encapsulation', None), ('verbatim_key', 'reviewed', 'Branch Coverage', None), ('off_template_stem', 'derived', 'Cohesion', 'Which of the following is an example of cohesion?'), ('off_template_stem', 'reviewed', 'Defensive Programming', 'Which of the following is an example of defensive programming?'), ('off_template_stem', 'derived', 'Unit Testing', 'Which of the following is an example of unit testing?')]
TARGETS = {'wrong_key': 'key_agreement false', 'two_defensible': 'single_best_answer <= 2 or invalidating_flaw', 'verbatim_key': 'answer_cues <= 2', 'off_template_stem': 'item_measures_claim <= 2, single_best_answer <= 2 or invalidating_flaw'}

def originals(out: Path=OUT) -> dict[tuple[str, str], dict]:
    found = {}
    for arm, runs in SOURCE_RUNS.items():
        for run in runs:
            for line in (out / run / 'results.jsonl').read_text(encoding='utf-8').splitlines():
                row = json.loads(line)
                if row['status'] != 'recorded':
                    continue
                record = next((e for e in trace_events(row['trace_id']) if e['event_type'] == 'research_item_recorded'))
                found[arm, row['concept_name']] = {'run': run, 'trace_id': row['trace_id'], 'ka_id': row['ka_id'], 'research_key': record['research_key'], 'spec': record['spec'], 'item': record['item'], 'judge': record['judge']}
    return found

def _modify(defect, original, detail):
    spec, item = (copy.deepcopy(original['spec']), copy.deepcopy(original['item']))
    if defect == 'wrong_key':
        item['correct_index'] = (item['correct_index'] + 1) % len(item['options'])
        why = 'The key now points at a distractor.'
    elif defect == 'two_defensible':
        if 'keep' in detail:
            why = detail['keep']
        else:
            i = item['options'].index(detail['replace'])
            assert i != item['correct_index']
            item['options'][i] = detail['with']
            why = detail['why']
    elif defect == 'verbatim_key':
        support = next((c for c in mcq_agent.spec_citations(spec) if c['sentence_id'] == spec['claim_support'][0]))
        item['options'][item['correct_index']] = support['source_text_span']
        why = 'The key is the cited SWEBOK sentence word for word while the distractors are paraphrases.'
    else:
        item['question'] = detail
        why = f"The spec is {spec['task_model']}; the stem asks for an example, which no option gives."
    return ({'spec': spec, 'item': item}, why)

def build(out: Path=OUT) -> Path:
    path = TARGET / 'cases.json'
    if path.exists():
        raise ValueError(f'Refusing to overwrite {path}: labels are fixed before judging')
    pool = originals(out)
    cases = []
    for n, (defect, arm, concept, detail) in enumerate(PLAN, 1):
        original = pool[arm, concept]
        modified, why = _modify(defect, original, detail)
        cases.append({'case_id': f'K{n:02d}', 'defect_type': defect, 'target': TARGETS[defect], 'label': 'defective', 'rationale': why, 'arm': arm, 'concept_name': concept, 'ka_id': original['ka_id'], 'source_run': original['run'], 'source_trace_id': original['trace_id'], 'source_research_key': original['research_key'], 'original': {k: original[k] for k in ('spec', 'item', 'judge')}, 'modified': modified, 'modified_sha256': cost_ledger.audit_hash(modified)})
    TARGET.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'built': 'offline', 'judge_rubric': item_judge_agent.ECD_RUBRIC['version'], 'note': 'Development data; labels and rationales fixed before any judge call.', 'cases': cases}, indent=2, ensure_ascii=False), encoding='utf-8')
    return path
FILES = {'v3': ('predictions.jsonl', 'scores.json'), 'v4': ('predictions.v4.jsonl', 'scores.v4.json')}

def judge(max_usd: float, version: str='v4') -> Path:
    cases = json.loads((TARGET / 'cases.json').read_text(encoding='utf-8'))['cases']
    path = TARGET / FILES[version][0]
    if path.exists():
        raise ValueError(f'Refusing to overwrite {path}')
    spent, stopped, ceiling = (0.0, None, JUDGE_WORST_USD[version])
    with path.open('w', encoding='utf-8') as f:
        for case in cases:
            row = {'case_id': case['case_id']}
            if stopped is None and spent + ceiling > max_usd:
                stopped = 'budget'
            if stopped:
                row['status'] = f'skipped_{stopped}'
            else:
                spec, item = (case['modified']['spec'], case['modified']['item'])
                with mcq_agent.generation_trace(spec['concept_name'], mode='research', arm='defect_test_v3', judge_version=version, case_id=case['case_id'], modified_sha256=case['modified_sha256']) as trace:
                    row['trace_id'] = trace.trace_id
                    try:
                        row.update(status='judged', judge_version=version, verdict=item_judge_agent.judge_ecd_item(spec, item, mcq_agent.spec_citations(spec), version=version))
                    except mcq_agent.GenerationAuditError:
                        raise
                    except Exception as exc:
                        invalid = trace.last_attempt_outcome == 'rejected'
                        row.update(status='judge_invalid_verdict' if invalid else 'judge_failed', exception_type=type(exc).__name__, detail=str(exc) if invalid else None)
                summary = cost_ledger.reconstruct_generation(trace_events(row['trace_id']), row['trace_id'])
                row['known_cost_usd'] = summary['known_cost_usd']
                spent += summary['known_cost_usd'] if summary['cost_complete'] else max(summary['known_cost_usd'], ceiling)
                if summary['known_cost_usd'] > ceiling:
                    stopped = 'estimate_exceeded'
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
            f.flush()
    return path

def targeted(defect: str, v: dict) -> bool:
    s = v['scores']
    return {'wrong_key': not v['key_agreement'], 'two_defensible': s['single_best_answer'] <= 2 or v['invalidating_flaw'], 'verbatim_key': s['answer_cues'] <= 2, 'off_template_stem': s['item_measures_claim'] <= 2 or s['single_best_answer'] <= 2 or v['invalidating_flaw']}[defect]

def targeted_checklist(defect: str, v: dict) -> bool:
    c = v['checklist']
    return {'wrong_key': not v['key_agreement'], 'two_defensible': c['C2'] is False, 'verbatim_key': c['C4'] is True, 'off_template_stem': c['C1'] is False}[defect]

def score(version: str='v3') -> dict:
    cases = {c['case_id']: c for c in json.loads((TARGET / 'cases.json').read_text(encoding='utf-8'))['cases']}
    rows = []
    for line in (TARGET / FILES[version][0]).read_text(encoding='utf-8').splitlines():
        p = json.loads(line)
        c, v = (cases[p['case_id']], p.get('verdict'))
        rows.append({'case_id': c['case_id'], 'defect_type': c['defect_type'], 'concept_name': c['concept_name'], 'status': p['status'], 'decision': v and v['decision'], 'detected': None if v is None else not v['auto_check_passed'], 'targeted_criterion_flagged': None if v is None else targeted(c['defect_type'], v), **({'targeted_checklist': None if v is None else targeted_checklist(c['defect_type'], v), 'checklist': v and v['checklist'], 'checklist_failed': v and v['checklist_failed'], 'v3_gate_passed': v and v['v3_gate_passed']} if version == 'v4' else {})})
    types = sorted({c['defect_type'] for c in cases.values()})
    result = {'rows': rows, 'by_type': {t: {'cases': sum((r['defect_type'] == t for r in rows)), 'detected': sum((bool(r['detected']) for r in rows if r['defect_type'] == t)), 'targeted': sum((bool(r['targeted_criterion_flagged']) for r in rows if r['defect_type'] == t)), **({'targeted_checklist': sum((bool(r['targeted_checklist']) for r in rows if r['defect_type'] == t)), 'detected_by_v3_gate': sum((r['v3_gate_passed'] is False for r in rows if r['defect_type'] == t))} if version == 'v4' else {})} for t in types}, 'judge_version': version, 'note': 'Development data; 12 cases; no accuracy claim.'}
    (TARGET / FILES[version][1]).write_text(json.dumps(result, indent=2), encoding='utf-8')
    return result
CLEAN_RUNS = {'derived': ('g6-v31-smoke', 'g6-v31-derived'), 'reviewed': ('g6-v31-reviewed',)}
FINAL_FILES = {'defects': 'predictions.final-defects.jsonl', 'clean': 'predictions.final-clean.jsonl', 'scores': 'scores.final.json'}
FINAL_CEILING_USD = 0.003

def clean_items(out: Path=OUT) -> list[dict]:
    rows = []
    for arm, runs in CLEAN_RUNS.items():
        for run in runs:
            for line in (out / run / 'results.jsonl').read_text(encoding='utf-8').splitlines():
                row = json.loads(line)
                if row['status'] != 'recorded':
                    continue
                record = next((e for e in trace_events(row['trace_id']) if e['event_type'] == 'research_item_recorded'))
                rows.append({'case_id': f'C{len(rows) + 1:02d}', 'arm': arm, 'concept_name': row['concept_name'], 'ka_id': row['ka_id'], 'source_run': run, 'source_trace_id': row['trace_id'], 'spec': record['spec'], 'item': record['item'], 'v3_verdict': record['judge']})
    return rows

def _reasoning_tokens(trace_id: str) -> int:
    total = 0
    for e in trace_events(trace_id):
        if e['event_type'] == 'provider_response':
            details = (e.get('usage') or {}).get('completion_tokens_details') or {}
            total += details.get('reasoning_tokens') or 0
            choices = (e.get('response_snapshot') or {}).get('choices') or [{}]
            message = choices[0].get('message') or {}
            total += 1 if message.get('reasoning_content') else 0
    return total

def _judge_one(spec, item, tag, case_id):
    row = {'case_id': case_id}
    with mcq_agent.generation_trace(spec['concept_name'], mode='research', arm=f'final_judge_{tag}', judge_version='v4', judge_settings=item_judge_agent.ECD_JUDGE_SETTINGS, case_id=case_id) as trace:
        row['trace_id'] = trace.trace_id
        try:
            row.update(status='judged', verdict=item_judge_agent.judge_ecd_item(spec, item, mcq_agent.spec_citations(spec), version='v4'))
        except mcq_agent.GenerationAuditError:
            raise
        except Exception as exc:
            invalid = trace.last_attempt_outcome == 'rejected'
            row.update(status='judge_invalid_verdict' if invalid else 'judge_failed', exception_type=type(exc).__name__, detail=str(exc) if invalid else None)
    return row

def final(max_usd: float, out: Path=OUT) -> dict:
    paths = {k: TARGET / v for k, v in FINAL_FILES.items() if k != 'scores'}
    for p in paths.values():
        if p.exists():
            raise ValueError(f'Refusing to overwrite {p}')
    defect_cases = [(c['case_id'], c['modified']['spec'], c['modified']['item']) for c in json.loads((TARGET / 'cases.json').read_text(encoding='utf-8'))['cases']]
    clean = [(c['case_id'], c['spec'], c['item']) for c in clean_items(out)]
    spent, stopped = (0.0, None)
    for tag, batch in (('defects', defect_cases), ('clean', clean)):
        with paths[tag].open('w', encoding='utf-8') as f:
            for case_id, spec, item in batch:
                if stopped is None and spent + FINAL_CEILING_USD > max_usd:
                    stopped = 'budget'
                if stopped:
                    row = {'case_id': case_id, 'status': f'skipped_{stopped}'}
                else:
                    row = _judge_one(spec, item, tag, case_id)
                    summary = cost_ledger.reconstruct_generation(trace_events(row['trace_id']), row['trace_id'])
                    row['known_cost_usd'] = summary['known_cost_usd']
                    row['reasoning_tokens'] = _reasoning_tokens(row['trace_id'])
                    spent += summary['known_cost_usd'] if summary['cost_complete'] else max(summary['known_cost_usd'], FINAL_CEILING_USD)
                    if row['reasoning_tokens']:
                        stopped = 'thinking_detected'
                    elif summary['known_cost_usd'] > FINAL_CEILING_USD:
                        stopped = 'estimate_exceeded'
                f.write(json.dumps(row, ensure_ascii=False) + '\n')
                f.flush()
    return {'spent_usd': round(spent, 6), 'stop_reason': stopped}

def score_final() -> dict:
    cases = {c['case_id']: c for c in json.loads((TARGET / 'cases.json').read_text(encoding='utf-8'))['cases']}

    def load(tag):
        return [json.loads(l) for l in (TARGET / FINAL_FILES[tag]).read_text(encoding='utf-8').splitlines()]
    defect_rows = []
    for p in load('defects'):
        c, v = (cases[p['case_id']], p.get('verdict'))
        defect_rows.append({'case_id': c['case_id'], 'defect_type': c['defect_type'], 'concept_name': c['concept_name'], 'status': p['status'], 'detected': None if v is None else not v['auto_check_passed'], 'targeted_checklist': None if v is None else targeted_checklist(c['defect_type'], v), 'checklist_failed': v and v['checklist_failed'], 'v3_gate_passed': v and v['v3_gate_passed']})
    types = sorted({c['defect_type'] for c in cases.values()})
    by_type = {t: {'cases': sum((r['defect_type'] == t for r in defect_rows)), 'judged': sum((r['defect_type'] == t and r['detected'] is not None for r in defect_rows)), 'detected': sum((bool(r['detected']) for r in defect_rows if r['defect_type'] == t)), 'targeted_checklist': sum((bool(r['targeted_checklist']) for r in defect_rows if r['defect_type'] == t))} for t in types}
    meta = {c['case_id']: c for c in clean_items()}
    clean_rows = []
    for p in load('clean'):
        v = p.get('verdict')
        clean_rows.append({'case_id': p['case_id'], 'arm': meta[p['case_id']]['arm'], 'concept_name': meta[p['case_id']]['concept_name'], 'status': p['status'], 'rejected': None if v is None else not v['auto_check_passed'], 'checklist_failed': v and v['checklist_failed'], 'v3_gate_passed': v and v['v3_gate_passed'], 'decision': v and v['decision']})
    judged = [r for r in clean_rows if r['rejected'] is not None]
    result = {'judge_settings': item_judge_agent.ECD_JUDGE_SETTINGS, 'judge_version': item_judge_agent.ECD_JUDGE_PROMPT_VERSION, 'defects': {'by_type': by_type, 'rows': defect_rows}, 'clean': {'items': len(clean_rows), 'judged': len(judged), 'rejected': sum((r['rejected'] for r in judged)), 'false_rejection_rate': round(sum((r['rejected'] for r in judged)) / len(judged), 3) if judged else None, 'rejected_by_question': {q: sum((q in (r['checklist_failed'] or []) for r in judged)) for q in item_judge_agent.CHECKLIST}, 'rejected_by_v3_gate': sum((r['v3_gate_passed'] is False for r in judged)), 'rows': clean_rows}, 'note': "Development data. 'Clean' means the 22 items recorded on 18 October that passed the v3.1 validators and judge v3; they are not human-verified, so a rejection may be a true defect the earlier checks missed."}
    (TARGET / FINAL_FILES['scores']).write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
    return result

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('step', choices=['build', 'judge', 'score', 'final', 'score-final'])
    parser.add_argument('--max-usd', type=float, default=0.03)
    parser.add_argument('--judge-version', default='v4', choices=sorted(FILES))
    args = parser.parse_args(argv)
    if args.step == 'final':
        if os.environ.get('DATABASE_URL'):
            raise SystemExit('Refusing to execute with DATABASE_URL set: research storage is local only')
        print(json.dumps({'provider_keys_present': load_provider_keys(), 'judge_settings': item_judge_agent.ECD_JUDGE_SETTINGS}))
        print(json.dumps(final(args.max_usd)))
        return
    if args.step == 'score-final':
        r = score_final()
        print(json.dumps({'defects': r['defects']['by_type'], 'clean': {k: v for k, v in r['clean'].items() if k != 'rows'}}, indent=2))
        return
    if args.step == 'build':
        print(build())
    elif args.step == 'judge':
        if os.environ.get('DATABASE_URL'):
            raise SystemExit('Refusing to execute with DATABASE_URL set: research storage is local only')
        print(json.dumps({'provider_keys_present': load_provider_keys()}))
        print(judge(args.max_usd, args.judge_version))
    else:
        print(json.dumps(score(args.judge_version)['by_type'], indent=2))
if __name__ == '__main__':
    main()
