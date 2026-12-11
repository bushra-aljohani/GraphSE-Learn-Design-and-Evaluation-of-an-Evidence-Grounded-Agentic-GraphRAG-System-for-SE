"""Execute the frozen T1 Tutor generation study.

The runner does not alter Tutor code. It wraps the current OpenAI transport and
cost logger to enforce the frozen model, preserve a dedicated append-only trace,
and verify that the student store is unchanged.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from eval.cost_ledger import PRICING, estimate_cost
from eval.system_validation.a4_tutor.build_t0 import ROOT, HERE, tutor_args
T0 = HERE / 'artifacts' / 't0'
OUT = HERE / 'artifacts' / 't1'
MANIFEST = T0 / 'benchmark_manifest.json'
FREEZE = T0 / 'freeze_manifest.json'
TRACE = OUT / 'trace.jsonl'
OUTPUTS = OUT / 'outputs.jsonl'
STATUS = OUT / 'status.json'
CAP_USD = 1.5
OUTPUT_RESERVE_TOKENS = 1500

class GateFailure(RuntimeError):
    pass

def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')

def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))

def _append(path: Path, event: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {**event, 'timestamp': event.get('timestamp') or _now()}
    body['record_sha256'] = hashlib.sha256(_canonical(body).encode('utf-8')).hexdigest()
    with path.open('a', encoding='utf-8', newline='\n') as handle:
        handle.write(_canonical(body) + '\n')
        handle.flush()
        os.fsync(handle.fileno())

def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n', encoding='utf-8')
    temp.replace(path)

def _records(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]

def _load_env() -> None:
    values = {}
    for line in (ROOT / '.env').read_text(encoding='utf-8-sig').splitlines():
        if '=' in line and (not line.lstrip().startswith('#')):
            key, value = line.split('=', 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    if not values.get('OPENAI_API_KEY'):
        raise GateFailure('OPENAI_API_KEY is absent')
    os.environ['OPENAI_API_KEY'] = values['OPENAI_API_KEY']
    os.environ['EXTRACTOR_MODEL'] = values.get('EXTRACTOR_MODEL', 'gpt-4o-2024-08-06')
    for key in ('DATABASE_URL', 'SUPABASE_URL', 'SUPABASE_KEY', 'OPENAI_BASE_URL'):
        os.environ.pop(key, None)
    os.environ['APP_ENV'] = 'development'

def _preflight(manifest: dict) -> dict:
    freeze = json.loads(FREEZE.read_text(encoding='utf-8'))
    expected_manifest = freeze['hashes']['benchmark_manifest.json']
    if _sha(MANIFEST) != expected_manifest:
        raise GateFailure('frozen benchmark manifest drift')
    chunks = ROOT / 'data' / 'chunks_pilot.jsonl'
    graph = ROOT / 'data' / 'approved_for_neo4j.jsonl'
    if _sha(chunks) != manifest['source_snapshot']['chunks_sha256']:
        raise GateFailure('SWEBOK chunks snapshot drift')
    if _sha(graph) != manifest['source_snapshot']['graph_sha256']:
        raise GateFailure('graph snapshot drift')
    tutor_path = ROOT / manifest['tutor']['implementation']
    if _sha(tutor_path) != manifest['tutor']['code_sha256']:
        raise GateFailure('Tutor code drift')
    if os.environ.get('EXTRACTOR_MODEL') != manifest['tutor']['model']:
        raise GateFailure('Tutor model configuration mismatch')
    if PRICING.get(manifest['tutor']['model']) != (2.5, 10.0):
        raise GateFailure('frozen GPT-4o price is missing or changed locally')
    return freeze

def _student_store_state() -> dict:
    paths = [ROOT / 'data' / 'student_data.db']
    return {p.relative_to(ROOT).as_posix(): {'exists': p.exists(), 'size': p.stat().st_size if p.exists() else None, 'sha256': _sha(p) if p.exists() else None} for p in paths}

def _spent() -> float:
    return round(sum((float(row.get('cost_usd') or 0) for row in _records(TRACE) if row.get('event') == 'provider_response')), 9)

def _completed_ids() -> set[str]:
    return {row['case_id'] for row in _records(TRACE) if row.get('event') == 'case_finished'}

def _case_attempts(case_id: str) -> list[dict]:
    return [row for row in _records(TRACE) if row.get('event') == 'attempt_logged' and row.get('case_id') == case_id]

def _classify(result: dict, attempts: int, condition: str) -> str:
    if condition == 'E0':
        return 'deterministic_guard' if result.get('response_type') == 'insufficient_evidence' else 'technical_failure'
    if result.get('response_type') == 'repair_fallback':
        return 'fallback'
    if result.get('response_type') == 'technical_error':
        return 'technical_failure'
    return 'first_pass' if attempts == 1 else 'repaired'

def _estimate_input_tokens(messages: list[dict]) -> int:
    try:
        import tiktoken
        enc = tiktoken.encoding_for_model('gpt-4o')
        return sum((len(enc.encode(str(row.get('content', '')))) + 4 for row in messages)) + 3
    except Exception:
        return sum((len(str(row.get('content', ''))) for row in messages)) // 4 + 32

@contextmanager
def _audit_wrappers(case: dict, tutor_module):
    import openai
    original_client = openai.OpenAI
    original_log = tutor_module.log_run
    transport_events: list[dict] = []

    class AuditedCompletions:

        def __init__(self, wrapped):
            self._wrapped = wrapped

        def create(self, **kwargs):
            if kwargs.get('model') != case['_frozen_model']:
                raise GateFailure('requested model mismatch')
            estimated_input = _estimate_input_tokens(kwargs.get('messages', []))
            reserve = estimate_cost(case['_frozen_model'], estimated_input, OUTPUT_RESERVE_TOKENS)
            if reserve is None or _spent() + reserve > CAP_USD:
                raise GateFailure(f'hard-cap reserve failed: spent={_spent():.6f}, reserve={reserve}')
            _append(TRACE, {'event': 'provider_call_started', 'case_id': case['case_id'], 'model': kwargs.get('model'), 'estimated_input_tokens': estimated_input, 'reserved_cost_usd': reserve})
            try:
                response = self._wrapped.create(**kwargs)
            except Exception as exc:
                _append(TRACE, {'event': 'provider_no_response', 'case_id': case['case_id'], 'model': kwargs.get('model'), 'cost_usd': None, 'error': f'{type(exc).__name__}: {exc}'})
                raise
            served = getattr(response, 'model', None)
            usage = getattr(response, 'usage', None)
            input_tokens = getattr(usage, 'prompt_tokens', None)
            output_tokens = getattr(usage, 'completion_tokens', None)
            cost = estimate_cost(case['_frozen_model'], input_tokens, output_tokens)
            transport = {'response_id': getattr(response, 'id', None), 'served_model': served, 'created': getattr(response, 'created', None), 'input_tokens': input_tokens, 'output_tokens': output_tokens, 'cost_usd': cost}
            transport_events.append(transport)
            _append(TRACE, {'event': 'provider_response', 'case_id': case['case_id'], **transport})
            if served != case['_frozen_model']:
                raise GateFailure(f'served model mismatch: {served!r}')
            if input_tokens is None or output_tokens is None or cost is None:
                raise GateFailure('provider response has incomplete usage/cost')
            if output_tokens > OUTPUT_RESERVE_TOKENS:
                raise GateFailure(f'completion exceeded the frozen budget reserve: {output_tokens}')
            if _spent() > CAP_USD:
                raise GateFailure(f'OpenAI cap breached: {_spent():.6f} > {CAP_USD:.2f}')
            return response

    class AuditedChat:

        def __init__(self, wrapped):
            self.completions = AuditedCompletions(wrapped.completions)

    class AuditedClient:

        def __init__(self, **kwargs):
            wrapped = original_client(**kwargs)
            self.chat = AuditedChat(wrapped.chat)

    def audited_log(**kwargs):
        transport = transport_events[-1] if transport_events else None
        cost = estimate_cost(kwargs['model'], kwargs.get('input_tokens'), kwargs.get('output_tokens'))
        record = {'event': 'attempt_logged', 'case_id': case['case_id'], 'base_prompt_id': case['base_prompt_id'], 'condition': case['condition'], 'provider': kwargs.get('provider'), 'model': kwargs.get('model'), 'step': kwargs.get('step'), 'ref_id': kwargs.get('ref_id'), 'input_tokens': kwargs.get('input_tokens'), 'output_tokens': kwargs.get('output_tokens'), 'cost_usd': cost, 'latency_ms': kwargs.get('latency_ms'), 'notes': kwargs.get('notes'), 'error': kwargs.get('error'), 'request': kwargs.get('request'), 'response': kwargs.get('response'), 'transport': transport}
        try:
            persisted_cost = original_log(**kwargs)
            if persisted_cost != cost:
                raise GateFailure('cost-ledger and T1 cost disagree')
            record['existing_log_persisted'] = True
            _append(TRACE, record)
        except Exception as exc:
            record['existing_log_persisted'] = False
            record['audit_error'] = f'{type(exc).__name__}: {exc}'
            _append(TRACE, record)
            raise
        if _spent() > CAP_USD:
            raise GateFailure(f'OpenAI cap breached: {_spent():.6f} > {CAP_USD:.2f}')
        return cost
    openai.OpenAI = AuditedClient
    tutor_module.log_run = audited_log
    try:
        yield
    finally:
        openai.OpenAI = original_client
        tutor_module.log_run = original_log

def _run_case(case: dict, manifest: dict, baseline_store: dict) -> dict:
    from agents import v6_tutor_agent as tutor
    case = {**case, '_frozen_model': manifest['tutor']['model']}
    if tutor.MODEL != manifest['tutor']['model']:
        raise GateFailure('imported Tutor model mismatch')
    if _student_store_state() != baseline_store:
        raise GateFailure('student store changed before case')
    _append(TRACE, {'event': 'case_started', 'case_id': case['case_id'], 'base_prompt_id': case['base_prompt_id'], 'condition': case['condition'], 'execution_order': case['execution_order'], 'manifest_case_sha256': hashlib.sha256(_canonical({k: v for k, v in case.items() if k != '_frozen_model'}).encode()).hexdigest(), 'cost_before_usd': _spent()})
    started = time.perf_counter()
    try:
        with _audit_wrappers(case, tutor):
            result = tutor.answer(**tutor_args(case))
    except Exception as exc:
        _append(TRACE, {'event': 'case_failed', 'case_id': case['case_id'], 'condition': case['condition'], 'error': f'{type(exc).__name__}: {exc}', 'cost_after_usd': _spent()})
        raise
    attempts = _case_attempts(case['case_id'])
    outcome = _classify(result, len(attempts), case['condition'])
    if case['condition'] == 'E0' and attempts:
        raise GateFailure('E0 made a provider call')
    if case['condition'] != 'E0' and (not attempts):
        raise GateFailure('generated case has an incomplete trace')
    if any((row.get('error') for row in attempts)):
        raise GateFailure('provider or parsing attempt has an error')
    if _student_store_state() != baseline_store:
        raise GateFailure('student store changed during case')
    output = {'case_id': case['case_id'], 'base_prompt_id': case['base_prompt_id'], 'condition': case['condition'], 'execution_order': case['execution_order'], 'outcome': outcome, 'attempts': len(attempts), 'latency_ms_total': round((time.perf_counter() - started) * 1000, 1), 'result': result, 'result_sha256': hashlib.sha256(_canonical(result).encode('utf-8')).hexdigest()}
    _append(OUTPUTS, output)
    _append(TRACE, {'event': 'case_finished', 'case_id': case['case_id'], 'base_prompt_id': case['base_prompt_id'], 'condition': case['condition'], 'outcome': outcome, 'attempts': len(attempts), 'result_sha256': output['result_sha256'], 'cost_after_usd': _spent()})
    return output

def _summary(manifest: dict, baseline_store: dict) -> dict:
    rows = _records(OUTPUTS)
    finished = {row['case_id']: row for row in rows}
    generated = [row for row in rows if row['condition'] != 'E0']
    deterministic = [row for row in rows if row['condition'] == 'E0']
    counts = {name: sum((row['outcome'] == name for row in generated)) for name in ('first_pass', 'repaired', 'fallback', 'technical_failure')}
    n = len(generated)
    attempts = [row for row in _records(TRACE) if row.get('event') == 'attempt_logged']
    provider_responses = [row for row in _records(TRACE) if row.get('event') == 'provider_response']
    return {'schema_version': 'tutor-eval-t1-status-1.0.0', 'updated_at': _now(), 'frozen_manifest_sha256': _sha(MANIFEST), 'status': 'complete' if len(finished) == 144 else 'in_progress', 'completed_cases': len(finished), 'generated_cases': n, 'deterministic_e0_cases': len(deterministic), 'outcome_counts_generated': counts, 'outcome_rates_generated': {key: value / n if n else None for key, value in counts.items()}, 'provider_attempts': len(attempts), 'input_tokens': sum((int(row.get('input_tokens') or 0) for row in provider_responses)), 'output_tokens': sum((int(row.get('output_tokens') or 0) for row in provider_responses)), 'cost_usd': _spent(), 'cap_usd': CAP_USD, 'student_store_unchanged': _student_store_state() == baseline_store, 'student_store_baseline': baseline_store}

def run(stage: str) -> dict:
    _load_env()
    manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
    freeze = _preflight(manifest)
    OUT.mkdir(parents=True, exist_ok=True)
    baseline_path = OUT / 'student_store_baseline.json'
    if baseline_path.exists():
        baseline = json.loads(baseline_path.read_text(encoding='utf-8'))
    else:
        baseline = _student_store_state()
        _write_json(baseline_path, baseline)
        _append(TRACE, {'event': 'run_started', 'stage': 'T1', 'cap_usd': CAP_USD, 'manifest_sha256': _sha(MANIFEST), 'freeze_combined_sha256': freeze['combined_sha256'], 'source_snapshot': manifest['source_snapshot'], 'tutor': manifest['tutor'], 'student_store_baseline': baseline})
    if _student_store_state() != baseline:
        raise GateFailure('student store differs from the T1 baseline')
    cases = manifest['cases']
    smoke = min((c for c in cases if c['condition'] == 'E+'), key=lambda c: c['execution_order'])
    completed = _completed_ids()
    if stage == 'smoke':
        if completed:
            raise GateFailure('smoke stage refuses a non-empty run')
        output = _run_case(smoke, manifest, baseline)
        status = _summary(manifest, baseline)
        status.update({'smoke_case_id': smoke['case_id'], 'smoke_passed': output['outcome'] not in {'fallback', 'technical_failure'}})
        _write_json(STATUS, status)
        return status
    status = json.loads(STATUS.read_text(encoding='utf-8')) if STATUS.exists() else {}
    if not status.get('smoke_passed') or smoke['case_id'] not in completed:
        raise GateFailure('successful smoke result is required before remaining cases')
    for case in sorted(cases, key=lambda c: c['execution_order']):
        if case['case_id'] in completed:
            continue
        _preflight(manifest)
        _run_case(case, manifest, baseline)
        completed.add(case['case_id'])
        _write_json(STATUS, _summary(manifest, baseline) | {'smoke_case_id': smoke['case_id'], 'smoke_passed': True})
    final = _summary(manifest, baseline) | {'smoke_case_id': smoke['case_id'], 'smoke_passed': True}
    _write_json(STATUS, final)
    _append(TRACE, {'event': 'run_finished', **final})
    return final

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('stage', choices=('smoke', 'remaining'))
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.stage), ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        OUT.mkdir(parents=True, exist_ok=True)
        _append(TRACE, {'event': 'run_stopped', 'stage': args.stage, 'error': f'{type(exc).__name__}: {exc}', 'cost_usd': _spent()})
        print(f'T1 stopped: {type(exc).__name__}: {exc}', file=sys.stderr)
        return 2
if __name__ == '__main__':
    raise SystemExit(main())
