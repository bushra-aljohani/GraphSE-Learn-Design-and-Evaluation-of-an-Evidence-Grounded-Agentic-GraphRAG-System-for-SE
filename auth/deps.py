"""FastAPI wiring for study-code (student) and Google-account (admin)
sessions: cookie read/write, the current_student/current_admin
dependencies every protected route uses to resolve identity, and CSRF
verification for state-changing requests.

Cookie security: HttpOnly (JS can never read the session cookie itself -
only the separate, deliberately-readable csrf_token cookie), Secure
(never sent over plain http) unless APP_ENV isn't "production" (so local
staging over http still works), SameSite=Lax (blocks the cross-site
top-level-navigation CSRF vectors Lax is designed for; the double-submit
CSRF check below covers the same-site-fetch vectors Lax alone doesn't).

student_id is NEVER trusted from a request body/query param on any
protected route after this lands - see docs/deployment/access-model.md.
The one exception is /students (create) itself, which only ever creates a
pseudonym row and is superseded by the study-code login flow for anything
that reads/writes that student's data.
"""
from __future__ import annotations
import os
from fastapi import Depends, HTTPException, Request, Response
from auth.service import AuthService, ClassSessionUnavailable, InvalidCredentials, RateLimited
from learner_model.db import get_db
SESSION_COOKIE = 'gs_session'
ADMIN_COOKIE = 'gs_admin_session'
CSRF_COOKIE = 'gs_csrf'
CSRF_HEADER = 'X-CSRF-Token'
STATE_CHANGING_METHODS = {'POST', 'PUT', 'PATCH', 'DELETE'}
STRICT_MODE = False

def _cookie_secure() -> bool:
    return os.environ.get('APP_ENV', '').strip().lower() == 'production'
_service: AuthService | None = None

def get_auth_service() -> AuthService:
    global _service
    if _service is None:
        _service = AuthService(get_db())
    return _service

def _max_age_seconds(expires_at) -> int:
    """Starlette/Python's http.cookies treats an int passed as `expires`
    as SECONDS-FROM-NOW, not an absolute Unix timestamp (confirmed against
    http.cookies.Morsel's _getdate handling) - passing
    int(expires_at.timestamp()) (an absolute epoch value, ~1.79 billion
    for a date in 2026) was silently being read as "1.79 billion seconds
    from now", i.e. the cookie's real expiry landed in the year 2083, not
    30 days out. `max_age` is the field that actually means "seconds from
    now" by design, so that's what every cookie-setting function here uses
    - never pass an absolute timestamp to `expires=` as a bare int again."""
    from datetime import datetime, timezone
    delta = expires_at - datetime.now(timezone.utc)
    return max(int(delta.total_seconds()), 0)

def set_session_cookie(response: Response, token: str, expires_at) -> None:
    response.set_cookie(SESSION_COOKIE, token, httponly=True, secure=_cookie_secure(), samesite='lax', max_age=_max_age_seconds(expires_at), path='/')

def set_admin_session_cookie(response: Response, token: str, expires_at) -> None:
    response.set_cookie(ADMIN_COOKIE, token, httponly=True, secure=_cookie_secure(), samesite='lax', max_age=_max_age_seconds(expires_at), path='/')

def set_csrf_cookie(response: Response, expires_at) -> str:
    """expires_at: same lifetime as the session cookie it accompanies - a
    CSRF cookie with no expiry at all defaults to a browser-session-only
    cookie, so a returning user within the session's real (e.g. 30-day)
    lifetime would still have a valid gs_session but a long-gone gs_csrf,
    failing CSRF on every state-changing request until they logged in
    again. Both cookies must expire together."""
    import secrets
    csrf_token = secrets.token_urlsafe(24)
    response.set_cookie(CSRF_COOKIE, csrf_token, httponly=False, secure=_cookie_secure(), samesite='lax', path='/', max_age=_max_age_seconds(expires_at))
    return csrf_token

def clear_session_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path='/')
    response.delete_cookie(CSRF_COOKIE, path='/')
CSRF_EXEMPT_PATHS = {'/auth/login', '/auth/logout', '/auth/join', '/admin/auth/google-login', '/admin/auth/code-login', '/admin/auth/logout'}

def require_csrf(request: Request) -> None:
    """Only enforced once a request is carrying a session cookie at all -
    a legacy request with no session (student/student2/3/4/5, or student6
    before login) is by definition not relying on cookie-based auth for
    whatever it's about to do, so there is nothing for CSRF to protect yet.
    Once a session cookie IS present, both it and the matching csrf_token
    cookie must have been set by OUR OWN /auth/login response - a
    cross-site form/fetch can forge the (ambient, cookie-carried) session
    cookie but cannot read gs_csrf to also send it back as a header."""
    if request.method not in STATE_CHANGING_METHODS:
        return
    request_path = request.url.path
    normalized_path = request_path[4:] if request_path.startswith('/api/') else request_path
    if normalized_path in CSRF_EXEMPT_PATHS:
        return
    if not (request.cookies.get(SESSION_COOKIE) or request.cookies.get(ADMIN_COOKIE)):
        return
    cookie_value = request.cookies.get(CSRF_COOKIE)
    header_value = request.headers.get(CSRF_HEADER)
    if not cookie_value or not header_value or cookie_value != header_value:
        raise HTTPException(status_code=403, detail='Missing or invalid CSRF token.')

def current_student(request: Request, service: AuthService=Depends(get_auth_service)) -> str:
    """The identity boundary for every student route: resolves student_id
    ONLY from the verified session cookie, never from anything the caller
    supplies. A student route that still accepts a student_id body/query
    field should stop trusting it and use this instead - see
    docs/deployment/access-model.md for which routes still need that pass
    (tracked as a known follow-up, not done in this pass - see the final
    report)."""
    token = request.cookies.get(SESSION_COOKIE)
    student_id = service.verify_session(token) if token else None
    if student_id is None:
        raise HTTPException(status_code=401, detail='Not logged in or session expired.')
    return student_id

def current_admin(request: Request, service: AuthService=Depends(get_auth_service)) -> str:
    token = request.cookies.get(ADMIN_COOKIE)
    email = service.verify_admin_session(token) if token else None
    if email is None:
        raise HTTPException(status_code=401, detail='Admin login required.')
    return email

def resolve_student_id(request: Request, claimed_student_id: str | None, service: AuthService | None=None) -> str:
    """The session cookie wins whenever one is present and valid: a logged-
    in request can never impersonate another student by editing the
    student_id it also happens to send, no matter what that field says.

    STRICT_MODE=False (api/main.py, local dev only): a request with NO
    cookie at all falls back to trusting the claimed id, exactly as every
    route did before auth existed - this is what keeps student/student2/
    student3/student4/student5 (which have no login screen and never send
    this cookie) working completely unmodified.

    STRICT_MODE=True (api/student_app.py - what actually gets deployed):
    the fallback is GONE. No cookie, an invalid cookie, or an
    expired/revoked session all return 401. There is no code path in
    strict mode that trusts a client-supplied student_id."""
    service = service or get_auth_service()
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        student_id = service.verify_session(token)
        if student_id is None:
            raise HTTPException(status_code=401, detail='Session expired - please log in again.')
        return student_id
    if STRICT_MODE:
        raise HTTPException(status_code=401, detail='Not logged in.')
    if not claimed_student_id:
        raise HTTPException(status_code=400, detail='student_id is required.')
    return claimed_student_id

def resolve_optional_student_id(request: Request, claimed_student_id: str | None, service: AuthService | None=None) -> str | None:
    """For routes where student_id is OPTIONAL and its absence still means
    something useful (GET /retrieve: no student_id -> a plain, anonymous
    graph query with no mastery overlay - legitimate, not a hole). A
    session, when present, always wins (same as resolve_student_id) - the
    overlay reflects whoever is actually logged in, never a claimed id.

    STRICT_MODE=False (local dev only): identical to today - a claimed id
    with no session is trusted as-is; None stays None.
    STRICT_MODE=True (deployed student service): no session AND nothing
    claimed -> None (the anonymous, mastery-free path stays available -
    this is NOT a student-data leak, there is no student_id in play).
    No session but a student_id WAS claimed -> 401 (that request IS
    asking for a specific student's mastery, which requires real auth)."""
    service = service or get_auth_service()
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        student_id = service.verify_session(token)
        if student_id is None:
            raise HTTPException(status_code=401, detail='Session expired - please log in again.')
        return student_id
    if STRICT_MODE and claimed_student_id:
        raise HTTPException(status_code=401, detail='Not logged in.')
    return claimed_student_id

def enforce_path_student_id(request: Request, path_student_id: str, service: AuthService | None=None) -> None:
    """For routes where student_id is a URL PATH segment (e.g.
    /students/{student_id}) rather than a body/query field - the path
    can't be silently rewritten to the session's own id the way
    resolve_student_id rewrites a body field, so instead: if a session
    cookie is present, it must name the SAME student as the path, or the
    request is rejected outright (a logged-in student6 user editing the
    URL to another student's id gets 403, not someone else's data).

    STRICT_MODE=False (local dev only): no session cookie at all is
    unaffected - same fallback reasoning as resolve_student_id.
    STRICT_MODE=True (deployed student service): no valid session is a
    401, full stop - see resolve_student_id's docstring."""
    service = service or get_auth_service()
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        if STRICT_MODE:
            raise HTTPException(status_code=401, detail='Not logged in.')
        return
    student_id = service.verify_session(token)
    if student_id is None:
        raise HTTPException(status_code=401, detail='Session expired - please log in again.')
    if student_id != path_student_id:
        raise HTTPException(status_code=403, detail="This session cannot access another student's data.")

def client_bucket_key(request: Request) -> str:
    """Rate-limit bucket for login attempts. X-Forwarded-For's first hop is
    trusted only behind Cloud Run's own load balancer (which sets it
    itself, not the client) - see docs/deployment/access-model.md."""
    forwarded = request.headers.get('x-forwarded-for')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.client.host if request.client else 'unknown'

def login_with_study_code(request: Request, response: Response, code: str, service: AuthService=Depends(get_auth_service)) -> dict:
    bucket_key = client_bucket_key(request)
    try:
        student_id = service.redeem_study_code(code, bucket_key_raw=bucket_key)
    except RateLimited as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except InvalidCredentials as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    token, expires_at = service.create_session(student_id, user_agent=request.headers.get('user-agent'))
    set_session_cookie(response, token, expires_at)
    set_csrf_cookie(response, expires_at)
    return {'student_id': student_id}

def logout_student(request: Request, response: Response, service: AuthService=Depends(get_auth_service)) -> dict:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        service.revoke_session(token)
    clear_session_cookies(response)
    return {'ok': True}

def session_student(request: Request, service: AuthService) -> str | None:
    """The student of a valid session cookie on this request, or None (never raises)."""
    token = request.cookies.get(SESSION_COOKIE)
    return service.verify_session(token) if token else None

def join_class_session(request: Request, response: Response, session_token: str, service: AuthService) -> dict:
    """Class QR join (step 2). A device that already holds a valid session is signed in to the same
    account and gets NO new code; otherwise one new pseudonymous participant and standard study code
    are issued for the session's cohort, and the device is signed in. Closed, expired or full
    sessions issue nothing (410); existing participants can still log in with their code."""
    response.headers['Cache-Control'] = 'no-store'
    existing = session_student(request, service)
    if existing is not None:
        return {'already_signed_in': True, 'student_id': existing}

    def create_student(student_id: str) -> None:
        get_db().upsert_student(student_id, consent_status='provisioned', study_arm=None)
    try:
        student_id, code, cohort = service.join_class_session(session_token, create_student=create_student)
    except ClassSessionUnavailable as exc:
        messages = {'not_found': 'This class link is not valid.', 'closed': 'This class session is closed.', 'expired': 'This class session has ended.', 'full': 'This class session has reached its limit.'}
        raise HTTPException(status_code=410, detail={'reason': exc.reason, 'message': messages.get(exc.reason, 'Unavailable')}) from exc
    token, expires_at = service.create_session(student_id, user_agent=request.headers.get('user-agent'))
    set_session_cookie(response, token, expires_at)
    set_csrf_cookie(response, expires_at)
    return {'already_signed_in': False, 'student_id': student_id, 'study_code': code, 'cohort_label': cohort['cohort_label']}
