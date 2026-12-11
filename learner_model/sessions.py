"""
PHASE 5e - session grouping: the research data model. A session_id groups a
student's turns from entering the app until they leave or go idle. Every
interaction and followup gets tagged with the session_id it happened in, so
a later analysis can ask "how did mastery move WITHIN one sitting" and not
just "across all time". Deterministic bookkeeping only - no LLM calls, and
this module never touches retrieval/gate/graph.

A session boundary happens two ways:
  1. EXPLICIT (login): the frontend calls POST /sessions/start right after
     the student enters the app. Always closes any currently-open session
     first, even if they weren't idle - re-entering the app is a new visit.
  2. IMPLICIT (idle timeout): every write that would touch the active
     session (log_interaction, log_followup) goes through
     get_or_create_session() first. If the open session's last_active_at is
     more than IDLE_TIMEOUT_MINUTES old, it's silently closed and a new one
     opens before the write is tagged - covers a browser tab left open
     without an explicit re-login.

Row storage lives in learner_model.db (SQLiteDB/SupabaseDB) - this module
only decides WHEN a new session_id is needed and calls into that.
"""
from __future__ import annotations
import calendar
import time
import uuid
from datetime import datetime, timezone
from learner_model.db import get_db
IDLE_TIMEOUT_MINUTES = 30

def _now_epoch() -> float:
    return time.time()

def _parse_ts(ts: str | datetime) -> float:
    if isinstance(ts, datetime):
        value = ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
        return value.timestamp()
    return calendar.timegm(time.strptime(ts, '%Y-%m-%dT%H:%M:%SZ'))

def start_new_session(student_id: str, mastery_snapshot: dict[str, float]) -> str:
    """Explicit boundary (login). Closes any open session, then always
    opens a fresh one - used by POST /sessions/start."""
    db = get_db()
    open_session = db.get_open_session(student_id)
    if open_session is not None:
        db.close_session(open_session['session_id'], mastery_at_end=mastery_snapshot)
    session_id = f'{student_id}::{uuid.uuid4().hex[:12]}'
    db.create_session(session_id=session_id, student_id=student_id, mastery_at_start=mastery_snapshot)
    return session_id

def get_or_create_session(student_id: str, mastery_snapshot: dict[str, float]) -> str:
    """Called by every write that needs a session_id to tag itself with.
    Returns the active session, rolling over to a new one first if the
    student has been idle past IDLE_TIMEOUT_MINUTES (or has no session at
    all yet - e.g. the very first turn of the pilot, before any explicit
    POST /sessions/start call existed)."""
    db = get_db()
    open_session = db.get_open_session(student_id)
    if open_session is None:
        return start_new_session(student_id, mastery_snapshot)
    idle_seconds = _now_epoch() - _parse_ts(open_session['last_active_at'])
    if idle_seconds > IDLE_TIMEOUT_MINUTES * 60:
        return start_new_session(student_id, mastery_snapshot)
    return open_session['session_id']

def touch_session(session_id: str, *, concept_id: str | None=None, followup: bool=False, mastery_snapshot: dict[str, float] | None=None) -> None:
    get_db().touch_session(session_id, concept_id=concept_id, followup=followup, mastery_snapshot=mastery_snapshot)
