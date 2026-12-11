"""Durable append-only store for research/operational records that are NOT
per-student data: LLM cost/run logs (eval/cost_ledger.py), asset
evaluation scores (eval/asset_eval.py), and graph-review verdicts
(review/store.py) - see scripts/migrations/0003_research_records_schema.sql.

Same DATABASE_URL-driven backend selection as learner_model.db.get_db():
Postgres when DATABASE_URL is set (what the deployed services use - a
Cloud Run restart wipes local files, so this is the only durable copy),
a local file/sqlite otherwise (unchanged local-dev behavior - each
caller's existing local write stays exactly as it was; historical
development records stay local-only, per the readiness review's item 2
scope note).

log_record does NOT catch its own failures - if DATABASE_URL is
configured, a write that fails raises, same "fail clearly instead of
silently losing data" principle as learner_model.db.ProductionBackendRequired.
"""
from __future__ import annotations
import json
import os
from datetime import datetime, timezone

class ProductionBackendRequired(RuntimeError):
    pass

def _database_url() -> str:
    url = os.environ.get('DATABASE_URL', '').strip()
    if not url and os.environ.get('APP_ENV', '').strip().lower() == 'production':
        raise ProductionBackendRequired('APP_ENV=production but no DATABASE_URL is set - research records (cost ledger / asset eval / review verdicts) would silently be lost on restart.')
    return url

def is_durable_backend_configured() -> bool:
    return bool(os.environ.get('DATABASE_URL', '').strip())

def _connect():
    import psycopg2
    import psycopg2.extras
    conn = psycopg2.connect(_database_url())
    return conn

def log_record(source: str, payload: dict) -> None:
    """No-op when DATABASE_URL isn't set (local dev - the caller's own
    local file/sqlite write is the only copy, exactly as before this
    module existed). Raises on failure when it IS set - never silently
    drops a record the deployed service is relying on for durability."""
    url = _database_url()
    if not url:
        return
    conn = _connect()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute("SELECT set_config('app.is_admin', 'true', true)")
                cur.execute('INSERT INTO research_records (source, payload) VALUES (%s, %s)', (source, json.dumps(payload, default=str)))
    finally:
        conn.close()

def query_records(source: str, limit: int=1000) -> list[dict]:
    """Raises if DATABASE_URL isn't set - callers use this only on the
    "read back what we durably stored" path, which only makes sense once
    there's a durable backend to read from; local dev keeps reading its
    own local file/sqlite directly instead of calling this."""
    conn = _connect()
    try:
        import psycopg2.extras
        with conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT set_config('app.is_admin', 'true', true)")
                cur.execute('SELECT payload, created_at FROM research_records WHERE source=%s ORDER BY id DESC LIMIT %s', (source, limit))
                rows = cur.fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        row = dict(r['payload'])
        row['_logged_at'] = r['created_at'].isoformat()
        out.append(row)
    return out
