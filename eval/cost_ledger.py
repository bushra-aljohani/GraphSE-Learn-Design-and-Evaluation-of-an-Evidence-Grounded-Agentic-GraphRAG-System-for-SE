"""
Shared cost/run logging for every LLM call in Phase 2 (extraction, judge,
canonicalization). Writes to BOTH:
  - runs.db (sqlite, gitignored)      - full raw request/response for audit
  - data/cost_ledger.csv (tracked)    - one row per call, for the cost report
    required by the Phase 2 acceptance criteria ("cost_ledger.csv has real
    token/$ rows").

Import and call log_run(...) from any step - do not write these files
directly elsewhere, so there's exactly one code path for cost accounting.

Readiness review item 2: the local runs.db/CSV above are NOT durable on a
deployed (Cloud Run) service - its filesystem is wiped on every restart.
Every call here also durably logs via learner_model.research_log (a no-op
locally when DATABASE_URL isn't set, so this file's local-dev behavior is
unchanged; on the deployed services it's the only copy that survives a
restart) - see that module's docstring.
"""
import csv
import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from learner_model.research_log import log_record
REPO_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = REPO_ROOT / 'runs.db'
CSV_PATH = REPO_ROOT / 'data' / 'cost_ledger.csv'
CSV_HEADER = ['timestamp', 'category', 'provider', 'model', 'step', 'ref_id', 'input_tokens', 'output_tokens', 'cost_usd', 'notes', 'latency_ms', 'error']
PRICING = {'gpt-4o-2024-08-06': (2.5, 10.0), 'gpt-4o': (2.5, 10.0), 'gpt-4o-mini': (0.15, 0.6), 'text-embedding-3-small': (0.02, 0.0), 'deepseek-chat': (0.27, 1.1), 'deepseek-flash': (0.27, 1.1), 'deepseek-reasoner': (0.55, 2.19)}

def _init_db(conn):
    conn.execute('\n        CREATE TABLE IF NOT EXISTS runs (\n            id INTEGER PRIMARY KEY AUTOINCREMENT,\n            timestamp TEXT, category TEXT, provider TEXT, model TEXT,\n            step TEXT, ref_id TEXT, input_tokens INTEGER, output_tokens INTEGER,\n            cost_usd REAL, notes TEXT,\n            request_json TEXT, response_json TEXT\n        )\n        ')
    for col in ('latency_ms REAL', 'error TEXT'):
        try:
            conn.execute(f'ALTER TABLE runs ADD COLUMN {col}')
        except sqlite3.OperationalError:
            pass
    conn.commit()

def estimate_cost(model: str, input_tokens: int | None, output_tokens: int | None) -> float | None:
    if model not in PRICING or input_tokens is None or output_tokens is None:
        return None
    in_rate, out_rate = PRICING[model]
    return round(input_tokens / 1000000 * in_rate + output_tokens / 1000000 * out_rate, 6)

def log_run(*, category: str, provider: str, model: str, step: str, ref_id: str, input_tokens: int | None, output_tokens: int | None, notes: str='', request: dict | None=None, response: dict | None=None, latency_ms: float | None=None, error: str | None=None, trace_context: dict | None=None) -> float | None:
    cost = estimate_cost(model, input_tokens, output_tokens)
    ts = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    conn = sqlite3.connect(DB_PATH)
    _init_db(conn)
    conn.execute('INSERT INTO runs (timestamp, category, provider, model, step, ref_id, input_tokens, output_tokens, cost_usd, notes, request_json, response_json, latency_ms, error) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)', (ts, category, provider, model, step, ref_id, input_tokens, output_tokens, cost, notes, json.dumps({**(request or {}), 'trace_context': trace_context}) if trace_context else json.dumps(request) if request is not None else None, json.dumps(response) if response is not None else None, latency_ms, error))
    conn.commit()
    conn.close()
    is_new = not CSV_PATH.exists()
    CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    with CSV_PATH.open('a', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        if is_new:
            writer.writerow(CSV_HEADER)
        writer.writerow([ts, category, provider, model, step, ref_id, input_tokens, output_tokens, cost, notes, latency_ms, error])
    log_record('cost_ledger', {'timestamp': ts, 'category': category, 'provider': provider, 'model': model, 'step': step, 'ref_id': ref_id, 'input_tokens': input_tokens, 'output_tokens': output_tokens, 'cost_usd': cost, 'notes': notes, 'latency_ms': latency_ms, 'error': error, **({'trace_context': trace_context} if trace_context else {})})
    return cost

def audit_hash(value) -> str:
    """Hash a preserved JSON value; not a substitute for preserving its bytes."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()

def protect_generation_payload(payload: dict) -> dict:
    """MCQ audit only: omit credentials/identity fields and redact known secrets.

    Raw model content and answer keys belong in the restricted research store,
    never CSV or public API responses. This is credential protection, not a
    general-purpose PII detector. MCQ callers must not pass learner transcripts.
    """
    sensitive = {'api_key', 'authorization', 'password', 'secret', 'access_token', 'refresh_token', 'cookie', 'study_code', 'student_name', 'email', 'database_url', 'supabase_key', 'student_id'}
    secrets = [v for k, v in os.environ.items() if len(v) >= 8 and (k.endswith(('_KEY', '_TOKEN', '_PASSWORD', '_SECRET')) or k in {'DATABASE_URL', 'SUPABASE_URL'})]
    redacted = False

    def clean(value):
        nonlocal redacted
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                if key.lower() in sensitive or key.lower().endswith(('_api_key', '_password', '_secret')):
                    result[key] = '[REDACTED]'
                    redacted = True
                else:
                    result[key] = clean(item)
            return result
        if isinstance(value, (list, tuple)):
            return [clean(item) for item in value]
        if isinstance(value, str):
            original = value
            for secret in sorted(secrets, key=len, reverse=True):
                value = value.replace(secret, '[REDACTED]')
            value = re.sub('\\bsk-[A-Za-z0-9_-]{12,}', '[REDACTED]', value)
            value = re.sub('(?i)Bearer\\s+[A-Za-z0-9._~+/-]+=*', 'Bearer [REDACTED]', value)
            value = re.sub('(\\w+://)[^\\s/@]+:[^\\s/@]+@', '\\1[REDACTED]@', value)
            redacted = redacted or original != value
        return value
    result = clean(payload)
    result['redacted'] = redacted
    return result

def log_generation_event(event: dict) -> dict:
    """Append an MCQ event to existing runs/research_records, without billing it.

    No new table, CSV rows or student-facing endpoint. A failed write raises;
    generation must not retry a model call just because its audit write failed.
    """
    event = protect_generation_payload(event)
    event['timestamp'] = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
    event['payload_sha256'] = audit_hash(event)
    _append_generation_event(event)
    try:
        log_record('mcq_generation', event)
    except Exception:
        failure = {'schema_version': 'mcq-trace-v1', 'trace_id': event['trace_id'], 'event_id': uuid.uuid4().hex, 'sequence': event['sequence'] + 1, 'event_type': 'audit_write_failed', 'failed_event_id': event['event_id'], 'sink': 'research_records', 'redacted': False, 'timestamp': datetime.now(timezone.utc).isoformat(timespec='milliseconds')}
        failure['payload_sha256'] = audit_hash(failure)
        _append_generation_event(failure)
        raise
    return event

def _append_generation_event(event: dict) -> None:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    try:
        _init_db(conn)
        conn.execute("INSERT INTO runs\n            (timestamp, category, step, ref_id, request_json)\n            VALUES (?, 'MCQTrace', ?, ?, ?)", (event['timestamp'], event['event_type'], event['trace_id'], json.dumps(event, ensure_ascii=False)))
        conn.commit()
    finally:
        conn.close()

def reconstruct_generation(events: list[dict], trace_id: str) -> dict:
    """Offline projection of persisted events, including unfinished requests.

    Mirrored copies deduplicate by event_id. No calls, writes or mastery effects.
    Missing/gapped events never become a completed scientific observation.
    """
    selected = {}
    integrity_ok = True
    for event in events:
        if event.get('trace_id') != trace_id:
            continue
        payload = {k: v for k, v in event.items() if k not in {'payload_sha256', '_logged_at'}}
        integrity_ok = integrity_ok and event.get('payload_sha256') == audit_hash(payload)
        old = selected.get(event['event_id'])
        if old and old.get('payload_sha256') != event.get('payload_sha256'):
            integrity_ok = False
        selected[event['event_id']] = event
    rows = sorted(selected.values(), key=lambda e: e['sequence'])
    complete = integrity_ok and bool(rows) and (rows[0]['event_type'] == 'request_started')
    complete = complete and [e['sequence'] for e in rows] == list(range(1, len(rows) + 1))
    terminal = rows[-1] if rows and rows[-1]['event_type'] == 'request_finished' else None
    complete = bool(complete and terminal)
    calls = [e for e in rows if e['event_type'] == 'attempt_finished']
    costs = [e.get('cost_usd') for e in calls if e.get('provider_called')]
    stages = {}
    for e in calls:
        stage = stages.setdefault(e.get('call_stage') or 'item', {'attempts': 0, 'provider_calls': 0, 'outcomes': [], 'known_cost_usd': 0.0, 'cost_complete': True})
        stage['attempts'] += 1
        stage['outcomes'].append(e.get('outcome'))
        if e.get('provider_called'):
            stage['provider_calls'] += 1
            stage['known_cost_usd'] += e.get('cost_usd') or 0.0
        stage['cost_complete'] = stage['cost_complete'] and complete and e.get('cost_complete', False)
    decisions = ('spec_lookup', 'spec_ineligible', 'spec_abstained', 'spec_rejected', 'spec_validated', 'candidate_rejected', 'judge_not_accepted', 'release_decision', 'research_item_recorded', 'ecd_pipeline_finished')
    pipeline = {kind: [e for e in rows if e['event_type'] == kind] for kind in decisions}
    return {'trace_id': trace_id, 'status': terminal['outcome'] if complete else 'incomplete', 'stages': stages, 'pipeline': {k: v for k, v in pipeline.items() if v}, 'trace_complete': complete, 'integrity_ok': integrity_ok, 'events': rows, 'replay_inputs_complete': complete and (not any((e.get('redacted') for e in rows))), 'known_cost_usd': sum((c for c in costs if c is not None)), 'cost_complete': complete and all((e.get('cost_complete', False) for e in calls)), 'attempts': [{'attempt_id': e['attempt_id'], 'events': [r for r in rows if r.get('attempt_id') == e['attempt_id']]} for e in rows if e['event_type'] == 'attempt_started']}

def log_reported_cost(*, category: str, provider: str, model: str, step: str, ref_id: str, cost_usd: float, notes: str=''):
    """For calls priced per-page/per-doc rather than per-token (parser APIs),
    where estimate_cost's token-based PRICING table doesn't apply - logs the
    provider's own reported (or our best-effort estimated) $ figure as an
    explicit row, still going through the one CSV_HEADER schema."""
    ts = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    is_new = not CSV_PATH.exists()
    CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    with CSV_PATH.open('a', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        if is_new:
            writer.writerow(CSV_HEADER)
        writer.writerow([ts, category, provider, model, step, ref_id, 0, 0, cost_usd, notes])
    log_record('cost_ledger', {'timestamp': ts, 'category': category, 'provider': provider, 'model': model, 'step': step, 'ref_id': ref_id, 'input_tokens': 0, 'output_tokens': 0, 'cost_usd': cost_usd, 'notes': notes})
