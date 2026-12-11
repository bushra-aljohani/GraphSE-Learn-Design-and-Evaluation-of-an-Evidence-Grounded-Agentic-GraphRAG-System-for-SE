"""Phase 5h durable records - SQLite (single-process transaction) or direct
Postgres (RLS-scoped, see PostgresDB in learner_model/db.py) backend,
picked automatically from whichever StudentDB instance is passed in.

The legacy Supabase REST adapter (SupabaseDB) is still not supported here:
its row-by-row PostgREST client cannot promise atomic grading, which is
exactly why direct-Postgres (PostgresDB) exists as the production path -
see docs/deployment/access-model.md.

V5 records are JSON snapshots indexed by owner/type/parent; events,
attempts, executions, help and evaluation kinds are append-only. For
SQLite this is enforced only in Python (`put()` below, as before). For
Postgres it is additionally enforced at the database level by the
`v5_records_append_only` trigger in scripts/migrations/0001_core_schema.sql
- a bug in this file cannot mutate a historical row on the Postgres path.

Ownership: every write is scoped to `row["student_id"]` for the duration
of its transaction; on Postgres this sets the RLS GUC the row-level
security policy on v5_records checks (own_rows, from the same migration),
so a write for the wrong student_id is rejected by the database itself,
not just by this module's bookkeeping.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import uuid
from learner_model.db import SQLiteDB, PostgresDB
APPEND_ONLY_KINDS = {'event', 'attempt', 'execution', 'help', 'evaluation'}
SQLITE_SCHEMA = 'CREATE TABLE IF NOT EXISTS v5_records (\n    record_id TEXT PRIMARY KEY,\n    kind TEXT NOT NULL,\n    student_id TEXT NOT NULL,\n    session_id TEXT,\n    activity_id TEXT,\n    turn_id TEXT,\n    created_at TEXT NOT NULL,\n    payload TEXT NOT NULL\n)'

def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')

def new_id(prefix):
    return f'{prefix}_{uuid.uuid4().hex}'

class UnsupportedStore(RuntimeError):
    pass

class _SQLiteOps:
    """SQLite dialect: one process-wide connection guarded by db._lock,
    BEGIN IMMEDIATE per logical transaction - unchanged from the original
    Phase 5h implementation."""

    def open_schema(self, db):
        with self.transaction(db) as conn:
            conn.execute(SQLITE_SCHEMA)
            conn.execute('CREATE INDEX IF NOT EXISTS v5_records_owner ON v5_records(student_id,kind,created_at)')
            conn.execute('CREATE INDEX IF NOT EXISTS v5_records_activity ON v5_records(activity_id,kind)')
            conn.execute('CREATE INDEX IF NOT EXISTS v5_records_session ON v5_records(session_id,kind)')
            conn.execute('CREATE INDEX IF NOT EXISTS v5_records_turn ON v5_records(turn_id,kind)')

    @contextmanager
    def transaction(self, db, *, student_id=None, is_admin=False):
        with db._lock:
            try:
                db.conn.execute('BEGIN IMMEDIATE')
                yield db.conn
                db.conn.commit()
            except BaseException:
                db.conn.rollback()
                raise

    def fetch_payload(self, conn, record_id):
        row = conn.execute('SELECT payload FROM v5_records WHERE record_id=?', (record_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def insert(self, conn, row, *, update):
        values = (row['record_id'], row['kind'], row['student_id'], row.get('session_id'), row.get('activity_id'), row.get('turn_id'), row['created_at'], json.dumps(row, ensure_ascii=False))
        sql = 'INSERT INTO v5_records VALUES (?,?,?,?,?,?,?,?)'
        if update:
            sql += ' ON CONFLICT(record_id) DO UPDATE SET payload=excluded.payload'
        conn.execute(sql, values)

    def query(self, conn, student_id, kind, session_id, activity_id, turn_id):
        clauses, args = (['student_id=?'], [student_id])
        for field, value in (('kind', kind), ('session_id', session_id), ('activity_id', activity_id), ('turn_id', turn_id)):
            if value is not None:
                clauses.append(f'{field}=?')
                args.append(value)
        rows = conn.execute('SELECT payload FROM v5_records WHERE ' + ' AND '.join(clauses) + ' ORDER BY created_at, rowid', args)
        return [json.loads(r[0]) for r in rows]

class _PostgresOps:
    """Postgres dialect: table/trigger/RLS already applied by
    scripts/migrations/0001_core_schema.sql (not created here). Each
    transaction is a pooled connection from PostgresDB, scoped via
    set_config('app.student_id'/'app.is_admin', ...) exactly like every
    other PostgresDB method - see learner_model/db.py."""

    def open_schema(self, db):
        pass

    @contextmanager
    def transaction(self, db, *, student_id=None, is_admin=False):
        with db._cursor(student_id=student_id, is_admin=is_admin) as cur:
            yield cur

    def fetch_payload(self, conn, record_id):
        conn.execute('SELECT payload FROM v5_records WHERE record_id=%s', (record_id,))
        row = conn.fetchone()
        return row['payload'] if row else None

    def insert(self, conn, row, *, update):
        from psycopg2.extras import Json
        sql = 'INSERT INTO v5_records (record_id, kind, student_id, session_id, activity_id, turn_id, created_at, payload) VALUES (%(record_id)s,%(kind)s,%(student_id)s,%(session_id)s,%(activity_id)s,%(turn_id)s,%(created_at)s,%(payload)s)'
        if update:
            sql += ' ON CONFLICT (record_id) DO UPDATE SET payload=EXCLUDED.payload'
        params = {'record_id': row['record_id'], 'kind': row['kind'], 'student_id': row['student_id'], 'session_id': row.get('session_id'), 'activity_id': row.get('activity_id'), 'turn_id': row.get('turn_id'), 'created_at': row['created_at'], 'payload': Json(row)}
        conn.execute(sql, params)

    def query(self, conn, student_id, kind, session_id, activity_id, turn_id):
        clauses, params = (['student_id=%(student_id)s'], {'student_id': student_id})
        for field, value in (('kind', kind), ('session_id', session_id), ('activity_id', activity_id), ('turn_id', turn_id)):
            if value is not None:
                clauses.append(f'{field}=%({field})s')
                params[field] = value
        conn.execute(f"SELECT payload FROM v5_records WHERE {' AND '.join(clauses)} ORDER BY created_at, record_id", params)
        return [r['payload'] for r in conn.fetchall()]

class V5Store:

    def __init__(self, db):
        if isinstance(db, SQLiteDB):
            self.ops = _SQLiteOps()
        elif isinstance(db, PostgresDB):
            self.ops = _PostgresOps()
        else:
            raise UnsupportedStore('Student v5 durable tracking requires the SQLite or direct-Postgres backend (learner_model.db.PostgresDB). The legacy Supabase REST adapter cannot guarantee atomic grading.')
        self.db = db
        self.ops.open_schema(db)

    @contextmanager
    def transaction(self, *, student_id=None, is_admin=False):
        with self.ops.transaction(self.db, student_id=student_id, is_admin=is_admin) as conn:
            yield conn

    def get(self, record_id, *, conn=None, student_id=None):
        """student_id, when known (e.g. via owned()), scopes the read to
        that student's rows on Postgres - a record belonging to someone
        else comes back as None from RLS, not just from the caller's own
        comparison. When student_id is unknown (bare existence checks,
        e.g. inside event()'s dedup path) the read runs admin-scoped,
        matching SQLite's total absence of row-level restriction today."""
        if conn is None:
            with self.transaction(student_id=student_id, is_admin=student_id is None) as tx:
                return self.get(record_id, conn=tx)
        return self.ops.fetch_payload(conn, record_id)

    def owned(self, record_id, student_id, *, kind=None, conn=None):
        row = self.get(record_id, conn=conn, student_id=student_id)
        if not row or row['student_id'] != student_id or (kind and row['kind'] != kind):
            raise KeyError('Record not found for this student')
        return row

    def put(self, row, *, conn=None, update=False):
        if conn is None:
            with self.transaction(student_id=row['student_id']) as tx:
                return self.put(row, conn=tx, update=update)
        if update and row['kind'] in APPEND_ONLY_KINDS:
            raise ValueError('Historical records cannot be overwritten')
        self.ops.insert(conn, row, update=update)
        return row

    def rows(self, student_id, *, kind=None, session_id=None, activity_id=None, turn_id=None, conn=None):
        if conn is None:
            with self.transaction(student_id=student_id) as tx:
                return self.rows(student_id, kind=kind, session_id=session_id, activity_id=activity_id, turn_id=turn_id, conn=tx)
        return self.ops.query(conn, student_id, kind, session_id, activity_id, turn_id)

    def make(self, kind, owner, **payload):
        return {'record_id': new_id(kind), 'kind': kind, 'student_id': owner['student_id'], 'session_id': owner.get('session_id'), 'activity_id': owner.get('activity_id'), 'turn_id': owner.get('turn_id'), 'created_at': now(), 'schema_version': '5h.1', **payload}

    def event(self, owner, event_type, *, conn=None, event_id=None, **payload):
        row = self.make('event', owner, event_type=event_type, **payload)
        if event_id:
            row['record_id'] = event_id
            existing = self.get(event_id, conn=conn, student_id=owner['student_id'])
            if existing:
                if existing['student_id'] != owner['student_id'] or existing.get('turn_id') != owner.get('turn_id'):
                    raise ValueError('Event identifier already belongs to another activity')
                return existing
        return self.put(row, conn=conn)
