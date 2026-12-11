"""
Student-tracking data store (separate from Neo4j - privacy by design, see
PROJECT_STATUS.md Phase 4). Schema mirrors the planned Supabase tables:

    students(student_id, consent_status, study_arm, created_at)
    interactions(id, student_id, session_id, concept_id, source_book, shown,
                 question, answer, correct, mode, ts)
    mastery_log(id, student_id, concept_id, source_book, p_before, p_after, ts)
    assessments(id, student_id, kind, score, ts)
    followups(id, student_id, session_id, concept_id, question, answer,
              in_scope, ts)
    sessions(session_id, student_id, started_at, ended_at, last_active_at,
             concepts_covered, followups_count, mastery_at_start, mastery_at_end)
    flashcard_reviews(student_id, concept_id, rating, reviewed_at, due_at)

PHASE 5e - sessions are the research data model: session_id groups a
student's turns from entering the app until they leave or go idle (see
learner_model.sessions for the idle-timeout/new-session policy - this
module only stores rows, it never decides when a session boundary is).
    interactions.mode records which check-step presentation (qa/flashcard) was
used - grading and BKT are byte-for-byte identical either way (see
agents.assessment_agent / learner_model.bkt), mode is purely a logged study
    variable. Phase 5h adds append-only `study_events` for presentation,
    navigation, flip, explanation, rating and technical events. This complements
    assessed interactions: it does not reinterpret UI activity as mastery evidence.

No real students exist yet (no IRB/consent process in place) - SUPABASE_URL/
SUPABASE_KEY are empty in .env, so get_db() falls back to a local SQLite file
(data/student_data.db, gitignored) with the IDENTICAL table shapes. Once
Supabase credentials are added to .env, the same call returns a SupabaseDB
instance instead - nothing else in learner_model/ or agents/ has to change,
since both classes implement the same StudentDB interface.

student_id must be a random pseudonym (see learner_model.policy or the
caller) - this module never validates or stores real names.
"""
from __future__ import annotations
import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
REPO_ROOT = Path(__file__).resolve().parent.parent
SQLITE_PATH = REPO_ROOT / 'data' / 'student_data.db'
SCHEMA_STATEMENTS = ["CREATE TABLE IF NOT EXISTS study_events (\n        event_id TEXT PRIMARY KEY,\n        student_id TEXT NOT NULL,\n        session_id TEXT,\n        mode TEXT NOT NULL,\n        event_type TEXT NOT NULL,\n        concept_id TEXT,\n        payload TEXT NOT NULL DEFAULT '{}',\n        ts TEXT NOT NULL\n    )", 'CREATE TABLE IF NOT EXISTS learning_records (\n        namespace TEXT NOT NULL, record_key TEXT NOT NULL, payload TEXT NOT NULL,\n        PRIMARY KEY (namespace, record_key)\n    )', '\n    CREATE TABLE IF NOT EXISTS students (\n        student_id TEXT PRIMARY KEY,\n        consent_status TEXT NOT NULL,\n        study_arm TEXT,\n        created_at TEXT NOT NULL\n    )\n    ', '\n    CREATE TABLE IF NOT EXISTS participant_labels (\n        student_id TEXT PRIMARY KEY,\n        study_label TEXT NOT NULL,\n        updated_at TEXT NOT NULL\n    )\n    ', "\n    CREATE TABLE IF NOT EXISTS interactions (\n        id INTEGER PRIMARY KEY AUTOINCREMENT,\n        student_id TEXT NOT NULL,\n        concept_id TEXT NOT NULL,\n        source_book TEXT NOT NULL DEFAULT 'SWEBOK v4',\n        shown TEXT,\n        question TEXT,\n        answer TEXT,\n        correct INTEGER,\n        ts TEXT NOT NULL\n    )\n    ", "\n    CREATE TABLE IF NOT EXISTS mastery_log (\n        id INTEGER PRIMARY KEY AUTOINCREMENT,\n        student_id TEXT NOT NULL,\n        concept_id TEXT NOT NULL,\n        source_book TEXT NOT NULL DEFAULT 'SWEBOK v4',\n        p_before REAL NOT NULL,\n        p_after REAL NOT NULL,\n        ts TEXT NOT NULL\n    )\n    ", '\n    CREATE TABLE IF NOT EXISTS assessments (\n        id INTEGER PRIMARY KEY AUTOINCREMENT,\n        student_id TEXT NOT NULL,\n        kind TEXT NOT NULL,\n        score REAL,\n        ts TEXT NOT NULL\n    )\n    ', '\n    CREATE TABLE IF NOT EXISTS followups (\n        id INTEGER PRIMARY KEY AUTOINCREMENT,\n        student_id TEXT NOT NULL,\n        concept_id TEXT NOT NULL,\n        question TEXT NOT NULL,\n        answer TEXT NOT NULL,\n        in_scope INTEGER,\n        ts TEXT NOT NULL\n    )\n    ', "\n    CREATE TABLE IF NOT EXISTS sessions (\n        session_id TEXT PRIMARY KEY,\n        student_id TEXT NOT NULL,\n        started_at TEXT NOT NULL,\n        ended_at TEXT,\n        last_active_at TEXT NOT NULL,\n        concepts_covered TEXT NOT NULL DEFAULT '[]',\n        followups_count INTEGER NOT NULL DEFAULT 0,\n        mastery_at_start TEXT NOT NULL DEFAULT '{}',\n        mastery_at_end TEXT NOT NULL DEFAULT '{}'\n    )\n    ", '\n    CREATE TABLE IF NOT EXISTS flashcard_reviews (\n        student_id TEXT NOT NULL,\n        concept_id TEXT NOT NULL,\n        rating TEXT NOT NULL,\n        reviewed_at TEXT NOT NULL,\n        due_at TEXT NOT NULL,\n        PRIMARY KEY (student_id, concept_id)\n    )\n    ']
MIGRATION_COLUMNS = [('interactions', 'concept_name TEXT'), ('interactions', 'grading_label TEXT'), ('interactions', 'feedback TEXT'), ('interactions', 'session_id TEXT'), ('interactions', "mode TEXT NOT NULL DEFAULT 'qa'"), ('interactions', 'idempotency_key TEXT'), ('followups', 'session_id TEXT'), ('mastery_log', 'idempotency_key TEXT'), ('mastery_log', 'rule_version TEXT')]
MIGRATION_INDEXES = ['CREATE UNIQUE INDEX IF NOT EXISTS interactions_idempotency_key_idx ON interactions(idempotency_key) WHERE idempotency_key IS NOT NULL', 'CREATE UNIQUE INDEX IF NOT EXISTS mastery_log_idempotency_key_idx ON mastery_log(idempotency_key) WHERE idempotency_key IS NOT NULL']

def _now() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())

def _session_row_to_dict(row) -> dict:
    """Shared by SQLiteDB.get_open_session/list_sessions - decodes the JSON
    text columns back into real list/dict so callers never see raw JSON
    strings."""
    d = dict(row)
    d['concepts_covered'] = json.loads(d['concepts_covered'])
    d['mastery_at_start'] = json.loads(d['mastery_at_start'])
    d['mastery_at_end'] = json.loads(d['mastery_at_end'])
    return d

class StudentDB:
    """Interface both backends implement - see module docstring."""

    def get_record(self, namespace: str, key: str) -> dict | None:
        raise NotImplementedError

    def put_record(self, namespace: str, key: str, payload: dict, *, overwrite=False) -> None:
        raise NotImplementedError

    def list_records(self, namespace: str) -> list[dict]:
        raise NotImplementedError

    def log_study_event(self, *, event_id: str, student_id: str, session_id: str | None, mode: str, event_type: str, concept_id: str | None=None, payload: dict | None=None) -> None:
        """Append an idempotent event. Reusing event_id never duplicates it."""
        raise NotImplementedError

    def list_study_events(self, student_id: str, *, session_id: str | None=None, concept_id: str | None=None, mode: str | None=None) -> list[dict]:
        raise NotImplementedError

    def upsert_student(self, student_id: str, consent_status: str, study_arm: str | None=None) -> None:
        raise NotImplementedError

    def log_interaction(self, *, student_id: str, concept_id: str, shown: str, question: str, answer: str, correct: bool, source_book: str='SWEBOK v4', session_id: str | None=None, mode: str='qa', concept_name: str | None=None, grading_label: str | None=None, feedback: str | None=None, idempotency_key: str | None=None) -> None:
        """idempotency_key: pass the same value on a retried call (e.g. the
        client's turn id) and the second insert is a no-op instead of a
        duplicate row - see log_interaction_and_mastery."""
        raise NotImplementedError

    def log_mastery(self, *, student_id: str, concept_id: str, p_before: float, p_after: float, source_book: str='SWEBOK v4', idempotency_key: str | None=None, rule_version: str | None=None) -> None:
        raise NotImplementedError

    def log_interaction_and_mastery(self, *, interaction: dict, mastery: dict) -> None:
        """Grade-write + BKT-write as one atomic, idempotent unit - the fix
        for the double-count-on-retry gap in the original two-separate-
        commits path (see agents/orchestrator.py). `interaction` and
        `mastery` are the same kwargs log_interaction/log_mastery take,
        as dicts, both carrying the same idempotency_key.
        Default implementation just calls both sequentially (NOT atomic) -
        only PostgresDB and SQLiteDB override this with a real single
        transaction; SupabaseDB's REST client cannot span two tables in one
        transaction, so it stays non-atomic (see its own comment)."""
        self.log_interaction(**interaction)
        self.log_mastery(**mastery)

    def atomic_grade_and_update_mastery(self, *, interaction: dict, concept_id: str, correct: bool, bkt_params: dict | None=None, idempotency_key: str | None=None) -> tuple[float, float]:
        """Reads current mastery, computes the BKT step (learner_model.bkt's
        pure _bkt_step - identical math to compute_update/update, see
        their docstrings), and persists interaction+mastery, ALL under one
        lock/transaction held across the read AND the write. This is what
        actually closes the lost-update race compute_update()'s docstring
        warns about: two genuinely concurrent submissions for the same
        (student_id, concept_id) serialize on this lock, so the second
        one's read sees the first one's already-committed write instead of
        the same stale value. `interaction` carries every log_interaction
        kwarg EXCEPT correct/idempotency_key (passed separately since both
        are also needed for the BKT step / mastery row).
        Default implementation has NO real lock (matches the pre-fix
        behavior) - only PostgresDB and SQLiteDB override this properly;
        see their implementations for what actually enforces it."""
        from learner_model.bkt import _bkt_step
        student_id = interaction['student_id']
        p_before = self.latest_mastery(student_id, concept_id)
        if p_before is None:
            from learner_model.bkt import DEFAULT_PARAMS
            p_before = DEFAULT_PARAMS['p_L0']
        from learner_model.bkt import current_rule, rule_version
        rule = current_rule()
        p_after = _bkt_step(p_before, correct, bkt_params, rule)
        self.log_interaction_and_mastery(interaction={**interaction, 'concept_id': concept_id, 'correct': correct, 'idempotency_key': idempotency_key}, mastery={'student_id': student_id, 'concept_id': concept_id, 'p_before': p_before, 'p_after': p_after, 'idempotency_key': idempotency_key, 'rule_version': rule_version(rule)})
        return (p_before, p_after)

    def log_assessment(self, *, student_id: str, kind: str, score: float | None) -> None:
        raise NotImplementedError

    def log_followup(self, *, student_id: str, concept_id: str, question: str, answer: str, in_scope: bool, session_id: str | None=None) -> None:
        """PHASE 5d - grounded 'ask about this concept' follow-up: logged as
        confusion/engagement data, never fed back into BKT or mastery."""
        raise NotImplementedError

    def get_open_session(self, student_id: str) -> dict | None:
        """The student's most recent session with no ended_at yet, or None."""
        raise NotImplementedError

    def create_session(self, *, session_id: str, student_id: str, mastery_at_start: dict[str, float]) -> None:
        raise NotImplementedError

    def close_session(self, session_id: str, *, mastery_at_end: dict[str, float]) -> None:
        raise NotImplementedError

    def touch_session(self, session_id: str, *, concept_id: str | None=None, followup: bool=False, mastery_snapshot: dict[str, float] | None=None) -> None:
        """Bumps last_active_at; merges concept_id into concepts_covered (if
        given), increments followups_count (if followup=True), and refreshes
        mastery_at_end (if a snapshot is given)."""
        raise NotImplementedError

    def list_sessions(self, student_id: str) -> list[dict]:
        """Every session for this student, most recent first - PHASE 5e
        admin Sessions view. concepts_covered/mastery_at_start/
        mastery_at_end come back JSON-decoded (real list/dict, not strings)."""
        raise NotImplementedError

    def upsert_flashcard_review(self, *, student_id: str, concept_id: str, rating: str, reviewed_at: str, due_at: str) -> None:
        raise NotImplementedError

    def get_flashcard_reviews(self, student_id: str, concept_ids: list[str]) -> dict[str, dict]:
        """{concept_id: {"rating": ..., "reviewed_at": ..., "due_at": ...}}
        for whichever of concept_ids this student has reviewed at least once."""
        raise NotImplementedError

    def latest_mastery(self, student_id: str, concept_id: str) -> float | None:
        """Most recent p_after for (student_id, concept_id), or None if never seen."""
        raise NotImplementedError

    def all_mastery(self, student_id: str) -> dict[str, float]:
        """{concept_id: latest p_after} for every concept this student has any mastery_log row for."""
        raise NotImplementedError

    def dump_rows(self, student_id: str) -> dict[str, list[dict]]:
        """Every row across all 4 tables for one student - for end-to-end verification/reporting."""
        raise NotImplementedError

    def list_students(self) -> list[dict]:
        """Every row in students - PHASE 5a admin dashboard's student list."""
        raise NotImplementedError

    def set_participant_label(self, student_id: str, study_label: str) -> None:
        """Set admin-only pseudonymous roster metadata for a participant."""
        raise NotImplementedError

class SQLiteDB(StudentDB):

    def get_record(self, namespace, key):
        with self._lock:
            row = self.conn.execute('SELECT payload FROM learning_records WHERE namespace=? AND record_key=?', (namespace, key)).fetchone()
            return json.loads(row['payload']) if row else None

    def put_record(self, namespace, key, payload, *, overwrite=False):
        with self._lock:
            conflict = 'DO UPDATE SET payload=excluded.payload' if overwrite else 'DO NOTHING'
            self.conn.execute(f'INSERT INTO learning_records (namespace, record_key, payload) VALUES (?, ?, ?) ON CONFLICT(namespace, record_key) {conflict}', (namespace, key, json.dumps(payload)))
            self.conn.commit()

    def list_records(self, namespace):
        with self._lock:
            rows = self.conn.execute('SELECT record_key,payload FROM learning_records WHERE namespace=? ORDER BY record_key', (namespace,)).fetchall()
        return [{'record_key': r['record_key'], 'payload': json.loads(r['payload'])} for r in rows]

    def log_study_event(self, *, event_id, student_id, session_id, mode, event_type, concept_id=None, payload=None):
        with self._lock:
            self.conn.execute('INSERT OR IGNORE INTO study_events (event_id, student_id, session_id, mode, event_type, concept_id, payload, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?)', (event_id, student_id, session_id, mode, event_type, concept_id, json.dumps(payload or {}), _now()))
            self.conn.commit()

    def list_study_events(self, student_id, *, session_id=None, concept_id=None, mode=None):
        clauses, params = (['student_id=?'], [student_id])
        for column, value in (('session_id', session_id), ('concept_id', concept_id), ('mode', mode)):
            if value is not None:
                clauses.append(f'{column}=?')
                params.append(value)
        with self._lock:
            rows = self.conn.execute(f"SELECT * FROM study_events WHERE {' AND '.join(clauses)} ORDER BY ts, rowid", params).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item['payload'] = json.loads(item['payload'])
            out.append(item)
        return out

    def __init__(self, path: Path=SQLITE_PATH):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            for stmt in SCHEMA_STATEMENTS:
                self.conn.execute(stmt)
            for table, col_def in MIGRATION_COLUMNS:
                try:
                    self.conn.execute(f'ALTER TABLE {table} ADD COLUMN {col_def}')
                except sqlite3.OperationalError:
                    pass
            for stmt in MIGRATION_INDEXES:
                self.conn.execute(stmt)
            self.conn.commit()

    def upsert_student(self, student_id, consent_status, study_arm=None) -> None:
        with self._lock:
            self.conn.execute('INSERT INTO students (student_id, consent_status, study_arm, created_at) VALUES (?, ?, ?, ?) ON CONFLICT(student_id) DO UPDATE SET consent_status=excluded.consent_status, study_arm=excluded.study_arm', (student_id, consent_status, study_arm, _now()))
            self.conn.commit()

    def log_interaction(self, *, student_id, concept_id, shown, question, answer, correct, source_book='SWEBOK v4', session_id=None, mode='qa', concept_name=None, grading_label=None, feedback=None, idempotency_key=None) -> None:
        with self._lock:
            self._log_interaction_locked(student_id=student_id, concept_id=concept_id, shown=shown, question=question, answer=answer, correct=correct, source_book=source_book, session_id=session_id, mode=mode, concept_name=concept_name, grading_label=grading_label, feedback=feedback, idempotency_key=idempotency_key)
            self.conn.commit()

    def _log_interaction_locked(self, *, student_id, concept_id, shown, question, answer, correct, source_book='SWEBOK v4', session_id=None, mode='qa', concept_name=None, grading_label=None, feedback=None, idempotency_key=None) -> None:
        """Same insert as log_interaction, but assumes the caller already
        holds self._lock and will commit - lets log_interaction_and_mastery
        share one lock/commit with the mastery_log insert."""
        if idempotency_key is not None:
            existing = self.conn.execute('SELECT 1 FROM interactions WHERE idempotency_key=?', (idempotency_key,)).fetchone()
            if existing:
                return
        self.conn.execute('INSERT INTO interactions (student_id, concept_id, source_book, shown, question, answer, correct, session_id, mode, ts, concept_name, grading_label, feedback, idempotency_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', (student_id, concept_id, source_book, shown, question, answer, int(correct), session_id, mode, _now(), concept_name, grading_label, feedback, idempotency_key))

    def log_mastery(self, *, student_id, concept_id, p_before, p_after, source_book='SWEBOK v4', idempotency_key=None, rule_version=None) -> None:
        with self._lock:
            self._log_mastery_locked(student_id=student_id, concept_id=concept_id, p_before=p_before, p_after=p_after, source_book=source_book, idempotency_key=idempotency_key, rule_version=rule_version)
            self.conn.commit()

    def _log_mastery_locked(self, *, student_id, concept_id, p_before, p_after, source_book='SWEBOK v4', idempotency_key=None, rule_version=None) -> None:
        if idempotency_key is not None:
            existing = self.conn.execute('SELECT 1 FROM mastery_log WHERE idempotency_key=?', (idempotency_key,)).fetchone()
            if existing:
                return
        self.conn.execute('INSERT INTO mastery_log (student_id, concept_id, source_book, p_before, p_after, ts, idempotency_key, rule_version) VALUES (?, ?, ?, ?, ?, ?, ?, ?)', (student_id, concept_id, source_book, p_before, p_after, _now(), idempotency_key, rule_version))

    def log_interaction_and_mastery(self, *, interaction, mastery) -> None:
        """Both inserts under one lock and one commit - SQLite has a single
        writer connection here anyway (see __init__'s comment on the
        threading.Lock), so this closes the same window PostgresDB's
        version closes: a crash/retry between the two inserts either lands
        both rows or neither, and a repeated idempotency_key is a no-op."""
        with self._lock:
            self._log_interaction_locked(**interaction)
            self._log_mastery_locked(**mastery)
            self.conn.commit()

    def atomic_grade_and_update_mastery(self, *, interaction, concept_id, correct, bkt_params=None, idempotency_key=None):
        """The read (latest mastery) AND the write happen under the SAME
        self._lock acquisition here - unlike the base class's default,
        which reads via self.latest_mastery() (its own separate lock
        acquisition) before this method's lock is ever taken, leaving a
        window for a stale read. Holding one lock across both closes it:
        two threads racing for the same (student_id, concept_id) fully
        serialize, so the second one's read reflects the first one's
        already-committed write."""
        from learner_model.bkt import DEFAULT_PARAMS, _bkt_step, current_rule, rule_version
        student_id = interaction['student_id']
        with self._lock:
            if idempotency_key is not None:
                existing = self.conn.execute('SELECT p_before, p_after FROM mastery_log WHERE idempotency_key=?', (idempotency_key,)).fetchone()
                if existing is not None:
                    return (existing['p_before'], existing['p_after'])
            row = self.conn.execute('SELECT p_after FROM mastery_log WHERE student_id=? AND concept_id=? ORDER BY id DESC LIMIT 1', (student_id, concept_id)).fetchone()
            p_before = row['p_after'] if row else DEFAULT_PARAMS['p_L0']
            rule = current_rule()
            p_after = _bkt_step(p_before, correct, bkt_params, rule)
            self._log_interaction_locked(**{**interaction, 'concept_id': concept_id, 'correct': correct, 'idempotency_key': idempotency_key})
            self._log_mastery_locked(student_id=student_id, concept_id=concept_id, p_before=p_before, p_after=p_after, idempotency_key=idempotency_key, rule_version=rule_version(rule))
            self.conn.commit()
        return (p_before, p_after)

    def log_assessment(self, *, student_id, kind, score) -> None:
        with self._lock:
            self.conn.execute('INSERT INTO assessments (student_id, kind, score, ts) VALUES (?, ?, ?, ?)', (student_id, kind, score, _now()))
            self.conn.commit()

    def log_followup(self, *, student_id, concept_id, question, answer, in_scope, session_id=None) -> None:
        with self._lock:
            self.conn.execute('INSERT INTO followups (student_id, concept_id, question, answer, in_scope, session_id, ts) VALUES (?, ?, ?, ?, ?, ?, ?)', (student_id, concept_id, question, answer, int(in_scope), session_id, _now()))
            self.conn.commit()

    def get_open_session(self, student_id) -> dict | None:
        with self._lock:
            row = self.conn.execute('SELECT * FROM sessions WHERE student_id=? AND ended_at IS NULL ORDER BY started_at DESC LIMIT 1', (student_id,)).fetchone()
            return _session_row_to_dict(row) if row else None

    def create_session(self, *, session_id, student_id, mastery_at_start) -> None:
        now = _now()
        with self._lock:
            self.conn.execute('INSERT INTO sessions (session_id, student_id, started_at, last_active_at, mastery_at_start, mastery_at_end) VALUES (?, ?, ?, ?, ?, ?)', (session_id, student_id, now, now, json.dumps(mastery_at_start), json.dumps(mastery_at_start)))
            self.conn.commit()

    def close_session(self, session_id, *, mastery_at_end) -> None:
        with self._lock:
            self.conn.execute('UPDATE sessions SET ended_at=?, mastery_at_end=? WHERE session_id=?', (_now(), json.dumps(mastery_at_end), session_id))
            self.conn.commit()

    def touch_session(self, session_id, *, concept_id=None, followup=False, mastery_snapshot=None) -> None:
        with self._lock:
            row = self.conn.execute('SELECT concepts_covered FROM sessions WHERE session_id=?', (session_id,)).fetchone()
            if row is None:
                return
            sets, params = (['last_active_at=?'], [_now()])
            if concept_id is not None:
                covered = json.loads(row['concepts_covered'])
                if concept_id not in covered:
                    covered.append(concept_id)
                sets.append('concepts_covered=?')
                params.append(json.dumps(covered))
            if followup:
                sets.append('followups_count = followups_count + 1')
            if mastery_snapshot is not None:
                sets.append('mastery_at_end=?')
                params.append(json.dumps(mastery_snapshot))
            params.append(session_id)
            self.conn.execute(f"UPDATE sessions SET {', '.join(sets)} WHERE session_id=?", params)
            self.conn.commit()

    def list_sessions(self, student_id) -> list[dict]:
        with self._lock:
            rows = self.conn.execute('SELECT * FROM sessions WHERE student_id=? ORDER BY started_at DESC', (student_id,)).fetchall()
            return [_session_row_to_dict(r) for r in rows]

    def upsert_flashcard_review(self, *, student_id, concept_id, rating, reviewed_at, due_at) -> None:
        with self._lock:
            self.conn.execute('INSERT INTO flashcard_reviews (student_id, concept_id, rating, reviewed_at, due_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT(student_id, concept_id) DO UPDATE SET rating=excluded.rating, reviewed_at=excluded.reviewed_at, due_at=excluded.due_at', (student_id, concept_id, rating, reviewed_at, due_at))
            self.conn.commit()

    def get_flashcard_reviews(self, student_id, concept_ids) -> dict[str, dict]:
        if not concept_ids:
            return {}
        with self._lock:
            placeholders = ','.join('?' * len(concept_ids))
            rows = self.conn.execute(f'SELECT * FROM flashcard_reviews WHERE student_id=? AND concept_id IN ({placeholders})', (student_id, *concept_ids)).fetchall()
            return {r['concept_id']: dict(r) for r in rows}

    def latest_mastery(self, student_id, concept_id) -> float | None:
        with self._lock:
            row = self.conn.execute('SELECT p_after FROM mastery_log WHERE student_id=? AND concept_id=? ORDER BY id DESC LIMIT 1', (student_id, concept_id)).fetchone()
            return row['p_after'] if row else None

    def all_mastery(self, student_id) -> dict[str, float]:
        with self._lock:
            rows = self.conn.execute('SELECT concept_id, p_after FROM mastery_log WHERE student_id=? AND id IN (SELECT MAX(id) FROM mastery_log WHERE student_id=? GROUP BY concept_id)', (student_id, student_id)).fetchall()
            return {r['concept_id']: r['p_after'] for r in rows}

    def dump_rows(self, student_id) -> dict[str, list[dict]]:
        with self._lock:
            out = {}
            for table in ['students', 'interactions', 'mastery_log', 'assessments', 'followups', 'study_events']:
                rows = self.conn.execute(f'SELECT * FROM {table} WHERE student_id=?', (student_id,)).fetchall()
                out[table] = [dict(r) for r in rows]
            return out

    def list_students(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute('SELECT students.*, participant_labels.study_label FROM students LEFT JOIN participant_labels USING (student_id) ORDER BY students.created_at DESC').fetchall()
            return [dict(r) for r in rows]

    def set_participant_label(self, student_id, study_label) -> None:
        with self._lock:
            self.conn.execute('INSERT INTO participant_labels (student_id, study_label, updated_at) VALUES (?, ?, ?) ON CONFLICT(student_id) DO UPDATE SET study_label=excluded.study_label, updated_at=excluded.updated_at', (student_id, study_label, _now()))
            self.conn.commit()

class SupabaseDB(StudentDB):

    def get_record(self, namespace, key):
        rows = self.client.table('learning_records').select('payload').eq('namespace', namespace).eq('record_key', key).execute().data
        return rows[0]['payload'] if rows else None

    def put_record(self, namespace, key, payload, *, overwrite=False):
        self.client.table('learning_records').upsert({'namespace': namespace, 'record_key': key, 'payload': payload}, on_conflict='namespace,record_key', ignore_duplicates=not overwrite).execute()

    def list_records(self, namespace):
        return self.client.table('learning_records').select('record_key,payload').eq('namespace', namespace).order('record_key').execute().data

    def log_study_event(self, *, event_id, student_id, session_id, mode, event_type, concept_id=None, payload=None):
        self.client.table('study_events').upsert({'event_id': event_id, 'student_id': student_id, 'session_id': session_id, 'mode': mode, 'event_type': event_type, 'concept_id': concept_id, 'payload': payload or {}, 'ts': _now()}, on_conflict='event_id', ignore_duplicates=True).execute()

    def list_study_events(self, student_id, *, session_id=None, concept_id=None, mode=None):
        query = self.client.table('study_events').select('*').eq('student_id', student_id)
        for column, value in (('session_id', session_id), ('concept_id', concept_id), ('mode', mode)):
            if value is not None:
                query = query.eq(column, value)
        return query.order('ts').execute().data

    def __init__(self, url: str, key: str):
        from supabase import create_client
        self.client = create_client(url, key)

    def upsert_student(self, student_id, consent_status, study_arm=None) -> None:
        self.client.table('students').upsert({'student_id': student_id, 'consent_status': consent_status, 'study_arm': study_arm, 'created_at': _now()}).execute()

    def log_interaction(self, *, student_id, concept_id, shown, question, answer, correct, source_book='SWEBOK v4', session_id=None, mode='qa', concept_name=None, grading_label=None, feedback=None, idempotency_key=None) -> None:
        row = {'student_id': student_id, 'concept_id': concept_id, 'source_book': source_book, 'shown': shown, 'question': question, 'answer': answer, 'correct': correct, 'session_id': session_id, 'mode': mode, 'ts': _now(), 'concept_name': concept_name, 'grading_label': grading_label, 'feedback': feedback, 'idempotency_key': idempotency_key}
        if idempotency_key is not None:
            self.client.table('interactions').upsert(row, on_conflict='idempotency_key', ignore_duplicates=True).execute()
        else:
            self.client.table('interactions').insert(row).execute()

    def log_mastery(self, *, student_id, concept_id, p_before, p_after, source_book='SWEBOK v4', idempotency_key=None, rule_version=None) -> None:
        row = {'student_id': student_id, 'concept_id': concept_id, 'source_book': source_book, 'p_before': p_before, 'p_after': p_after, 'ts': _now(), 'idempotency_key': idempotency_key}
        if idempotency_key is not None:
            self.client.table('mastery_log').upsert(row, on_conflict='idempotency_key', ignore_duplicates=True).execute()
        else:
            self.client.table('mastery_log').insert(row).execute()

    def log_interaction_and_mastery(self, *, interaction, mastery) -> None:
        self.log_interaction(**interaction)
        self.log_mastery(**mastery)

    def log_assessment(self, *, student_id, kind, score) -> None:
        self.client.table('assessments').insert({'student_id': student_id, 'kind': kind, 'score': score, 'ts': _now()}).execute()

    def log_followup(self, *, student_id, concept_id, question, answer, in_scope, session_id=None) -> None:
        self.client.table('followups').insert({'student_id': student_id, 'concept_id': concept_id, 'question': question, 'answer': answer, 'in_scope': in_scope, 'session_id': session_id, 'ts': _now()}).execute()

    def get_open_session(self, student_id) -> dict | None:
        resp = self.client.table('sessions').select('*').eq('student_id', student_id).is_('ended_at', 'null').order('started_at', desc=True).limit(1).execute()
        return resp.data[0] if resp.data else None

    def create_session(self, *, session_id, student_id, mastery_at_start) -> None:
        now = _now()
        self.client.table('sessions').insert({'session_id': session_id, 'student_id': student_id, 'started_at': now, 'last_active_at': now, 'concepts_covered': [], 'followups_count': 0, 'mastery_at_start': mastery_at_start, 'mastery_at_end': mastery_at_start}).execute()

    def close_session(self, session_id, *, mastery_at_end) -> None:
        self.client.table('sessions').update({'ended_at': _now(), 'mastery_at_end': mastery_at_end}).eq('session_id', session_id).execute()

    def touch_session(self, session_id, *, concept_id=None, followup=False, mastery_snapshot=None) -> None:
        resp = self.client.table('sessions').select('concepts_covered, followups_count').eq('session_id', session_id).execute()
        if not resp.data:
            return
        row = resp.data[0]
        update = {'last_active_at': _now()}
        if concept_id is not None:
            covered = row['concepts_covered'] or []
            if concept_id not in covered:
                covered = covered + [concept_id]
            update['concepts_covered'] = covered
        if followup:
            update['followups_count'] = (row['followups_count'] or 0) + 1
        if mastery_snapshot is not None:
            update['mastery_at_end'] = mastery_snapshot
        self.client.table('sessions').update(update).eq('session_id', session_id).execute()

    def list_sessions(self, student_id) -> list[dict]:
        resp = self.client.table('sessions').select('*').eq('student_id', student_id).order('started_at', desc=True).execute()
        return resp.data

    def upsert_flashcard_review(self, *, student_id, concept_id, rating, reviewed_at, due_at) -> None:
        self.client.table('flashcard_reviews').upsert({'student_id': student_id, 'concept_id': concept_id, 'rating': rating, 'reviewed_at': reviewed_at, 'due_at': due_at}, on_conflict='student_id,concept_id').execute()

    def get_flashcard_reviews(self, student_id, concept_ids) -> dict[str, dict]:
        if not concept_ids:
            return {}
        resp = self.client.table('flashcard_reviews').select('*').eq('student_id', student_id).in_('concept_id', concept_ids).execute()
        return {row['concept_id']: row for row in resp.data}

    def latest_mastery(self, student_id, concept_id) -> float | None:
        resp = self.client.table('mastery_log').select('p_after').eq('student_id', student_id).eq('concept_id', concept_id).order('ts', desc=True).limit(1).execute()
        return resp.data[0]['p_after'] if resp.data else None

    def all_mastery(self, student_id) -> dict[str, float]:
        resp = self.client.table('mastery_log').select('concept_id, p_after, ts').eq('student_id', student_id).order('ts').execute()
        latest: dict[str, float] = {}
        for row in resp.data:
            latest[row['concept_id']] = row['p_after']
        return latest

    def dump_rows(self, student_id) -> dict[str, list[dict]]:
        out = {}
        for table in ['students', 'interactions', 'mastery_log', 'assessments', 'followups', 'study_events']:
            resp = self.client.table(table).select('*').eq('student_id', student_id).execute()
            out[table] = resp.data
        return out

    def list_students(self) -> list[dict]:
        resp = self.client.table('students').select('*').order('created_at', desc=True).execute()
        labels = self.client.table('participant_labels').select('student_id,study_label').execute().data
        by_student = {row['student_id']: row['study_label'] for row in labels}
        return [{**row, 'study_label': by_student.get(row['student_id'])} for row in resp.data]

    def set_participant_label(self, student_id, study_label) -> None:
        self.client.table('participant_labels').upsert({'student_id': student_id, 'study_label': study_label, 'updated_at': _now()}, on_conflict='student_id').execute()

class PostgresDB(StudentDB):
    """Direct Postgres connection (psycopg2), for Cloud Run + Cloud SQL or
    Supabase's direct Postgres connection string - see
    docs/deployment/access-model.md for why this is the production path
    instead of SupabaseDB's REST/PostgREST client.

    Every per-student read/write runs inside a transaction that first calls
    `set_config('app.student_id', ..., true)` (or `app.is_admin`), which the
    row-level-security policies in scripts/migrations/0001_core_schema.sql
    key off of. The connection logs in as `graphse_app`, a role that is
    NOT the table owner and does NOT have BYPASSRLS - so this is enforced
    even against this adapter's own connection, not just trusted callers.
    `set_config(..., true)` (not a raw `SET LOCAL` string) is used
    specifically so student_id is passed as a bound query parameter, never
    interpolated into SQL text.
    """

    def __init__(self, database_url: str, *, minconn: int=1, maxconn: int=10):
        from psycopg2.pool import ThreadedConnectionPool
        self._pool = ThreadedConnectionPool(minconn, maxconn, dsn=database_url)

    @contextmanager
    def _cursor(self, *, student_id: str | None=None, is_admin: bool=False):
        import psycopg2.extras
        conn = self._pool.getconn()
        try:
            with conn:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    if student_id is not None:
                        cur.execute("SELECT set_config('app.student_id', %s, true)", (student_id,))
                    if is_admin:
                        cur.execute("SELECT set_config('app.is_admin', %s, true)", ('true',))
                    yield cur
        finally:
            self._pool.putconn(conn)

    def get_record(self, namespace, key):
        with self._cursor() as cur:
            cur.execute('SELECT payload FROM learning_records WHERE namespace=%s AND record_key=%s', (namespace, key))
            row = cur.fetchone()
            return row['payload'] if row else None

    def put_record(self, namespace, key, payload, *, overwrite=False):
        conflict = 'DO UPDATE SET payload=EXCLUDED.payload, updated_at=NOW()' if overwrite else 'DO NOTHING'
        with self._cursor() as cur:
            cur.execute(f'INSERT INTO learning_records (namespace, record_key, payload) VALUES (%s, %s, %s) ON CONFLICT (namespace, record_key) {conflict}', (namespace, key, json.dumps(payload)))

    def list_records(self, namespace):
        with self._cursor() as cur:
            cur.execute('SELECT record_key, payload FROM learning_records WHERE namespace=%s ORDER BY record_key', (namespace,))
            return [dict(r) for r in cur.fetchall()]

    def log_study_event(self, *, event_id, student_id, session_id, mode, event_type, concept_id=None, payload=None):
        with self._cursor(student_id=student_id) as cur:
            cur.execute('INSERT INTO study_events (event_id, student_id, session_id, mode, event_type, concept_id, payload) VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (event_id) DO NOTHING', (event_id, student_id, session_id, mode, event_type, concept_id, json.dumps(payload or {})))

    def list_study_events(self, student_id, *, session_id=None, concept_id=None, mode=None):
        clauses, params = (['student_id=%s'], [student_id])
        for column, value in (('session_id', session_id), ('concept_id', concept_id), ('mode', mode)):
            if value is not None:
                clauses.append(f'{column}=%s')
                params.append(value)
        with self._cursor(student_id=student_id) as cur:
            cur.execute(f"SELECT * FROM study_events WHERE {' AND '.join(clauses)} ORDER BY ts", params)
            return [dict(r) for r in cur.fetchall()]

    def upsert_student(self, student_id, consent_status, study_arm=None) -> None:
        with self._cursor(student_id=student_id, is_admin=True) as cur:
            cur.execute('INSERT INTO students (student_id, consent_status, study_arm) VALUES (%s, %s, %s) ON CONFLICT (student_id) DO UPDATE SET consent_status=EXCLUDED.consent_status, study_arm=EXCLUDED.study_arm', (student_id, consent_status, study_arm))

    def log_interaction(self, *, student_id, concept_id, shown, question, answer, correct, source_book='SWEBOK v4', session_id=None, mode='qa', concept_name=None, grading_label=None, feedback=None, idempotency_key: str | None=None) -> None:
        with self._cursor(student_id=student_id) as cur:
            cur.execute('INSERT INTO interactions (student_id, concept_id, source_book, shown, question, answer, correct, session_id, mode, concept_name, grading_label, feedback, idempotency_key) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (idempotency_key) WHERE idempotency_key IS NOT NULL DO NOTHING', (student_id, concept_id, source_book, shown, question, answer, correct, session_id, mode, concept_name, grading_label, feedback, idempotency_key))

    def log_mastery(self, *, student_id, concept_id, p_before, p_after, source_book='SWEBOK v4', idempotency_key: str | None=None, rule_version: str | None=None) -> None:
        with self._cursor(student_id=student_id) as cur:
            cur.execute('INSERT INTO mastery_log (student_id, concept_id, source_book, p_before, p_after, idempotency_key, rule_version) VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (idempotency_key) WHERE idempotency_key IS NOT NULL DO NOTHING', (student_id, concept_id, source_book, p_before, p_after, idempotency_key, rule_version))

    def log_interaction_and_mastery(self, *, interaction: dict, mastery: dict) -> None:
        """Atomic pairing of log_interaction + log_mastery - the fix for the
        two-independent-commits gap in the SQLite path (see
        agents/orchestrator.py). Both inserts share one transaction: either
        both land or neither does, and a retried call with the same
        idempotency_key on each is a no-op the second time."""
        student_id = interaction['student_id']
        interaction = {'shown': None, 'session_id': None, 'mode': 'qa', 'concept_name': None, 'grading_label': None, 'feedback': None, 'idempotency_key': None, 'source_book': 'SWEBOK v4', **interaction}
        mastery = {'source_book': 'SWEBOK v4', 'idempotency_key': None, 'rule_version': None, **mastery}
        with self._cursor(student_id=student_id) as cur:
            cur.execute('INSERT INTO interactions (student_id, concept_id, source_book, shown, question, answer, correct, session_id, mode, concept_name, grading_label, feedback, idempotency_key) VALUES (%(student_id)s,%(concept_id)s,%(source_book)s,%(shown)s,%(question)s,%(answer)s,%(correct)s,%(session_id)s,%(mode)s,%(concept_name)s,%(grading_label)s,%(feedback)s,%(idempotency_key)s) ON CONFLICT (idempotency_key) WHERE idempotency_key IS NOT NULL DO NOTHING', interaction)
            cur.execute('INSERT INTO mastery_log (student_id, concept_id, source_book, p_before, p_after, idempotency_key, rule_version) VALUES (%(student_id)s,%(concept_id)s,%(source_book)s,%(p_before)s,%(p_after)s,%(idempotency_key)s,%(rule_version)s) ON CONFLICT (idempotency_key) WHERE idempotency_key IS NOT NULL DO NOTHING', mastery)

    def atomic_grade_and_update_mastery(self, *, interaction, concept_id, correct, bkt_params=None, idempotency_key=None):
        """pg_advisory_xact_lock, not a table/row lock: it's held for the
        life of this transaction (auto-released on commit/rollback, no
        cleanup needed) and blocks any OTHER transaction taking the same
        (student_id, concept_id) key - so the mastery SELECT just below is
        guaranteed to see any prior submission's already-committed write,
        not a stale value, exactly like the SQLiteDB override does with
        its single connection-wide lock. Two DIFFERENT students (or
        different concepts) never contend with each other - only same-
        student-same-concept submissions serialize, which is the only
        case where reading vs. writing order actually matters.

        idempotency_key short-circuit: checked FIRST, before any mastery
        read - a retried call with the same key returns the value the
        WINNING attempt actually persisted, not a value this call
        recomputed from whatever mastery existed by the time it got the
        lock (which, under real concurrency, can already reflect the
        winning attempt's own write - recomputing instead of returning the
        persisted value would silently hand two different answers to two
        callers who both, semantically, asked "what happened with this
        exact submission")."""
        from learner_model.bkt import DEFAULT_PARAMS, _bkt_step, current_rule, rule_version
        student_id = interaction['student_id']
        with self._cursor(student_id=student_id) as cur:
            cur.execute('SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))', (student_id, concept_id))
            if idempotency_key is not None:
                cur.execute('SELECT p_before, p_after FROM mastery_log WHERE idempotency_key=%s', (idempotency_key,))
                existing = cur.fetchone()
                if existing is not None:
                    return (existing['p_before'], existing['p_after'])
            cur.execute('SELECT p_after FROM mastery_log WHERE student_id=%s AND concept_id=%s ORDER BY id DESC LIMIT 1', (student_id, concept_id))
            row = cur.fetchone()
            p_before = row['p_after'] if row else DEFAULT_PARAMS['p_L0']
            rule = current_rule()
            p_after = _bkt_step(p_before, correct, bkt_params, rule)
            full_interaction = {'shown': None, 'session_id': None, 'mode': 'qa', 'concept_name': None, 'grading_label': None, 'feedback': None, 'source_book': 'SWEBOK v4', **interaction, 'concept_id': concept_id, 'correct': correct, 'idempotency_key': idempotency_key}
            cur.execute('INSERT INTO interactions (student_id, concept_id, source_book, shown, question, answer, correct, session_id, mode, concept_name, grading_label, feedback, idempotency_key) VALUES (%(student_id)s,%(concept_id)s,%(source_book)s,%(shown)s,%(question)s,%(answer)s,%(correct)s,%(session_id)s,%(mode)s,%(concept_name)s,%(grading_label)s,%(feedback)s,%(idempotency_key)s) ON CONFLICT (idempotency_key) WHERE idempotency_key IS NOT NULL DO NOTHING', full_interaction)
            cur.execute('INSERT INTO mastery_log (student_id, concept_id, source_book, p_before, p_after, idempotency_key, rule_version) VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (idempotency_key) WHERE idempotency_key IS NOT NULL DO NOTHING', (student_id, concept_id, 'SWEBOK v4', p_before, p_after, idempotency_key, rule_version(rule)))
        return (p_before, p_after)

    def log_assessment(self, *, student_id, kind, score) -> None:
        with self._cursor(student_id=student_id) as cur:
            cur.execute('INSERT INTO assessments (student_id, kind, score) VALUES (%s,%s,%s)', (student_id, kind, score))

    def log_followup(self, *, student_id, concept_id, question, answer, in_scope, session_id=None) -> None:
        with self._cursor(student_id=student_id) as cur:
            cur.execute('INSERT INTO followups (student_id, concept_id, question, answer, in_scope, session_id) VALUES (%s,%s,%s,%s,%s,%s)', (student_id, concept_id, question, answer, in_scope, session_id))

    def get_open_session(self, student_id) -> dict | None:
        with self._cursor(student_id=student_id) as cur:
            cur.execute('SELECT * FROM sessions WHERE student_id=%s AND ended_at IS NULL ORDER BY started_at DESC LIMIT 1', (student_id,))
            return dict(cur.fetchone()) if cur.rowcount else None

    def create_session(self, *, session_id, student_id, mastery_at_start) -> None:
        with self._cursor(student_id=student_id) as cur:
            cur.execute('INSERT INTO sessions (session_id, student_id, mastery_at_start, mastery_at_end) VALUES (%s,%s,%s,%s)', (session_id, student_id, json.dumps(mastery_at_start), json.dumps(mastery_at_start)))

    def close_session(self, session_id, *, mastery_at_end) -> None:
        with self._cursor(is_admin=True) as cur:
            cur.execute('UPDATE sessions SET ended_at=NOW(), mastery_at_end=%s WHERE session_id=%s', (json.dumps(mastery_at_end), session_id))

    def touch_session(self, session_id, *, concept_id=None, followup=False, mastery_snapshot=None) -> None:
        with self._cursor(is_admin=True) as cur:
            cur.execute('SELECT concepts_covered FROM sessions WHERE session_id=%s', (session_id,))
            row = cur.fetchone()
            if row is None:
                return
            sets, params = (['last_active_at=NOW()'], [])
            if concept_id is not None:
                covered = row['concepts_covered']
                if concept_id not in covered:
                    covered = covered + [concept_id]
                sets.append('concepts_covered=%s')
                params.append(json.dumps(covered))
            if followup:
                sets.append('followups_count = followups_count + 1')
            if mastery_snapshot is not None:
                sets.append('mastery_at_end=%s')
                params.append(json.dumps(mastery_snapshot))
            params.append(session_id)
            cur.execute(f"UPDATE sessions SET {', '.join(sets)} WHERE session_id=%s", params)

    def list_sessions(self, student_id) -> list[dict]:
        with self._cursor(student_id=student_id) as cur:
            cur.execute('SELECT * FROM sessions WHERE student_id=%s ORDER BY started_at DESC', (student_id,))
            return [dict(r) for r in cur.fetchall()]

    def upsert_flashcard_review(self, *, student_id, concept_id, rating, reviewed_at, due_at) -> None:
        with self._cursor(student_id=student_id) as cur:
            cur.execute('INSERT INTO flashcard_reviews (student_id, concept_id, rating, reviewed_at, due_at) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (student_id, concept_id) DO UPDATE SET rating=EXCLUDED.rating, reviewed_at=EXCLUDED.reviewed_at, due_at=EXCLUDED.due_at', (student_id, concept_id, rating, reviewed_at, due_at))

    def get_flashcard_reviews(self, student_id, concept_ids) -> dict[str, dict]:
        if not concept_ids:
            return {}
        with self._cursor(student_id=student_id) as cur:
            cur.execute('SELECT * FROM flashcard_reviews WHERE student_id=%s AND concept_id=ANY(%s)', (student_id, concept_ids))
            return {r['concept_id']: dict(r) for r in cur.fetchall()}

    def latest_mastery(self, student_id, concept_id) -> float | None:
        with self._cursor(student_id=student_id) as cur:
            cur.execute('SELECT p_after FROM mastery_log WHERE student_id=%s AND concept_id=%s ORDER BY id DESC LIMIT 1', (student_id, concept_id))
            row = cur.fetchone()
            return row['p_after'] if row else None

    def all_mastery(self, student_id) -> dict[str, float]:
        with self._cursor(student_id=student_id) as cur:
            cur.execute('SELECT DISTINCT ON (concept_id) concept_id, p_after FROM mastery_log WHERE student_id=%s ORDER BY concept_id, id DESC', (student_id,))
            return {r['concept_id']: r['p_after'] for r in cur.fetchall()}

    def dump_rows(self, student_id) -> dict[str, list[dict]]:
        out = {}
        with self._cursor(student_id=student_id) as cur:
            for table in ['students', 'interactions', 'mastery_log', 'assessments', 'followups', 'study_events']:
                cur.execute(f'SELECT * FROM {table} WHERE student_id=%s', (student_id,))
                out[table] = [dict(r) for r in cur.fetchall()]
        return out

    def list_students(self) -> list[dict]:
        import psycopg2.errors
        try:
            with self._cursor(is_admin=True) as cur:
                cur.execute('SELECT students.*, participant_labels.study_label FROM students LEFT JOIN participant_labels USING (student_id) ORDER BY students.created_at DESC')
                return [dict(r) for r in cur.fetchall()]
        except psycopg2.errors.UndefinedTable:
            with self._cursor(is_admin=True) as cur:
                cur.execute('SELECT * FROM students ORDER BY created_at DESC')
                return [{**dict(row), 'study_label': None} for row in cur.fetchall()]

    def set_participant_label(self, student_id, study_label) -> None:
        with self._cursor(is_admin=True) as cur:
            cur.execute('INSERT INTO participant_labels (student_id, study_label, updated_at) VALUES (%s, %s, NOW()) ON CONFLICT (student_id) DO UPDATE SET study_label=EXCLUDED.study_label, updated_at=NOW()', (student_id, study_label))
_db_singleton: StudentDB | None = None

class ProductionBackendRequired(RuntimeError):
    """Raised at startup when APP_ENV=production but no managed database is
    configured - never silently fall back to a local file in production
    (per docs/deployment/cloud-run-readiness.md's data-loss blocker)."""

def get_db() -> StudentDB:
    """DATABASE_URL (direct Postgres - the production path, see
    learner_model/db.py's PostgresDB) takes priority; then Supabase's
    REST client if SUPABASE_URL/SUPABASE_KEY are set (legacy path, kept
    working, not used for new deployments); else the local SQLite
    stand-in. Same table shapes across all three - see module docstring.

    APP_ENV=production requires DATABASE_URL or SUPABASE_URL/KEY - it
    raises instead of quietly using SQLite, since Cloud Run's filesystem
    is not durable.
    """
    global _db_singleton
    if _db_singleton is not None:
        return _db_singleton
    database_url = os.environ.get('DATABASE_URL', '').strip()
    url = os.environ.get('SUPABASE_URL', '').strip()
    key = os.environ.get('SUPABASE_KEY', '').strip()
    local_path = os.environ.get('STUDENT_DB_PATH', '').strip()
    if local_path:
        if os.environ.get('APP_ENV', '').strip().lower() == 'production':
            raise ProductionBackendRequired('STUDENT_DB_PATH (local SQLite) is not allowed with APP_ENV=production.')
        _db_singleton = SQLiteDB(Path(local_path))
        return _db_singleton
    if database_url:
        _db_singleton = PostgresDB(database_url)
    elif url and key:
        _db_singleton = SupabaseDB(url, key)
    elif os.environ.get('APP_ENV', '').strip().lower() == 'production':
        raise ProductionBackendRequired('APP_ENV=production but no DATABASE_URL or SUPABASE_URL/SUPABASE_KEY is set. Refusing to fall back to local SQLite in production - set one of these env vars.')
    else:
        _db_singleton = SQLiteDB()
    return _db_singleton
