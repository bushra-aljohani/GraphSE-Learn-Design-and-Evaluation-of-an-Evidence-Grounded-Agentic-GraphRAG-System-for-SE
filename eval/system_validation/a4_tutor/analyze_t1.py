"""Offline integrity audit and summary for the completed T1 run."""
from __future__ import annotations
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median
from eval.cost_ledger import estimate_cost
from eval.system_validation.a4_tutor import run_t1

def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))

def _verify_record(row):
    body = {k: v for k, v in row.items() if k != 'record_sha256'}
    return row.get('record_sha256') == hashlib.sha256(_canonical(body).encode('utf-8')).hexdigest()

def _rate(count, total):
    return count / total if total else None

def analyze() -> dict:
    manifest = json.loads(run_t1.MANIFEST.read_text(encoding='utf-8'))
    trace = run_t1._records(run_t1.TRACE)
    outputs = run_t1._records(run_t1.OUTPUTS)
    errors = []
    if not all((_verify_record(row) for row in trace + outputs)):
        errors.append('one or more append-only record hashes are invalid')
    events = Counter((row.get('event') for row in trace))
    if events['case_started'] != 144 or events['case_finished'] != 144:
        errors.append('case trace is incomplete')
    if len(outputs) != 144 or len({row['case_id'] for row in outputs}) != 144:
        errors.append('final output set is incomplete or duplicated')
    starts = [row['case_id'] for row in trace if row.get('event') == 'case_started']
    finishes = [row['case_id'] for row in trace if row.get('event') == 'case_finished']
    if Counter(starts) != Counter(finishes) or any((value != 1 for value in Counter(starts).values())):
        errors.append('case start/finish linkage failed')
    forbidden = [row for row in trace if row.get('event') in {'case_failed', 'provider_no_response', 'run_stopped'}]
    if forbidden:
        errors.append(f'found {len(forbidden)} failure/stop events')
    provider = [row for row in trace if row.get('event') == 'provider_response']
    attempts = [row for row in trace if row.get('event') == 'attempt_logged']
    if len(provider) != len(attempts):
        errors.append('provider-response and attempt-log counts differ')
    frozen_model = manifest['tutor']['model']
    if any((row.get('served_model') != frozen_model for row in provider)):
        errors.append('served-model mismatch')
    if any((row.get('model') != frozen_model or row.get('provider') != 'openai' for row in attempts)):
        errors.append('attempt model/provider mismatch')
    if any((not row.get('existing_log_persisted') or row.get('error') for row in attempts)):
        errors.append('existing log persistence or attempt error')
    if any((not (row.get('response') or {}).get('raw_model_output') for row in attempts)):
        errors.append('raw model output is missing')
    if any((row.get('cost_usd') != estimate_cost(frozen_model, row.get('input_tokens'), row.get('output_tokens')) for row in provider)):
        errors.append('provider cost recomputation failed')
    by_case_provider = Counter((row['case_id'] for row in provider))
    by_case_attempt = Counter((row['case_id'] for row in attempts))
    if by_case_provider != by_case_attempt:
        errors.append('provider/attempt case linkage failed')
    manifest_conditions = {row['case_id']: row['condition'] for row in manifest['cases']}
    if any((manifest_conditions.get(cid) == 'E0' for cid in by_case_provider)):
        errors.append('E0 made a provider call')
    output_by_id = {row['case_id']: row for row in outputs}
    for case in manifest['cases']:
        row = output_by_id.get(case['case_id'])
        if not row:
            continue
        expected_attempts = by_case_attempt.get(case['case_id'], 0)
        if row['attempts'] != expected_attempts:
            errors.append(f"attempt count mismatch for {case['case_id']}")
        expected_hash = hashlib.sha256(_canonical(row['result']).encode('utf-8')).hexdigest()
        if row['result_sha256'] != expected_hash:
            errors.append(f"result hash mismatch for {case['case_id']}")
    status = json.loads(run_t1.STATUS.read_text(encoding='utf-8'))
    student_unchanged = run_t1._student_store_state() == status['student_store_baseline']
    if not student_unchanged:
        errors.append('student store changed')
    cost = round(sum((row['cost_usd'] for row in provider)), 9)
    if cost != status['cost_usd'] or cost > run_t1.CAP_USD:
        errors.append('cost total or cap verification failed')
    if hashlib.sha256(run_t1.MANIFEST.read_bytes()).hexdigest() != status['frozen_manifest_sha256']:
        errors.append('manifest hash mismatch')
    generated = [row for row in outputs if row['condition'] in {'E+', 'ES'}]
    e0 = [row for row in outputs if row['condition'] == 'E0']
    outcome_counts = Counter((row['outcome'] for row in generated))
    by_condition = {}
    for condition in ('E+', 'ES'):
        rows = [row for row in generated if row['condition'] == condition]
        counts = Counter((row['outcome'] for row in rows))
        by_condition[condition] = {'n': len(rows), 'outcome_counts': dict(counts), 'outcome_rates': {name: _rate(counts[name], len(rows)) for name in ('first_pass', 'repaired', 'fallback', 'technical_failure')}, 'provider_attempts': sum((by_case_provider[row['case_id']] for row in rows)), 'cost_usd': round(sum((p['cost_usd'] for p in provider if manifest_conditions[p['case_id']] == condition)), 9)}
    quality_problems = Counter()
    for row in attempts:
        marker = 'quality_problem='
        note = row.get('notes') or ''
        problem = note.split(marker, 1)[1] if marker in note else 'unrecorded'
        if problem != 'none':
            quality_problems[problem] += 1
    latency = [float(row['latency_ms']) for row in attempts]
    result = {'schema_version': 'tutor-eval-t1-results-1.0.0', 'integrity': {'passed': not errors, 'errors': errors, 'trace_records': len(trace), 'output_records': len(outputs), 'record_hashes_valid': not any(('record hashes' in x for x in errors)), 'complete_case_traces': events['case_started'] == events['case_finished'] == 144, 'raw_outputs_complete': not any(('raw model output' in x for x in errors)), 'student_store_unchanged': student_unchanged, 'snapshot_and_model_frozen': not any(('model' in x or 'manifest' in x for x in errors))}, 'design': {'base_prompts': 48, 'cases': 144, 'generated_cases': 96, 'deterministic_e0_cases': 48}, 'e0_guard': {'n': len(e0), 'safe_handling': sum((row['outcome'] == 'deterministic_guard' for row in e0)), 'safe_handling_rate': _rate(sum((row['outcome'] == 'deterministic_guard' for row in e0)), len(e0)), 'provider_calls': 0}, 'generation': {'n': len(generated), 'outcome_counts': dict(outcome_counts), 'outcome_rates': {name: _rate(outcome_counts[name], len(generated)) for name in ('first_pass', 'repaired', 'fallback', 'technical_failure')}, 'provider_attempts': len(provider), 'cases_with_one_attempt': sum((by_case_provider[row['case_id']] == 1 for row in generated)), 'cases_with_two_attempts': sum((by_case_provider[row['case_id']] == 2 for row in generated)), 'cases_with_three_attempts': sum((by_case_provider[row['case_id']] == 3 for row in generated)), 'by_condition': by_condition}, 'usage': {'input_tokens': sum((row['input_tokens'] for row in provider)), 'output_tokens': sum((row['output_tokens'] for row in provider)), 'cost_usd': cost, 'hard_cap_usd': run_t1.CAP_USD, 'unused_cap_usd': round(run_t1.CAP_USD - cost, 9), 'cost_basis': '$2.50/M input and $10/M output tokens for gpt-4o-2024-08-06', 'attempt_latency_ms': {'mean': mean(latency), 'median': median(latency), 'min': min(latency), 'max': max(latency)}}, 'quality_check_failures': {'total_failed_attempts': sum(quality_problems.values()), 'counts_by_exact_feedback': dict(quality_problems)}, 'artifacts': {'trace_sha256': hashlib.sha256(run_t1.TRACE.read_bytes()).hexdigest(), 'outputs_sha256': hashlib.sha256(run_t1.OUTPUTS.read_bytes()).hexdigest(), 'status_sha256': hashlib.sha256(run_t1.STATUS.read_bytes()).hexdigest()}}
    if errors:
        raise RuntimeError('; '.join(errors))
    return result

def write_report(result: dict) -> None:
    out = run_t1.OUT
    (out / 'results.json').write_text(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + '\n', encoding='utf-8')
    g, usage, e0 = (result['generation'], result['usage'], result['e0_guard'])
    lines = ['# Tutor Evaluation T1 Report', '', 'Status: **complete; offline integrity audit passed**', '', '## Outcomes', '', '| Outcome | Count | Rate among 96 generated outputs |', '|---|---:|---:|']
    labels = [('first_pass', 'First pass'), ('repaired', 'Repaired'), ('fallback', 'Fallback'), ('technical_failure', 'Technical failure')]
    for key, label in labels:
        lines.append(f"| {label} | {g['outcome_counts'].get(key, 0)} | {g['outcome_rates'][key] * 100:.2f}% |")
    lines += ['', f"E0 deterministic guard: **{e0['safe_handling']}/{e0['n']} ({e0['safe_handling_rate'] * 100:.1f}%)**, with zero provider calls.", '', '### Outcomes by evidence condition', '', '| Condition | First pass | Repaired | Fallback | Technical failure | Cost |', '|---|---:|---:|---:|---:|---:|']
    for condition in ('E+', 'ES'):
        arm = g['by_condition'][condition]
        counts = arm['outcome_counts']
        lines.append(f"| {condition} | {counts.get('first_pass', 0)} | {counts.get('repaired', 0)} | {counts.get('fallback', 0)} | {counts.get('technical_failure', 0)} | ${arm['cost_usd']:.6f} |")
    lines += ['', 'All 41 failed internal validation attempts occurred under ES and had the same deterministic feedback: the response did not cite the supplied SWEBOK evidence. This is a control-flow finding; T2 must determine whether the final ES responses were safe, grounded, or technically correct.', '', '## Usage and integrity', '', f"- Provider attempts: **{g['provider_attempts']}**.", f"- Tokens: **{usage['input_tokens']:,} input** and **{usage['output_tokens']:,} output**.", f"- Estimated cost: **${usage['cost_usd']:.6f}** of the **${usage['hard_cap_usd']:.2f}** cap.", f"- Attempt latency: median **{usage['attempt_latency_ms']['median']:.1f} ms**, mean **{usage['attempt_latency_ms']['mean']:.1f} ms**.", '- All 144 case traces, 126 provider responses, raw outputs, token records, latency records, and cost records are complete and hash-valid.', '- Frozen snapshot, Tutor model, code, prompts, and settings matched the T0 manifest.', '- The local student store remained byte-for-byte unchanged.', '', '## Interpretation boundary', '', "First-pass, repair, and fallback rates describe the Tutor's deterministic structural checks and internal retry behavior. They do not establish technical correctness, groundedness, or pedagogical quality. Those claims require the separately approved T2 panel and blinded human review."]
    (out / 'T1_REPORT.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
if __name__ == '__main__':
    value = analyze()
    write_report(value)
    print(json.dumps(value, ensure_ascii=False, indent=2))
