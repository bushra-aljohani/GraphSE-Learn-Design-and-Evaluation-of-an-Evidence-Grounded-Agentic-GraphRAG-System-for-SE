"""Study-code (student) and Google-account (admin) authentication logic.
auth/store.py owns persistence; this module owns the crypto and policy:
code/token generation, hashing, rate limiting, expiry.

Study codes are a DURABLE, reusable credential (not single-use) - a
participant redeems the same code on every return visit, including a
delayed post-test days later, per the study's own access-model decision.
They're low-entropy enough for a human to type, so they're hashed with
argon2 (slow, salted) to resist offline guessing if the hash table ever
leaked. Session tokens are the opposite: 256 bits of server-generated
randomness, so a fast, unsalted sha256 of the token is standard practice
(same reasoning Django/Rails session stores use) - see hash_session_token.
"""
from __future__ import annotations
import hashlib
import math
import os
import re
import secrets
import unicodedata
from datetime import timedelta
from passlib.hash import argon2
from auth.store import AuthStore, now
CODE_ALPHABET = '23456789ABCDEFGHJKMNPQRSTVWXYZ'
CODE_GROUP_LEN = 4
CODE_GROUPS = 4
SESSION_LIFETIME = timedelta(days=30)
ADMIN_SESSION_LIFETIME = timedelta(hours=12)
LOGIN_RATE_LIMIT_MAX_FAILURES = 10
LOGIN_RATE_LIMIT_WINDOW = timedelta(minutes=15)
LOGIN_RATE_LIMIT_IP_BACKSTOP = 100
CLASS_SESSION_LIFETIME = timedelta(hours=2)
ISSUE_CAP_FACTOR = 1.5
SESSION_TOKEN_PATTERN = re.compile('^[A-Za-z0-9_-]{16,64}$')

class RateLimited(Exception):
    pass

class InvalidCredentials(Exception):
    pass

class ClassSessionUnavailable(Exception):
    """The class session does not exist, was closed, expired, or reached its issuing cap."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason
RECOVERY_NAME_MAX = 80
RECOVERY_SEARCH_MIN = 2
RECOVERY_SEARCH_LIMIT = 20

def collect_names_enabled() -> bool:
    """COLLECT_NAMES feature flag (step 2b), default OFF. When off, no name can be stored or searched."""
    return os.environ.get('COLLECT_NAMES', '').strip().lower() in ('1', 'true', 'yes', 'on')

def clean_recovery_name(name: str) -> str:
    """Trim and collapse whitespace, drop control characters; at most 80 characters. Empty means
    'remove my name'."""
    text = ''.join((ch for ch in unicodedata.normalize('NFKC', name or '') if unicodedata.category(ch)[0] != 'C'))
    text = re.sub('\\s+', ' ', text).strip()
    if len(text) > RECOVERY_NAME_MAX:
        raise ValueError(f'Name must be at most {RECOVERY_NAME_MAX} characters.')
    return text

def normalize_code(code: str) -> str:
    """Accept a typed code with or without dashes/spaces, in any case: 'wkps p887-npbd f89q' ->
    'WKPS-P887-NPBD-F89Q'. Anything that is not 16 code characters is returned as typed (upper)."""
    compact = re.sub('[\\s-]', '', code or '').upper()
    if len(compact) == CODE_GROUP_LEN * CODE_GROUPS:
        return '-'.join((compact[i:i + CODE_GROUP_LEN] for i in range(0, len(compact), CODE_GROUP_LEN)))
    return (code or '').strip().upper()

def code_prefix(code: str) -> str:
    return normalize_code(code)[:CODE_GROUP_LEN]

def _new_study_code() -> str:
    groups = [''.join((secrets.choice(CODE_ALPHABET) for _ in range(CODE_GROUP_LEN))) for _ in range(CODE_GROUPS)]
    return '-'.join(groups)

def _new_admin_code() -> str:
    groups = [''.join((secrets.choice(CODE_ALPHABET) for _ in range(CODE_GROUP_LEN))) for _ in range(CODE_GROUPS + 1)]
    return '-'.join(groups)

def _hash_code(code: str) -> str:
    return argon2.hash(code.strip().upper())

def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode('utf-8')).hexdigest()

def hash_bucket_key(raw: str) -> str:
    """Never store a raw IP/identifier in login_attempts - only its hash,
    so the rate-limit log can't be read back as a client activity log."""
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()

class AuthService:

    def __init__(self, db):
        self.store = AuthStore(db)

    def issue_study_code(self, student_id: str) -> str:
        """Generates and stores a new active code for this student, revoking
        any previous one (old codes stop working the moment a new one is
        issued - this is a re-issue flow, e.g. 'lost my code', not a way to
        accumulate multiple valid codes per participant)."""
        code = _new_study_code()
        code_hash = _hash_code(code)
        with self.store.transaction() as conn:
            self.store.revoke_active_study_code(conn, student_id)
            self.store.insert_study_code(conn, code_hash=code_hash, student_id=student_id, code_prefix=code[:CODE_GROUP_LEN])
        return code

    def redeem_study_code(self, code: str, *, bucket_key_raw: str) -> str:
        """Returns the student_id the code belongs to, or raises
        RateLimited / InvalidCredentials. Every attempt (success or
        failure) is logged for the rate limiter regardless of outcome."""
        normalized = normalize_code(code)
        prefix = normalized[:CODE_GROUP_LEN]
        code_bucket = hash_bucket_key(f'{bucket_key_raw}|code:{prefix}')
        ip_bucket = hash_bucket_key(f'{bucket_key_raw}|ip')
        with self.store.transaction() as conn:
            code_failures = self.store.recent_failed_attempts(conn, bucket_key=code_bucket, window=LOGIN_RATE_LIMIT_WINDOW)
            ip_failures = self.store.recent_failed_attempts(conn, bucket_key=ip_bucket, window=LOGIN_RATE_LIMIT_WINDOW)
        if code_failures >= LOGIN_RATE_LIMIT_MAX_FAILURES or ip_failures >= LOGIN_RATE_LIMIT_IP_BACKSTOP:
            raise RateLimited(f'Too many failed login attempts - try again in {LOGIN_RATE_LIMIT_WINDOW}.')
        student_id = None
        with self.store.transaction() as conn:
            for row in self.store.candidate_codes(conn, prefix):
                if argon2.verify(normalized, row['code_hash']):
                    student_id = row['student_id']
                    break
            success = student_id is not None
            self.store.record_login_attempt(conn, bucket_key=code_bucket, success=success)
            self.store.record_login_attempt(conn, bucket_key=ip_bucket, success=success)
            self.store.log_auth_event(conn, event='login_success' if success else 'login_failure', student_id=student_id, bucket_key=code_bucket)
        if student_id is None:
            raise InvalidCredentials('Invalid or expired study code.')
        return student_id

    def open_class_session(self, *, cohort_label: str, class_size: int, is_test: bool, created_by: str) -> dict:
        label = (cohort_label or '').strip()
        if not 1 <= len(label) <= 80:
            raise ValueError('Cohort label must be 1-80 characters.')
        if not 1 <= int(class_size) <= 2000:
            raise ValueError('Class size must be between 1 and 2000.')
        token = secrets.token_urlsafe(16)
        cap = math.ceil(ISSUE_CAP_FACTOR * int(class_size))
        closes_at = now() + CLASS_SESSION_LIFETIME
        with self.store.transaction() as conn:
            self.store.insert_class_session(conn, session_token=token, cohort_label=label, class_size=int(class_size), issue_cap=cap, is_test=bool(is_test), created_by=created_by, closes_at=closes_at)
            self.store.log_auth_event(conn, event='class_session_opened', session_token=token)
        return self.class_session(token)

    def close_class_session(self, token: str) -> dict:
        with self.store.transaction() as conn:
            if self.store.find_class_session(conn, token) is None:
                raise KeyError('Class session not found')
            self.store.close_class_session(conn, token)
            self.store.log_auth_event(conn, event='class_session_closed', session_token=token)
        return self.class_session(token)

    @staticmethod
    def _describe(row: dict) -> dict:
        closes_at = _parse(row['closes_at'])
        status = 'closed' if row.get('closed_at') else 'expired' if closes_at <= now() else 'full' if row['issued_count'] >= row['issue_cap'] else 'open'
        return {'session_token': row['session_token'], 'cohort_label': row['cohort_label'], 'class_size': row['class_size'], 'issue_cap': row['issue_cap'], 'issued_count': row['issued_count'], 'is_test': bool(row['is_test']), 'created_by': row['created_by'], 'created_at': str(row['created_at']), 'closes_at': str(row['closes_at']), 'closed_at': str(row['closed_at']) if row.get('closed_at') else None, 'status': status}

    def class_session(self, token: str) -> dict:
        with self.store.transaction() as conn:
            row = self.store.find_class_session(conn, token)
        if row is None:
            raise KeyError('Class session not found')
        return self._describe(row)

    def list_class_sessions(self) -> list[dict]:
        with self.store.transaction() as conn:
            return [self._describe(r) for r in self.store.list_class_sessions(conn)]

    def join_class_session(self, token: str, *, create_student) -> tuple[str, str, dict]:
        """One scan = one new pseudonymous participant with a standard study code, linked to the
        session's cohort. No names or personal data. ``create_student(student_id)`` writes the
        students row (the learner database, outside this auth transaction).
        Raises ClassSessionUnavailable when the session is unknown, closed, expired or full."""
        if not SESSION_TOKEN_PATTERN.match(token or ''):
            raise ClassSessionUnavailable('not_found')
        with self.store.transaction() as conn:
            row = self.store.find_class_session(conn, token)
            if row is None:
                raise ClassSessionUnavailable('not_found')
            if not self.store.reserve_issue_slot(conn, token):
                reason = self._describe(row)['status']
                self.store.log_auth_event(conn, event=f'join_rejected_{reason}', session_token=token)
                raise ClassSessionUnavailable(reason if reason != 'open' else 'full')
        student_id = f'study-{secrets.token_hex(4)}'
        create_student(student_id)
        code = _new_study_code()
        with self.store.transaction() as conn:
            self.store.insert_study_code(conn, code_hash=_hash_code(code), student_id=student_id, code_prefix=code[:CODE_GROUP_LEN])
            self.store.insert_cohort_member(conn, student_id=student_id, session_token=token, cohort_label=row['cohort_label'], is_test=bool(row['is_test']))
            self.store.log_auth_event(conn, event='code_issued', student_id=student_id, session_token=token)
        return (student_id, code, {'cohort_label': row['cohort_label'], 'is_test': bool(row['is_test'])})

    def set_recovery_name(self, student_id: str, name: str) -> bool:
        """Store or clear the participant's own optional recovery name. Returns whether one is set.
        The name itself is never logged (the event records only that it changed)."""
        cleaned = clean_recovery_name(name)
        with self.store.transaction() as conn:
            if cleaned:
                self.store.set_recovery_name(conn, student_id, cleaned)
            else:
                self.store.delete_recovery_name(conn, student_id)
            self.store.log_auth_event(conn, event='recovery_name_set' if cleaned else 'recovery_name_cleared', student_id=student_id)
        return bool(cleaned)

    def get_recovery_name(self, student_id: str) -> str | None:
        with self.store.transaction() as conn:
            return self.store.get_recovery_name(conn, student_id)

    def search_recovery_names(self, query: str) -> list[dict]:
        q = clean_recovery_name(query)
        if len(q) < RECOVERY_SEARCH_MIN:
            raise ValueError(f'Type at least {RECOVERY_SEARCH_MIN} characters.')
        with self.store.transaction() as conn:
            rows = self.store.search_recovery_names(conn, q, RECOVERY_SEARCH_LIMIT)
        return [{**r, 'updated_at': str(r['updated_at'])} for r in rows]

    def reissue_code(self, student_id: str, *, admin_id: str) -> str:
        """Admin recovery: a new study code for this participant; the old code and every existing
        session stop working."""
        with self.store.transaction() as conn:
            if self.store.get_recovery_name(conn, student_id) is None:
                raise KeyError('No participant with a recovery name has this id')
        code = self.issue_study_code(student_id)
        self.revoke_all_sessions(student_id)
        with self.store.transaction() as conn:
            self.store.log_auth_event(conn, event='code_reissued_by_admin', student_id=student_id)
        return code

    def test_cohort_student_ids(self) -> list[str]:
        with self.store.transaction() as conn:
            return self.store.test_cohort_student_ids(conn)

    def auth_events(self, session_token: str | None=None) -> list[dict]:
        with self.store.transaction() as conn:
            return self.store.auth_events(conn, session_token=session_token)

    def create_session(self, student_id: str, *, user_agent: str | None) -> tuple[str, 'datetime']:
        token = secrets.token_urlsafe(32)
        expires_at = now() + SESSION_LIFETIME
        with self.store.transaction() as conn:
            self.store.insert_session(conn, token_hash=hash_session_token(token), student_id=student_id, expires_at=expires_at, user_agent=user_agent)
        return (token, expires_at)

    def verify_session(self, token: str) -> str | None:
        """Returns student_id if the session cookie is valid, unexpired and
        unrevoked, else None (never raises - a bad/missing cookie is just
        "not logged in", not an error). Touches last_seen_at on success."""
        if not token:
            return None
        token_hash = hash_session_token(token)
        with self.store.transaction() as conn:
            row = self.store.find_session(conn, token_hash)
            if row is None or row.get('revoked_at'):
                return None
            if _parse(row['expires_at']) < now():
                return None
            self.store.touch_session(conn, token_hash)
        return row['student_id']

    def revoke_session(self, token: str) -> None:
        if not token:
            return
        with self.store.transaction() as conn:
            self.store.revoke_session(conn, hash_session_token(token))

    def revoke_all_sessions(self, student_id: str) -> None:
        """Every device/browser logged in as this student is logged out -
        used when a study code is re-issued (old code AND old sessions both
        stop working together)."""
        with self.store.transaction() as conn:
            self.store.revoke_all_sessions_for_student(conn, student_id)

    def issue_admin_access_code(self, admin_id: str) -> str:
        code = _new_admin_code()
        normalized_id = admin_id.strip().lower()
        with self.store.transaction() as conn:
            self.store.upsert_admin_access_code(conn, admin_id=normalized_id, code_hash=_hash_code(code))
            self.store.revoke_all_admin_sessions(conn, normalized_id)
        return code

    def has_admin_access_codes(self) -> bool:
        with self.store.transaction() as conn:
            return bool(self.store.active_admin_access_codes(conn))

    def redeem_admin_access_code(self, code: str, *, bucket_key_raw: str) -> str:
        bucket_key = hash_bucket_key(f'admin:{bucket_key_raw}')
        with self.store.transaction() as conn:
            failures = self.store.recent_failed_attempts(conn, bucket_key=bucket_key, window=LOGIN_RATE_LIMIT_WINDOW)
        if failures >= LOGIN_RATE_LIMIT_MAX_FAILURES:
            raise RateLimited(f'Too many failed admin login attempts - try again in {LOGIN_RATE_LIMIT_WINDOW}.')
        normalized = code.strip().upper()
        admin_id = None
        with self.store.transaction() as conn:
            for row in self.store.active_admin_access_codes(conn):
                if argon2.verify(normalized, row['access_code_hash']):
                    admin_id = row['email']
                    break
            self.store.record_login_attempt(conn, bucket_key=bucket_key, success=admin_id is not None)
        if admin_id is None:
            raise InvalidCredentials('Invalid or expired admin access code.')
        return admin_id

    def is_admin_email_allowed(self, email: str) -> bool:
        with self.store.transaction() as conn:
            return self.store.is_admin_allowlisted(conn, email.strip().lower())

    def create_admin_session(self, email: str) -> tuple[str, 'datetime']:
        token = secrets.token_urlsafe(32)
        expires_at = now() + ADMIN_SESSION_LIFETIME
        with self.store.transaction() as conn:
            self.store.insert_admin_session(conn, token_hash=hash_session_token(token), email=email.strip().lower(), expires_at=expires_at)
        return (token, expires_at)

    def verify_admin_session(self, token: str) -> str | None:
        if not token:
            return None
        token_hash = hash_session_token(token)
        with self.store.transaction() as conn:
            row = self.store.find_admin_session(conn, token_hash)
            if row is None or row.get('revoked_at'):
                return None
            if _parse(row['expires_at']) < now():
                return None
        return row['email']

    def revoke_admin_session(self, token: str) -> None:
        if not token:
            return
        with self.store.transaction() as conn:
            self.store.revoke_admin_session(conn, hash_session_token(token))

def _parse(value):
    from datetime import datetime
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=__import__('datetime').timezone.utc)
    return datetime.fromisoformat(str(value).replace('Z', '+00:00'))
