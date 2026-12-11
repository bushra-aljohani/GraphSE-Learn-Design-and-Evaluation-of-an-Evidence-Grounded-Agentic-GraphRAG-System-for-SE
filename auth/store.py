"""Dual-backend (SQLite / direct Postgres) storage for study-code and
admin-Google-account authentication - same SQLite-or-Postgres dispatch
pattern as learner_model/v5_store.py's V5Store, for the same reason: these
tables need to work identically in local dev (SQLite) and behind Cloud Run
(PostgresDB), and Postgres's RLS is the enforcement boundary in production.

None of these six tables are student- or admin-facing "my data" - only
auth/service.py ever reads or writes them, always with an admin-scoped
transaction (see PostgresDB's RLS policy on them: admin_only, in
scripts/migrations/0002_auth_schema.sql). A student's own identity is
established by resolving their session cookie's hash to a student_id
BEFORE any student-scoped (app.student_id) transaction is opened for the
rest of that request - see auth/deps.py.

Every method below takes the open transaction (`conn`, from `transaction()`)
and returns plain dicts/values - never a raw cursor/connection - so caller
code in auth/service.py never has to know which backend it's talking to.
"""
from __future__ import annotations
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from learner_model.db import PostgresDB, SQLiteDB
SQLITE_SCHEMA = ['CREATE TABLE IF NOT EXISTS study_codes (\n        code_hash TEXT PRIMARY KEY, student_id TEXT NOT NULL,\n        created_at TEXT NOT NULL, revoked_at TEXT\n    )', 'CREATE UNIQUE INDEX IF NOT EXISTS study_codes_active_student_idx ON study_codes(student_id) WHERE revoked_at IS NULL', 'CREATE TABLE IF NOT EXISTS auth_sessions (\n        token_hash TEXT PRIMARY KEY, student_id TEXT NOT NULL,\n        created_at TEXT NOT NULL, expires_at TEXT NOT NULL, revoked_at TEXT,\n        last_seen_at TEXT NOT NULL, user_agent TEXT\n    )', 'CREATE TABLE IF NOT EXISTS login_attempts (\n        id INTEGER PRIMARY KEY AUTOINCREMENT, bucket_key TEXT NOT NULL,\n        attempted_at TEXT NOT NULL, success INTEGER NOT NULL\n    )', 'CREATE TABLE IF NOT EXISTS admin_accounts (\n        email TEXT PRIMARY KEY, added_at TEXT NOT NULL, revoked_at TEXT,\n        access_code_hash TEXT\n    )', 'CREATE TABLE IF NOT EXISTS admin_sessions (\n        token_hash TEXT PRIMARY KEY, email TEXT NOT NULL,\n        created_at TEXT NOT NULL, expires_at TEXT NOT NULL, revoked_at TEXT,\n        last_seen_at TEXT NOT NULL\n    )', 'CREATE TABLE IF NOT EXISTS class_sessions (\n        session_token TEXT PRIMARY KEY, cohort_label TEXT NOT NULL, class_size INTEGER NOT NULL,\n        issue_cap INTEGER NOT NULL, issued_count INTEGER NOT NULL DEFAULT 0, is_test INTEGER NOT NULL DEFAULT 0,\n        created_by TEXT NOT NULL, created_at TEXT NOT NULL, closes_at TEXT NOT NULL, closed_at TEXT\n    )', 'CREATE TABLE IF NOT EXISTS cohort_members (\n        student_id TEXT PRIMARY KEY, session_token TEXT NOT NULL, cohort_label TEXT NOT NULL,\n        is_test INTEGER NOT NULL DEFAULT 0, joined_at TEXT NOT NULL\n    )', 'CREATE TABLE IF NOT EXISTS auth_events (\n        id INTEGER PRIMARY KEY AUTOINCREMENT, event TEXT NOT NULL, student_id TEXT, session_token TEXT,\n        bucket_key TEXT, at TEXT NOT NULL\n    )', 'CREATE TABLE IF NOT EXISTS recovery_names (\n        student_id TEXT PRIMARY KEY, name TEXT NOT NULL, updated_at TEXT NOT NULL\n    )']

def now() -> datetime:
    return datetime.now(timezone.utc)

def iso(dt: datetime) -> str:
    return dt.isoformat(timespec='milliseconds').replace('+00:00', 'Z')

class UnsupportedStore(RuntimeError):
    pass

class _SQLiteOps:
    pg = False

    def open_schema(self, db):
        with db._lock:
            for stmt in SQLITE_SCHEMA:
                db.conn.execute(stmt)
            columns = {row[1] for row in db.conn.execute('PRAGMA table_info(admin_accounts)').fetchall()}
            if 'access_code_hash' not in columns:
                db.conn.execute('ALTER TABLE admin_accounts ADD COLUMN access_code_hash TEXT')
            columns = {row[1] for row in db.conn.execute('PRAGMA table_info(study_codes)').fetchall()}
            if 'code_prefix' not in columns:
                db.conn.execute('ALTER TABLE study_codes ADD COLUMN code_prefix TEXT')
            db.conn.execute('CREATE INDEX IF NOT EXISTS study_codes_prefix_idx ON study_codes(code_prefix) WHERE revoked_at IS NULL')
            db.conn.commit()

    @contextmanager
    def transaction(self, db):
        with db._lock:
            try:
                db.conn.execute('BEGIN IMMEDIATE')
                yield db.conn
                db.conn.commit()
            except BaseException:
                db.conn.rollback()
                raise

    def run(self, conn, sql, params):
        """conn is the raw sqlite3.Connection; execute() returns a NEW
        cursor each call (sqlite3's convenience behavior) - return that
        cursor so the caller fetches from the right object."""
        return conn.execute(sql, params)

class _PostgresOps:
    pg = True

    def open_schema(self, db):
        pass

    @contextmanager
    def transaction(self, db):
        with db._cursor(is_admin=True) as cur:
            yield cur

    def run(self, conn, sql, params):
        """conn IS the psycopg2 cursor already (from PostgresDB._cursor) -
        execute() returns None; fetch from this same object."""
        conn.execute(sql, params)
        return conn

class AuthStore:

    def __init__(self, db):
        if isinstance(db, SQLiteDB):
            self.ops = _SQLiteOps()
        elif isinstance(db, PostgresDB):
            self.ops = _PostgresOps()
        else:
            raise UnsupportedStore('Auth requires the SQLite or direct-Postgres backend (learner_model.db.PostgresDB).')
        self.pg = self.ops.pg
        self.db = db
        self.ops.open_schema(db)

    @contextmanager
    def transaction(self):
        with self.ops.transaction(self.db) as conn:
            yield conn

    def _sql(self, sqlite_sql: str, pg_sql: str) -> str:
        return pg_sql if self.pg else sqlite_sql

    def _one(self, conn, sqlite_sql, pg_sql, params) -> dict | None:
        cur = self.ops.run(conn, self._sql(sqlite_sql, pg_sql), params)
        row = cur.fetchone()
        return dict(row) if row is not None else None

    def _all(self, conn, sqlite_sql, pg_sql, params) -> list[dict]:
        cur = self.ops.run(conn, self._sql(sqlite_sql, pg_sql), params)
        return [dict(r) for r in cur.fetchall()]

    def _write(self, conn, sqlite_sql, pg_sql, params) -> None:
        self.ops.run(conn, self._sql(sqlite_sql, pg_sql), params)

    def revoke_active_study_code(self, conn, student_id: str) -> None:
        self._write(conn, 'UPDATE study_codes SET revoked_at=? WHERE student_id=? AND revoked_at IS NULL', 'UPDATE study_codes SET revoked_at=NOW() WHERE student_id=%s AND revoked_at IS NULL', (iso(now()), student_id) if not self.pg else (student_id,))

    def insert_study_code(self, conn, *, code_hash: str, student_id: str, code_prefix: str | None=None) -> None:
        self._write(conn, 'INSERT INTO study_codes (code_hash, student_id, created_at, code_prefix) VALUES (?, ?, ?, ?)', 'INSERT INTO study_codes (code_hash, student_id, created_at, code_prefix) VALUES (%s, %s, NOW(), %s)', (code_hash, student_id, iso(now()), code_prefix) if not self.pg else (code_hash, student_id, code_prefix))

    def candidate_codes(self, conn, code_prefix: str) -> list[dict]:
        """Indexed lookup (step 2): the active codes sharing the first group of the submitted code,
        plus any older code issued before prefixes were stored (code_prefix IS NULL). Only these are
        Argon2-verified, so a login no longer costs one verification per participant."""
        return self._all(conn, 'SELECT code_hash, student_id FROM study_codes WHERE revoked_at IS NULL AND (code_prefix=? OR code_prefix IS NULL)', 'SELECT code_hash, student_id FROM study_codes WHERE revoked_at IS NULL AND (code_prefix=%s OR code_prefix IS NULL)', (code_prefix,))

    def all_active_codes(self, conn) -> list[dict]:
        """Every active {code_hash, student_id} - argon2 hashes aren't
        lookup-able by plaintext directly, so redeem_study_code (see
        auth/service.py) verifies the submitted code against each of these
        rather than a WHERE code_hash=<computed hash> (argon2 salts each
        hash differently on purpose)."""
        return self._all(conn, 'SELECT code_hash, student_id FROM study_codes WHERE revoked_at IS NULL', 'SELECT code_hash, student_id FROM study_codes WHERE revoked_at IS NULL', ())

    def insert_session(self, conn, *, token_hash: str, student_id: str, expires_at: datetime, user_agent: str | None) -> None:
        self._write(conn, 'INSERT INTO auth_sessions (token_hash, student_id, created_at, expires_at, last_seen_at, user_agent) VALUES (?,?,?,?,?,?)', 'INSERT INTO auth_sessions (token_hash, student_id, expires_at, last_seen_at, user_agent) VALUES (%s,%s,%s,NOW(),%s)', (token_hash, student_id, iso(now()), iso(expires_at), iso(now()), user_agent) if not self.pg else (token_hash, student_id, iso(expires_at), user_agent))

    def find_session(self, conn, token_hash: str) -> dict | None:
        return self._one(conn, 'SELECT * FROM auth_sessions WHERE token_hash=?', 'SELECT * FROM auth_sessions WHERE token_hash=%s', (token_hash,))

    def touch_session(self, conn, token_hash: str) -> None:
        self._write(conn, 'UPDATE auth_sessions SET last_seen_at=? WHERE token_hash=?', 'UPDATE auth_sessions SET last_seen_at=NOW() WHERE token_hash=%s', (iso(now()), token_hash) if not self.pg else (token_hash,))

    def revoke_session(self, conn, token_hash: str) -> None:
        self._write(conn, 'UPDATE auth_sessions SET revoked_at=? WHERE token_hash=?', 'UPDATE auth_sessions SET revoked_at=NOW() WHERE token_hash=%s', (iso(now()), token_hash) if not self.pg else (token_hash,))

    def revoke_all_sessions_for_student(self, conn, student_id: str) -> None:
        self._write(conn, 'UPDATE auth_sessions SET revoked_at=? WHERE student_id=? AND revoked_at IS NULL', 'UPDATE auth_sessions SET revoked_at=NOW() WHERE student_id=%s AND revoked_at IS NULL', (iso(now()), student_id) if not self.pg else (student_id,))

    def record_login_attempt(self, conn, *, bucket_key: str, success: bool) -> None:
        self._write(conn, 'INSERT INTO login_attempts (bucket_key, attempted_at, success) VALUES (?,?,?)', 'INSERT INTO login_attempts (bucket_key, attempted_at, success) VALUES (%s,NOW(),%s)', (bucket_key, iso(now()), int(success)) if not self.pg else (bucket_key, success))

    def recent_failed_attempts(self, conn, *, bucket_key: str, window: timedelta) -> int:
        since = iso(now() - window)
        row = self._one(conn, 'SELECT count(*) AS n FROM login_attempts WHERE bucket_key=? AND success=0 AND attempted_at>=?', 'SELECT count(*) AS n FROM login_attempts WHERE bucket_key=%s AND success=false AND attempted_at>=%s', (bucket_key, since))
        return int(row['n']) if row else 0

    def insert_class_session(self, conn, *, session_token, cohort_label, class_size, issue_cap, is_test, created_by, closes_at: datetime) -> None:
        self._write(conn, 'INSERT INTO class_sessions (session_token, cohort_label, class_size, issue_cap, issued_count, is_test, created_by, created_at, closes_at) VALUES (?,?,?,?,0,?,?,?,?)', 'INSERT INTO class_sessions (session_token, cohort_label, class_size, issue_cap, issued_count, is_test, created_by, closes_at) VALUES (%s,%s,%s,%s,0,%s,%s,%s)', (session_token, cohort_label, class_size, issue_cap, int(is_test), created_by, iso(now()), iso(closes_at)) if not self.pg else (session_token, cohort_label, class_size, issue_cap, bool(is_test), created_by, iso(closes_at)))

    def find_class_session(self, conn, session_token: str) -> dict | None:
        return self._one(conn, 'SELECT * FROM class_sessions WHERE session_token=?', 'SELECT * FROM class_sessions WHERE session_token=%s', (session_token,))

    def list_class_sessions(self, conn) -> list[dict]:
        return self._all(conn, 'SELECT * FROM class_sessions ORDER BY created_at DESC', 'SELECT * FROM class_sessions ORDER BY created_at DESC', ())

    def close_class_session(self, conn, session_token: str) -> None:
        self._write(conn, 'UPDATE class_sessions SET closed_at=? WHERE session_token=? AND closed_at IS NULL', 'UPDATE class_sessions SET closed_at=NOW() WHERE session_token=%s AND closed_at IS NULL', (iso(now()), session_token) if not self.pg else (session_token,))

    def reserve_issue_slot(self, conn, session_token: str) -> bool:
        """Atomically counts one issued code if the session is open, unexpired and under its cap."""
        cur = self.ops.run(conn, self._sql('UPDATE class_sessions SET issued_count=issued_count+1 WHERE session_token=? AND closed_at IS NULL AND closes_at>? AND issued_count<issue_cap', 'UPDATE class_sessions SET issued_count=issued_count+1 WHERE session_token=%s AND closed_at IS NULL AND closes_at>NOW() AND issued_count<issue_cap'), (session_token, iso(now())) if not self.pg else (session_token,))
        return cur.rowcount == 1

    def insert_cohort_member(self, conn, *, student_id, session_token, cohort_label, is_test) -> None:
        self._write(conn, 'INSERT INTO cohort_members (student_id, session_token, cohort_label, is_test, joined_at) VALUES (?,?,?,?,?)', 'INSERT INTO cohort_members (student_id, session_token, cohort_label, is_test) VALUES (%s,%s,%s,%s)', (student_id, session_token, cohort_label, int(is_test), iso(now())) if not self.pg else (student_id, session_token, cohort_label, bool(is_test)))

    def test_cohort_student_ids(self, conn) -> list[str]:
        return [r['student_id'] for r in self._all(conn, 'SELECT student_id FROM cohort_members WHERE is_test=1', 'SELECT student_id FROM cohort_members WHERE is_test', ())]

    def log_auth_event(self, conn, *, event: str, student_id=None, session_token=None, bucket_key=None) -> None:
        self._write(conn, 'INSERT INTO auth_events (event, student_id, session_token, bucket_key, at) VALUES (?,?,?,?,?)', 'INSERT INTO auth_events (event, student_id, session_token, bucket_key) VALUES (%s,%s,%s,%s)', (event, student_id, session_token, bucket_key, iso(now())) if not self.pg else (event, student_id, session_token, bucket_key))

    def auth_events(self, conn, *, session_token=None) -> list[dict]:
        if session_token is None:
            return self._all(conn, 'SELECT * FROM auth_events ORDER BY id', 'SELECT * FROM auth_events ORDER BY id', ())
        return self._all(conn, 'SELECT * FROM auth_events WHERE session_token=? ORDER BY id', 'SELECT * FROM auth_events WHERE session_token=%s ORDER BY id', (session_token,))

    def set_recovery_name(self, conn, student_id: str, name: str) -> None:
        self._write(conn, 'INSERT INTO recovery_names (student_id, name, updated_at) VALUES (?,?,?) ON CONFLICT(student_id) DO UPDATE SET name=excluded.name, updated_at=excluded.updated_at', 'INSERT INTO recovery_names (student_id, name, updated_at) VALUES (%s,%s,NOW()) ON CONFLICT(student_id) DO UPDATE SET name=EXCLUDED.name, updated_at=NOW()', (student_id, name, iso(now())) if not self.pg else (student_id, name))

    def delete_recovery_name(self, conn, student_id: str) -> None:
        self._write(conn, 'DELETE FROM recovery_names WHERE student_id=?', 'DELETE FROM recovery_names WHERE student_id=%s', (student_id,))

    def get_recovery_name(self, conn, student_id: str) -> str | None:
        row = self._one(conn, 'SELECT name FROM recovery_names WHERE student_id=?', 'SELECT name FROM recovery_names WHERE student_id=%s', (student_id,))
        return row['name'] if row else None

    def search_recovery_names(self, conn, query: str, limit: int) -> list[dict]:
        """Case-insensitive substring match, with the cohort a participant joined through (if any)."""
        pattern = '%' + query.lower().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        return self._all(conn, "SELECT r.student_id, r.name, r.updated_at, m.cohort_label FROM recovery_names r LEFT JOIN cohort_members m ON m.student_id=r.student_id WHERE lower(r.name) LIKE ? ESCAPE '\\' ORDER BY r.name LIMIT ?", "SELECT r.student_id, r.name, r.updated_at, m.cohort_label FROM recovery_names r LEFT JOIN cohort_members m ON m.student_id=r.student_id WHERE lower(r.name) LIKE %s ESCAPE '\\' ORDER BY r.name LIMIT %s", (pattern, limit))

    def is_admin_allowlisted(self, conn, email: str) -> bool:
        row = self._one(conn, 'SELECT 1 AS x FROM admin_accounts WHERE email=? AND revoked_at IS NULL', 'SELECT 1 AS x FROM admin_accounts WHERE email=%s AND revoked_at IS NULL', (email,))
        return row is not None

    def upsert_admin_access_code(self, conn, *, admin_id: str, code_hash: str) -> None:
        self._write(conn, 'INSERT INTO admin_accounts (email, added_at, revoked_at, access_code_hash) VALUES (?,?,NULL,?) ON CONFLICT(email) DO UPDATE SET revoked_at=NULL, access_code_hash=excluded.access_code_hash', 'INSERT INTO admin_accounts (email, added_at, revoked_at, access_code_hash) VALUES (%s,NOW(),NULL,%s) ON CONFLICT(email) DO UPDATE SET revoked_at=NULL, access_code_hash=EXCLUDED.access_code_hash', (admin_id, iso(now()), code_hash) if not self.pg else (admin_id, code_hash))

    def active_admin_access_codes(self, conn) -> list[dict]:
        return self._all(conn, 'SELECT email, access_code_hash FROM admin_accounts WHERE revoked_at IS NULL AND access_code_hash IS NOT NULL', 'SELECT email, access_code_hash FROM admin_accounts WHERE revoked_at IS NULL AND access_code_hash IS NOT NULL', ())

    def insert_admin_session(self, conn, *, token_hash: str, email: str, expires_at: datetime) -> None:
        self._write(conn, 'INSERT INTO admin_sessions (token_hash, email, created_at, expires_at, last_seen_at) VALUES (?,?,?,?,?)', 'INSERT INTO admin_sessions (token_hash, email, expires_at, last_seen_at) VALUES (%s,%s,%s,NOW())', (token_hash, email, iso(now()), iso(expires_at), iso(now())) if not self.pg else (token_hash, email, iso(expires_at)))

    def find_admin_session(self, conn, token_hash: str) -> dict | None:
        return self._one(conn, 'SELECT * FROM admin_sessions WHERE token_hash=?', 'SELECT * FROM admin_sessions WHERE token_hash=%s', (token_hash,))

    def revoke_admin_session(self, conn, token_hash: str) -> None:
        self._write(conn, 'UPDATE admin_sessions SET revoked_at=? WHERE token_hash=?', 'UPDATE admin_sessions SET revoked_at=NOW() WHERE token_hash=%s', (iso(now()), token_hash) if not self.pg else (token_hash,))

    def revoke_all_admin_sessions(self, conn, admin_id: str) -> None:
        self._write(conn, 'UPDATE admin_sessions SET revoked_at=? WHERE email=? AND revoked_at IS NULL', 'UPDATE admin_sessions SET revoked_at=NOW() WHERE email=%s AND revoked_at IS NULL', (iso(now()), admin_id) if not self.pg else (admin_id,))
