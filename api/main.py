"""
PHASE 3a - FastAPI wrapper around retrieval/engine.py. Serves the
query-trace JSON the web/ frontend renders stage-by-stage.

GET /retrieve?q=<query>&student_id=<id>  -> full trace (retrieval/engine.py
    shape); student_id is optional - when given, each subgraph node's
    "mastery" field is overwritten with that student's real BKT mastery
    bucket (unseen/learning/mastered) instead of the hardcoded "unseen"
    placeholder. This is a post-hoc overlay done HERE, not inside
    retrieval/engine.py, which Phase 4 was instructed not to modify.
GET /health               -> {"status": "ok", "nodes_indexed": <int>}

PHASE 4 - GET /tutor/next?student_id=<id>&ka_id=<KA>  -> runs one adaptive-
    loop turn (agents/orchestrator.py) and returns the micro-lesson,
    citations, question, grading, mastery before/after, and next ZPD pick.
    No real students exist yet (no IRB/consent) - omit `answer` to fall
    back to the same synthetic test-student used in
    scripts/run_synthetic_student.py; pass `answer` to grade a real answer
    once that process exists.

PHASE 4c - expert-review harness (see review/service.py):
GET  /admin/review/queues                          -> per-tier counts + remaining per reviewer
GET  /admin/review/next?tier=&reviewer_id=          -> next un-reviewed item for this reviewer
GET  /admin/review/batch?tier=&reviewer_id=         -> next un-reviewed near-identical group
POST /admin/review/submit                           -> record a verdict; accept -> loads into Neo4j
GET  /admin/review/metrics                          -> Cohen's kappa + LLM-agreement

PHASE 5a - student experience + admin dashboard (local, no auth):
POST /students                        -> create/upsert a student (random pseudonym, no real names)
GET  /students                        -> list all students (admin)
GET  /students/{student_id}           -> one student's full row dump (admin, or the student's own dashboard)
POST /tutor/start                     -> phase 1 of a real chat turn: ZPD-pick a concept, return the
                                          micro-lesson + citations + check question (NO grading yet)
POST /tutor/answer                    -> phase 2: grade the student's typed answer, update BKT, pick next
                                          (unsure=true -> "I'm not sure": no grading, no BKT, mastery unchanged)
GET  /tutor/preview?student_id=&ka_id= -> PHASE 5c: cheap ZPD next-concept lookup, no LLM calls (Home screen)
POST /tutor/followup                  -> PHASE 5d: grounded "ask about this concept" follow-up, scoped to the
                                          same citations the current lesson used - never BKT/next-pick, logged
                                          to the followups table as confusion/engagement data
POST /sessions/start                  -> PHASE 5e: explicit new-session boundary (call on student login/re-entry)
GET  /students/{student_id}/sessions  -> PHASE 5e: this student's sessions, most recent first (admin Sessions view)

PHASE 5f - student5's three dedicated surfaces (Learn / Flashcards / Test):
POST /tutor/explain                   -> lesson + citations for ONE concept, no question - the "Explain this"
                                          bridge Flashcards/Test open into a scoped Learn view
POST /test/start                      -> citations + a check question for ONE concept, no lesson (Test never
                                          teaches mid-assessment); grading reuses POST /tutor/answer
POST /flashcards/review               -> log a self-rated flashcard review (again/hard/good/easy) and schedule
                                          its next due date - NOT graded, never touches BKT/mastery
GET  /flashcards/due                  -> this student's due flashcards for a KA (never-reviewed first)
GET  /admin/metrics                   -> reads the agent_eval table (Phase 4b)
GET  /admin/agent-activity            -> recent Tutoring-category agent calls: latency, cost, errors
GET  /admin/overview                  -> PHASE 5c: dashboard summary cards + chart data (students, cost, latency)

CORS is open (allow_origins=["*"]) - this is a local debug/trace tool, not
a deployed multi-tenant service; tighten this before any real deployment.

Usage:
    uvicorn api.main:app --reload --port 8000
"""
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
REPO_ROOT = Path(__file__).resolve().parent.parent
from auth.admin_google import AdminGoogleAuthError, verify_google_id_token
from auth.deps import ADMIN_COOKIE, clear_session_cookies, current_admin, enforce_path_student_id, get_auth_service, join_class_session, login_with_study_code, logout_student, require_csrf, resolve_optional_student_id, resolve_student_id, set_admin_session_cookie, set_csrf_cookie, set_session_cookie, session_student
from auth.service import AuthService, InvalidCredentials, RateLimited, SESSION_TOKEN_PATTERN, collect_names_enabled
from agents.orchestrator import explain_concept, preview_next_concept, run_turn, start_turn, submit_answer, submit_unsure
from agents.synthetic_student import SyntheticStudent
from agents.tutor_agent import answer_followup
from learner_model import flashcards
from learner_model import sessions as session_policy
from learner_model.db import get_db
from learner_model.policy import MASTERY_THRESHOLD
from retrieval.engine import RetrievalEngine
from review.service import get_service
engine: RetrievalEngine | None = None
_synthetic_student: SyntheticStudent | None = None

class StudyEventBody(BaseModel):
    event_id: str
    student_id: str
    mode: str
    event_type: str
    concept_id: str | None = None
    session_id: str | None = None
    payload: dict = Field(default_factory=dict)

class AssessmentStartBody(BaseModel):
    student_id: str
    kind: str = 'entry_pretest'

class AssessmentAnswerBody(BaseModel):
    item_id: str
    selected_option: str | None = None

class AssessmentSubmitBody(BaseModel):
    student_id: str
    instance_id: str
    answers: list[AssessmentAnswerBody]

class AssessmentReviewBody(BaseModel):
    reviewer_id: str
    item_id: str
    decision: str
    scores: dict[str, int]
    note: str = ''

class AssessmentAdjudicationBody(BaseModel):
    item_id: str
    decision: str
    note: str = ''

class AssessmentGenerateBody(BaseModel):
    ka_id: str

class AssetHumanReviewBody(BaseModel):
    asset_id: str
    reviewer_id: str
    review_stage: str
    correctness: int
    groundedness: int
    pedagogy: int
    decision: str
    note: str = ''

def _get_synthetic_student() -> SyntheticStudent:
    global _synthetic_student
    if _synthetic_student is None:
        _synthetic_student = SyntheticStudent(seed=42)
    return _synthetic_student

@asynccontextmanager
async def lifespan(app: FastAPI):
    global engine
    engine = RetrievalEngine()
    yield
    if engine:
        engine.close()
app = FastAPI(title='GraphSE-Learn Query-Trace API', lifespan=lifespan, dependencies=[Depends(require_csrf)])
app.add_middleware(CORSMiddleware, allow_origins=['*'], allow_methods=['*'], allow_headers=['*'])

class StudyCodeLoginBody(BaseModel):
    code: str

@app.post('/auth/login')
def auth_login(body: StudyCodeLoginBody, request: Request, response: Response, service: AuthService=Depends(get_auth_service)):
    """Study-code login (student6 only - see docs/deployment/access-model.md
    for why the other student surfaces don't call this). Sets the session
    + csrf cookies and returns the pseudonymous student_id this code
    belongs to - the frontend never chooses its own id anymore."""
    return login_with_study_code(request, response, body.code, service)

@app.post('/auth/logout')
def auth_logout(request: Request, response: Response, service: AuthService=Depends(get_auth_service)):
    return logout_student(request, response, service)

class JoinBody(BaseModel):
    s: str

@app.get('/auth/me')
def auth_me(request: Request, service: AuthService=Depends(get_auth_service)):
    """'Who am I': the device is remembered through its HttpOnly session cookie. 401 when the
    cookie is missing, expired or revoked. Returns only the pseudonymous id."""
    student_id = session_student(request, service)
    if student_id is None:
        raise HTTPException(status_code=401, detail='Not logged in.')
    return {'student_id': student_id}

@app.post('/auth/join')
def auth_join(body: JoinBody, request: Request, response: Response, service: AuthService=Depends(get_auth_service)):
    """Public and CSRF-exempt (like /auth/login): one scan of the class QR issues one study code."""
    return join_class_session(request, response, body.s, service)

@app.get('/join')
def join_redirect(s: str=''):
    """The class QR points here (https://<site>/join?s=<session id>); the student app takes over."""
    from fastapi.responses import RedirectResponse
    from urllib.parse import quote
    if not SESSION_TOKEN_PATTERN.match(s):
        return RedirectResponse('/student6.html', status_code=302)
    return RedirectResponse(f'/student6.html?s={quote(s)}', status_code=302)

class RecoveryNameBody(BaseModel):
    name: str = ''

class RecoveryReissueBody(BaseModel):
    student_id: str

def _require_collect_names():
    if not collect_names_enabled():
        raise HTTPException(status_code=404, detail='Not found')

@app.get('/auth/features')
def auth_features():
    """Public feature flags the student page needs before sign-in."""
    return {'collect_names': collect_names_enabled()}

@app.get('/auth/recovery-name')
def get_recovery_name(request: Request, response: Response, service: AuthService=Depends(get_auth_service)):
    _require_collect_names()
    student_id = session_student(request, service)
    if student_id is None:
        raise HTTPException(status_code=401, detail='Not logged in.')
    response.headers['Cache-Control'] = 'no-store'
    return {'name': service.get_recovery_name(student_id) or ''}

@app.put('/auth/recovery-name')
def put_recovery_name(body: RecoveryNameBody, request: Request, response: Response, service: AuthService=Depends(get_auth_service)):
    """A signed-in participant sets, edits or clears their own optional recovery name."""
    _require_collect_names()
    student_id = session_student(request, service)
    if student_id is None:
        raise HTTPException(status_code=401, detail='Not logged in.')
    try:
        has_name = service.set_recovery_name(student_id, body.name)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    response.headers['Cache-Control'] = 'no-store'
    return {'has_name': has_name}

@app.get('/admin/recovery/search')
def admin_recovery_search(response: Response, q: str='', service: AuthService=Depends(get_auth_service)):
    _require_collect_names()
    try:
        rows = service.search_recovery_names(q)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    response.headers['Cache-Control'] = 'no-store'
    return rows

@app.post('/admin/recovery/reissue')
def admin_recovery_reissue(body: RecoveryReissueBody, request: Request, response: Response, service: AuthService=Depends(get_auth_service)):
    """Find a student by name, then issue a new code: the old code and all sessions stop working."""
    _require_collect_names()
    try:
        code = service.reissue_code(body.student_id, admin_id=_admin_identity(request, service))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail='Participant not found') from exc
    response.headers['Cache-Control'] = 'no-store'
    return {'student_id': body.student_id, 'study_code': code}

class ClassSessionBody(BaseModel):
    cohort_label: str
    class_size: int
    is_test: bool = False

def _join_base_url() -> str:
    """Public base URL of the student site for the QR. Must be https in production."""
    import os
    base = os.environ.get('JOIN_BASE_URL', '').strip().rstrip('/')
    production = os.environ.get('APP_ENV', '').strip().lower() == 'production'
    if production and (not base.startswith('https://')):
        raise HTTPException(status_code=500, detail='JOIN_BASE_URL must be set to the https student site in production.')
    return base or 'http://127.0.0.1:5173'

def _with_join_url(session: dict) -> dict:
    return {**session, 'join_url': f"{_join_base_url()}/join?s={session['session_token']}"}

def _admin_identity(request: Request, service: AuthService) -> str:
    token = request.cookies.get(ADMIN_COOKIE)
    return (service.verify_admin_session(token) if token else None) or 'local-dev'

@app.post('/admin/class-sessions')
def admin_open_class_session(body: ClassSessionBody, request: Request, service: AuthService=Depends(get_auth_service)):
    try:
        session = service.open_class_session(cohort_label=body.cohort_label, class_size=body.class_size, is_test=body.is_test, created_by=_admin_identity(request, service))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _with_join_url(session)

@app.get('/admin/class-sessions')
def admin_list_class_sessions(service: AuthService=Depends(get_auth_service)):
    return [_with_join_url(s) for s in service.list_class_sessions()]

@app.post('/admin/class-sessions/{session_token}/close')
def admin_close_class_session(session_token: str, service: AuthService=Depends(get_auth_service)):
    try:
        return _with_join_url(service.close_class_session(session_token))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail='Class session not found') from exc

@app.get('/admin/class-sessions/{session_token}/qr.png')
def admin_class_session_qr(session_token: str, scale: int=Query(12, ge=2, le=40), service: AuthService=Depends(get_auth_service)):
    """PNG of the class QR. It encodes only https://<site>/join?s=<random session id>."""
    import io
    import segno
    from fastapi.responses import Response as RawResponse
    try:
        session = _with_join_url(service.class_session(session_token))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail='Class session not found') from exc
    buf = io.BytesIO()
    segno.make(session['join_url'], error='m').save(buf, kind='png', scale=scale, border=4)
    label = ''.join((c if c.isalnum() else '-' for c in session['cohort_label']))[:40] or 'class'
    return RawResponse(buf.getvalue(), media_type='image/png', headers={'Content-Disposition': f'attachment; filename="class-qr-{label}.png"', 'Cache-Control': 'no-store'})

class AdminGoogleLoginBody(BaseModel):
    id_token: str

class AdminCodeLoginBody(BaseModel):
    code: str

class StudyCodeIssueBody(BaseModel):
    student_id: str | None = None
    study_arm: str | None = None

@app.post('/admin/auth/google-login')
def admin_auth_google_login(body: AdminGoogleLoginBody, response: Response, service: AuthService=Depends(get_auth_service)):
    """Verifies the Google-signed ID token (see auth/admin_google.py), then
    checks the resulting email against admin_accounts - two separate
    checks, so "is this really a Google account" never alone grants admin
    access. Emails are added to admin_accounts out-of-band via
    scripts/admin_allowlist.py, never through an API route (no route lets
    an already-logged-in admin grant more admins over the network)."""
    try:
        email = verify_google_id_token(body.id_token)
    except AdminGoogleAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    if not service.is_admin_email_allowed(email):
        raise HTTPException(status_code=403, detail='This Google account is not on the admin allowlist.')
    token, expires_at = service.create_admin_session(email)
    set_admin_session_cookie(response, token, expires_at)
    set_csrf_cookie(response, expires_at)
    return {'email': email}

@app.post('/admin/auth/code-login')
def admin_auth_code_login(body: AdminCodeLoginBody, request: Request, response: Response, service: AuthService=Depends(get_auth_service)):
    """Exchange an out-of-band admin code for a short-lived admin session."""
    forwarded = request.headers.get('x-forwarded-for', '').split(',', 1)[0].strip()
    bucket = forwarded or (request.client.host if request.client else 'unknown')
    try:
        admin_id = service.redeem_admin_access_code(body.code, bucket_key_raw=bucket)
    except RateLimited as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except InvalidCredentials as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    token, expires_at = service.create_admin_session(admin_id)
    set_admin_session_cookie(response, token, expires_at)
    set_csrf_cookie(response, expires_at)
    return {'email': admin_id}

@app.post('/admin/auth/logout')
def admin_auth_logout(request: Request, response: Response, service: AuthService=Depends(get_auth_service)):
    token = request.cookies.get(ADMIN_COOKIE)
    if token:
        service.revoke_admin_session(token)
    response.delete_cookie(ADMIN_COOKIE, path='/')
    response.delete_cookie('gs_csrf', path='/')
    return {'ok': True}

@app.get('/admin/auth/whoami')
def admin_auth_whoami(email: str=Depends(current_admin)):
    return {'email': email}

@app.get('/admin/auth/config')
def admin_auth_config():
    """Public bootstrap data needed before an administrator can sign in.

    A Google OAuth client id is public configuration, not a secret. Returning
    it at runtime avoids baking an environment-specific value into the Vite
    bundle and lets the same Docker image move from staging to production.
    """
    import os
    client_id = os.environ.get('GOOGLE_ADMIN_CLIENT_ID', '').strip()
    service = get_auth_service()
    code_enabled = service.has_admin_access_codes()
    return {'google_client_id': client_id, 'google_enabled': bool(client_id), 'code_enabled': code_enabled, 'enabled': bool(client_id) or code_enabled, 'mastery_threshold': MASTERY_THRESHOLD, 'collect_names': collect_names_enabled()}

@app.post('/admin/study-codes/issue')
def admin_issue_study_code(body: StudyCodeIssueBody, response: Response, service: AuthService=Depends(get_auth_service)):
    """Provision a new pseudonymous participant or reissue an existing code.

    The plaintext credential is returned exactly in this response and is
    never persisted. Reissuing also revokes existing browser sessions so a
    lost code cannot remain useful through an old logged-in device.
    """
    import secrets
    student_id = (body.student_id or '').strip() or f'study-{secrets.token_hex(4)}'
    db = get_db()
    existing = db.dump_rows(student_id).get('students', [])
    if not existing:
        db.upsert_student(student_id, consent_status='provisioned', study_arm=body.study_arm)
    code = service.issue_study_code(student_id)
    service.revoke_all_sessions(student_id)
    response.headers['Cache-Control'] = 'no-store'
    return {'student_id': student_id, 'study_code': code, 'reissued': bool(existing)}

@app.get('/assessments/entry/status')
def assessment_entry_status(request: Request, student_id: str):
    from learner_model.assessment_forms import status
    student_id = resolve_student_id(request, student_id)
    return status(student_id)

@app.get('/assessments/posttest/status')
def assessment_posttest_status(request: Request, student_id: str):
    """Step 5: the parallel post-test is available only while an admin has opened it."""
    from learner_model.assessment_forms import EXIT_KIND, status
    student_id = resolve_student_id(request, student_id)
    return status(student_id, EXIT_KIND)

@app.get('/admin/assessments/posttest')
def admin_posttest_window():
    from learner_model.assessment_forms import EXIT_KIND, active_form
    from learner_model.parallel_forms import window
    form = active_form(EXIT_KIND)
    completions = [r for r in get_db().list_records('assessment_completion') if r['record_key'].endswith(f'::{EXIT_KIND}')]
    return {**window(EXIT_KIND), 'form_id': form.get('form_id') if form else None, 'items': len(form['items']) if form else 0, 'completed': len(completions)}

@app.post('/admin/assessments/posttest/{action}')
def admin_posttest_set(action: str, request: Request, service: AuthService=Depends(get_auth_service)):
    """The admin opens or closes the post-test for all students (step 5)."""
    from learner_model.assessment_forms import EXIT_KIND, active_form
    from learner_model.parallel_forms import set_window
    if action not in ('open', 'close'):
        raise HTTPException(status_code=404, detail='Not found')
    if action == 'open' and active_form(EXIT_KIND) is None:
        raise HTTPException(status_code=409, detail='No approved post-test form is active yet')
    return set_window(action == 'open', admin=_admin_identity(request, service))

@app.post('/assessments/start')
def assessment_start(body: AssessmentStartBody, request: Request):
    from learner_model.assessment_forms import start
    body.student_id = resolve_student_id(request, body.student_id)
    try:
        return start(body.student_id, body.kind)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

@app.post('/assessments/submit')
def assessment_submit(body: AssessmentSubmitBody, request: Request):
    from learner_model.assessment_forms import submit
    body.student_id = resolve_student_id(request, body.student_id)
    try:
        return submit(body.student_id, body.instance_id, [a.model_dump() if hasattr(a, 'model_dump') else a.dict() for a in body.answers])
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

@app.get('/admin/assessment-items')
def admin_assessment_items():
    from learner_model.assessment_review import dashboard
    return dashboard()

@app.post('/admin/assessment-items/review')
def admin_assessment_item_review(body: AssessmentReviewBody):
    from learner_model.assessment_review import submit
    try:
        return submit(body.reviewer_id, body.item_id, body.decision, body.scores, body.note)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

@app.post('/admin/assessment-items/adjudicate')
def admin_assessment_item_adjudicate(body: AssessmentAdjudicationBody):
    from learner_model.assessment_review import adjudicate
    try:
        return adjudicate(body.item_id, body.decision, body.note)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

@app.post('/admin/assessment-items/generate')
def admin_assessment_item_generate(body: AssessmentGenerateBody):
    from learner_model.assessment_review import generate_candidate
    if engine is None:
        raise HTTPException(status_code=503, detail='engine not initialized')
    try:
        return generate_candidate(body.ka_id, engine)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

@app.post('/admin/assessment-items/activate-form')
def admin_assessment_activate_form():
    from learner_model.assessment_review import activate_accepted_form
    try:
        return activate_accepted_form()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

@app.get('/v5/capabilities')
def student_v5_capabilities():
    return {'api_version': '5h', 'engine_ready': engine is not None, 'mastery_threshold': MASTERY_THRESHOLD, 'features': ['session_transcripts', 'mcq_test', 'test_runs', 'study_events', 'flashcard_history', 'entry_pretest']}

@app.get('/v6/capabilities')
def student_v6_capabilities():
    return {'api_version': '6a', 'engine_ready': engine is not None, 'mastery_threshold': MASTERY_THRESHOLD, 'features': ['free_concept_chat', 'session_end_assessment', 'learner_level', 'misconception_tracking', 'recommendations', 'learning_assets', 'session_transcripts', 'study_events', 'session_satisfaction', 'entry_pretest']}

class V6SessionStartBody(BaseModel):
    student_id: str
    session_id: str | None = None

class V6TurnBody(BaseModel):
    student_id: str
    concept_id: str
    concept_name: str
    ka_id: str | None = None
    intent: str = 'free_question'
    question: str
    answer: str
    citations: list[dict] = Field(default_factory=list)
    response_type: str = 'grounded_text'
    source_type: str = 'swebok_grounded'
    model: str | None = None
    asset: dict | None = None
    presentation: dict | None = None
    focus: dict | None = None
    action: str | None = None
    target: str | None = None
    language: str | None = None

class V6SessionFinishBody(BaseModel):
    student_id: str

class V6SessionSatisfactionBody(BaseModel):
    student_id: str
    event_id: str
    rating: str
    concept_id: str | None = None
    turn_count: int = Field(default=0, ge=0)

class V6ChatBody(BaseModel):
    student_id: str
    session_id: str
    ka_id: str
    concept_id: str
    concept_name: str
    citations: list[dict] = Field(default_factory=list)
    question: str

class MisconceptionReviewBody(BaseModel):
    reviewer_id: str
    verdict: str
    note: str = ''

@app.post('/v6/learning-sessions/start')
def v6_learning_session_start(body: V6SessionStartBody, request: Request):
    from learner_model.v6_learning import start_learning_session
    body.student_id = resolve_student_id(request, body.student_id)
    session_id = body.session_id or session_policy.get_or_create_session(body.student_id, get_db().all_mastery(body.student_id))
    try:
        return start_learning_session(body.student_id, session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail='Learning session not found') from exc

@app.post('/v6/learning-sessions/{session_id}/turns')
def v6_learning_session_turn(session_id: str, body: V6TurnBody, request: Request):
    from learner_model.v6_learning import record_turn
    body.student_id = resolve_student_id(request, body.student_id)
    try:
        return record_turn(body.student_id, session_id, body.concept_id, body.concept_name, body.intent, body.question, body.answer, body.citations, body.response_type, body.source_type, ka_id=body.ka_id, asset=body.asset, model=body.model, presentation=body.presentation, focus=body.focus, action=body.action, target=body.target, language=body.language)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

@app.post('/v6/learning-sessions/{session_id}/finish')
def v6_learning_session_finish(session_id: str, body: V6SessionFinishBody, request: Request):
    from learner_model.v6_learning import finish_learning_session
    body.student_id = resolve_student_id(request, body.student_id)
    try:
        return finish_learning_session(body.student_id, session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

@app.get('/v6/learning-sessions/{session_id}/satisfaction')
def v6_learning_session_satisfaction(session_id: str, student_id: str, request: Request):
    from learner_model.v6_learning import session_satisfaction
    student_id = resolve_student_id(request, student_id)
    try:
        return session_satisfaction(student_id, session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

@app.post('/v6/learning-sessions/{session_id}/satisfaction')
def v6_learning_session_satisfaction_save(session_id: str, body: V6SessionSatisfactionBody, request: Request):
    from learner_model.v6_learning import record_session_satisfaction
    body.student_id = resolve_student_id(request, body.student_id)
    try:
        return record_session_satisfaction(body.student_id, session_id, body.rating, event_id=body.event_id, concept_id=body.concept_id, turn_count=body.turn_count)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

@app.get('/v6/learning-sessions/{session_id}/concepts/{concept_id}/conversation')
def v6_concept_conversation(session_id: str, concept_id: str, student_id: str, request: Request):
    from learner_model.v6_learning import conversation_context
    student_id = resolve_student_id(request, student_id)
    try:
        return conversation_context(student_id, session_id, concept_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

@app.get('/v6/students/{student_id}/recommendations')
def v6_student_recommendations(student_id: str, request: Request):
    from learner_model.v6_learning import recommendations
    enforce_path_student_id(request, student_id)
    return recommendations(student_id)

@app.get('/v6/students/{student_id}/misconceptions')
def v6_student_misconceptions(student_id: str, request: Request, include_resolved: bool=True):
    from learner_model.v6_learning import list_misconceptions
    enforce_path_student_id(request, student_id)
    return {'student_id': student_id, 'items': list_misconceptions(student_id, include_resolved)}

@app.post('/admin/misconceptions/{record_id}/review')
def admin_misconception_review(record_id: str, body: MisconceptionReviewBody):
    from learner_model.v6_learning import review_misconception
    try:
        return review_misconception(record_id, body.reviewer_id, body.verdict, body.note)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

@app.post('/v6/chat')
def v6_chat(body: V6ChatBody, request: Request):
    body.student_id = resolve_student_id(request, body.student_id)
    if not body.question.strip():
        raise HTTPException(status_code=400, detail='question must not be blank')
    from agents.v6_tutor_agent import answer
    from learner_model.v6_learning import conversation_context, learner_level, record_turn
    if engine is None:
        raise HTTPException(status_code=503, detail='engine not initialized')
    try:
        level = learner_level(body.student_id)
        context = conversation_context(body.student_id, body.session_id, body.concept_id)
        citations = engine.citations_for_node(body.concept_id)
        graph_context = {'relationships': [], 'relationship_note': 'No validated contrasts_with relationship was retrieved.'}
        question_lower = body.question.lower()
        if any((word in question_lower for word in ('compare', 'contrast', 'different'))) and engine is not None:
            trace = engine.retrieve(f'{body.concept_name}: {body.question}', top_k=3, max_hops=1, max_nodes=10)
            for citation in trace.get('citations', []):
                if citation not in citations:
                    citations.append(citation)
            graph_context = {'relationships': trace.get('subgraph', {}).get('edges', []), 'relationship_note': 'Retrieved graph edges are related/structural evidence; none is a validated contrasts_with edge unless explicitly typed contrasts_with.'}
        result = answer(body.student_id, body.concept_id, body.concept_name, citations, body.question.strip(), level['level'], context['history'], context['latest_asset'], graph_context, context.get('focus'), context.get('recent_assets'))
        turn = record_turn(body.student_id, body.session_id, body.concept_id, body.concept_name, result.get('action', 'free_question'), body.question.strip(), result['answer'], result.get('citations_used', []), result.get('response_type', 'grounded_text'), 'generated_illustration' if result.get('asset') else 'conversation_meta' if result.get('action') == 'meta' else 'swebok_grounded', ka_id=body.ka_id, asset=result.get('asset'), model=result.get('model'), level=level, presentation=result.get('presentation'), focus=result.get('focus'), action=result.get('action'), target=result.get('target'), language=result.get('language'))
        misconception = result.get('misconception')
        if misconception:
            from learner_model.v6_learning import record_misconception
            record_misconception(body.student_id, body.session_id, body.concept_id, misconception['label'], {'student_claim': misconception['student_claim'], 'correction': misconception['correction'], 'student_message': body.question.strip()}, concept_name=body.concept_name, ka_id=body.ka_id, confused_with=misconception.get('confused_with'), confidence=misconception['confidence'], method='tutor_detected_explicit_claim', source_turn_id=turn['turn_id'])
        return {**result, 'learner_level': level, 'turn_id': turn['turn_id']}
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

@app.post('/v5/events')
def save_study_event(body: StudyEventBody, request: Request):
    body.student_id = resolve_student_id(request, body.student_id)
    allowed = {'presented', 'displayed', 'flipped', 'flip_returned', 'explanation_opened', 'explanation_closed', 'answer_drafted', 'answer_submitted', 'rating_submitted', 'manual_concept_selected', 'technical_failure', 'view_opened'}
    if body.event_type not in allowed:
        raise HTTPException(status_code=422, detail='Unsupported study event type')
    try:
        session_id = body.session_id or session_policy.get_or_create_session(body.student_id, get_db().all_mastery(body.student_id))
        get_db().log_study_event(event_id=body.event_id, student_id=body.student_id, session_id=session_id, mode=body.mode, event_type=body.event_type, concept_id=body.concept_id, payload=body.payload)
        return {'saved': True, 'session_id': session_id}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

@app.get('/v5/students/{student_id}/concepts/{concept_id}/history')
def concept_mode_history(student_id: str, concept_id: str, request: Request, mode: str | None=None):
    enforce_path_student_id(request, student_id)
    return {'events': get_db().list_study_events(student_id, concept_id=concept_id, mode=mode)}

@app.get('/health')
def health():
    if engine is None:
        raise HTTPException(status_code=503, detail='engine not initialized')
    return {'status': 'ok', 'nodes_indexed': len(engine.node_ids), 'mastery_threshold': MASTERY_THRESHOLD}

@app.get('/concepts')
def list_concepts(ka_id: str=Query('KA05', description='Knowledge Area id, e.g. KA03/KA04/KA05')):
    """Every domain node with provenance from this KA - the candidate pool
    the ZPD policy picks from (learner_model.policy.get_ka_concept_ids).
    Used by the student mini-dashboard to show unseen/learning/mastered
    buckets for the WHOLE KA, not just concepts already attempted."""
    from learner_model.policy import get_ka_concept_ids
    try:
        return get_ka_concept_ids(ka_id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

@app.get('/admin/concepts')
def admin_list_concepts(ka_id: str=Query('KA05')):
    """Admin-service alias so the dashboard never needs a student route."""
    return list_concepts(ka_id)

@app.get('/concepts/structured')
def list_concepts_structured(ka_id: str=Query('KA05', description='Knowledge Area id, e.g. KA03/KA04/KA05')):
    """The same concept pool as /concepts, grouped into the KA's real
    numbered SWEBOK sections for the student Course page's unit path view
    (learner_model.policy.get_structured_ka). Read-only graph structure -
    does not touch mastery, BKT, or recommendation logic."""
    from learner_model.policy import get_structured_ka
    try:
        return get_structured_ka(ka_id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

@app.get('/admin/concepts/structured')
def admin_list_concepts_structured(ka_id: str=Query('KA05')):
    """Admin-service alias so the dashboard never needs a student route."""
    return list_concepts_structured(ka_id)

@app.get('/retrieve')
def retrieve(request: Request, q: str=Query(..., min_length=1, description="Natural-language query, e.g. 'coupling'"), student_id: str | None=Query(None, description="If given, overlays this student's real BKT mastery onto subgraph nodes")):
    student_id = resolve_optional_student_id(request, student_id)
    if engine is None:
        raise HTTPException(status_code=503, detail='engine not initialized')
    try:
        trace = engine.retrieve(q)
        if student_id:
            db = get_db()
            for node in trace['subgraph']['nodes']:
                p = db.latest_mastery(student_id, node['id'])
                if p is None:
                    node['mastery'] = 'unseen'
                elif p >= MASTERY_THRESHOLD:
                    node['mastery'] = 'mastered'
                else:
                    node['mastery'] = 'learning'
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return trace

@app.get('/tutor/next')
def tutor_next(request: Request, student_id: str=Query(..., min_length=1, description='Random pseudonym - never a real name'), ka_id: str=Query('KA05', description='Knowledge Area to pick the next concept from'), answer: str | None=Query(None, description="A real student's answer text. Omit to use the synthetic test-student fallback (no real students exist yet - see PROJECT_STATUS.md Phase 4).")):
    student_id = resolve_student_id(request, student_id)
    if engine is None:
        raise HTTPException(status_code=503, detail='engine not initialized')
    provider = (lambda cid, cname, cits, names: answer) if answer is not None else _get_synthetic_student().answer
    try:
        state = run_turn(student_id=student_id, ka_id=ka_id, engine=engine, answer_provider=provider)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if state.get('concept_id') is None:
        return {'student_id': student_id, 'ka_id': ka_id, 'concept_id': None, 'next_pick': state['next_pick']}
    return {'student_id': student_id, 'ka_id': ka_id, 'concept_id': state['concept_id'], 'concept_name': state['concept_name'], 'mastery_before_turn': state['mastery_before_turn'], 'citations': state['citations'], 'subgraph': state['subgraph'], 'lesson': state['lesson'], 'question': state['question'], 'answer_text': state['answer_text'], 'grading': state['grading'], 'p_before': state['p_before'], 'p_after': state['p_after'], 'next_pick': state['next_pick']}

class ReviewSubmitBody(BaseModel):
    reviewer_id: str
    item_id: str
    verdict: str
    note: str = ''
    edited: dict | None = None

@app.get('/admin/review/queues')
def review_queues():
    try:
        return get_service().queue_summary()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

@app.get('/admin/review/next')
def review_next(tier: str=Query(..., description="'verify' or 'judge'"), reviewer_id: str=Query(...)):
    try:
        item = get_service().get_next(tier, reviewer_id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {'item': item}

@app.get('/admin/review/batch')
def review_batch(tier: str=Query(..., description="'verify' or 'judge'"), reviewer_id: str=Query(...)):
    try:
        items = get_service().get_batch(tier, reviewer_id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {'items': items}

@app.post('/admin/review/submit')
def review_submit(body: ReviewSubmitBody):
    try:
        return get_service().submit(reviewer_id=body.reviewer_id, item_id=body.item_id, verdict=body.verdict, note=body.note, edited=body.edited)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

@app.get('/admin/review/metrics')
def review_metrics():
    try:
        return get_service().metrics()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

class StudentCreateBody(BaseModel):
    student_id: str
    study_arm: str | None = 'phase5_demo'

@app.post('/students')
def create_student(body: StudentCreateBody):
    """Upsert - safe to call every time a student enters their id, whether
    it's new or returning. consent_status is honest about what this is:
    no IRB/consent process exists yet, so nothing here is a real study
    participant (see PROJECT_STATUS.md Phase 4)."""
    try:
        db = get_db()
        db.upsert_student(body.student_id, consent_status='local_demo_no_irb', study_arm=body.study_arm)
        return db.dump_rows(body.student_id)['students'][0]
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

@app.get('/students')
def list_students():
    try:
        return get_db().list_students()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

@app.get('/admin/students')
def admin_list_students():
    return list_students()

class ParticipantLabelBody(BaseModel):
    study_label: str

@app.post('/admin/students/{student_id}/label')
def admin_set_participant_label(student_id: str, body: ParticipantLabelBody):
    label = body.study_label.strip()
    if not label or len(label) > 80:
        raise HTTPException(status_code=422, detail='Study label must contain 1 to 80 characters')
    db = get_db()
    if not db.dump_rows(student_id).get('students'):
        raise HTTPException(status_code=404, detail='Participant was not found')
    db.set_participant_label(student_id, label)
    return {'student_id': student_id, 'study_label': label}

def _student_detail(student_id: str, student_facing: bool=False):
    db = get_db()
    rows = db.dump_rows(student_id)
    if not rows['students']:
        raise HTTPException(status_code=404, detail=f'no student with id {student_id!r}')
    from learner_model.test_runs import list_runs
    assessment_completions = [record['payload'] for record in db.list_records('assessment_completion') if record['record_key'].startswith(f'{student_id}::')]
    if student_facing:
        from learner_model.assessment_forms import student_view
        assessment_completions = [student_view(c) for c in assessment_completions]
    from learner_model.v6_learning import list_misconceptions
    return {**rows, 'mastery': db.all_mastery(student_id), 'test_runs': list_runs(student_id, db), 'assessment_completions': assessment_completions, 'misconceptions': list_misconceptions(student_id, True)}

@app.get('/students/{student_id}')
def get_student(student_id: str, request: Request):
    enforce_path_student_id(request, student_id)
    try:
        return _student_detail(student_id, student_facing=True)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

@app.get('/admin/students/{student_id}')
def admin_get_student(student_id: str):
    try:
        return _student_detail(student_id)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

class TutorStartBody(BaseModel):
    student_id: str
    ka_id: str = 'KA05'
    just_answered_concept_id: str | None = None
    just_answered_correct: bool | None = None
    concept_id: str | None = None

@app.post('/tutor/start')
def tutor_start(body: TutorStartBody, request: Request):
    """Phase 1 of a real chat turn: ZPD-picks a concept and returns the
    micro-lesson + citations + check question. No grading yet - the
    frontend shows this, collects the student's typed answer, then calls
    POST /tutor/answer with everything this returned plus that answer.

    just_answered_concept_id/just_answered_correct: pass the PREVIOUS
    turn's concept_id + grading.correct through when starting the NEXT
    turn, so the misconception-routing override in
    learner_model.policy.pick_next_concept still applies across the two-
    call split (mirrors what run_turn's single-call version already does
    internally)."""
    body.student_id = resolve_student_id(request, body.student_id)
    if engine is None:
        raise HTTPException(status_code=503, detail='engine not initialized')
    try:
        forced = None
        if body.concept_id:
            from learner_model.policy import get_ka_concept_ids
            forced = next((c for c in get_ka_concept_ids(body.ka_id) if c['id'] == body.concept_id), None)
            if forced is None:
                raise HTTPException(status_code=422, detail='Selected concept is not part of this topic')
        state = start_turn(student_id=body.student_id, ka_id=body.ka_id, engine=engine, concept_id=forced['id'] if forced else None, concept_name=forced['name'] if forced else None, just_answered_concept_id=body.just_answered_concept_id, just_answered_correct=body.just_answered_correct)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if state.get('concept_id') is None:
        return {'student_id': body.student_id, 'ka_id': body.ka_id, 'concept_id': None, 'next_pick': state['next_pick']}
    return {'student_id': body.student_id, 'ka_id': body.ka_id, 'concept_id': state['concept_id'], 'concept_name': state['concept_name'], 'mastery_before_turn': state['mastery_before_turn'], 'citations': state['citations'], 'subgraph': state['subgraph'], 'lesson': state['lesson'], 'question': state['question']}

@app.get('/tutor/preview')
def tutor_preview(request: Request, student_id: str=Query(..., min_length=1), ka_id: str=Query('KA05')):
    """PHASE 5c - cheap ZPD lookup, NO LLM calls: which concept comes next
    for this student in this KA. Used by the student v3 Home screen's
    "Continue" card so it can show the next concept instantly without
    generating a lesson the student may not tap into - see
    agents.orchestrator.preview_next_concept()'s docstring for why this
    stays consistent with the real POST /tutor/start call."""
    student_id = resolve_student_id(request, student_id)
    try:
        return preview_next_concept(student_id=student_id, ka_id=ka_id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

class TutorAnswerBody(BaseModel):
    student_id: str
    ka_id: str = 'KA05'
    concept_id: str
    concept_name: str
    citations: list[dict]
    lesson: dict
    question: dict
    mastery_before_turn: float
    answer_text: str
    unsure: bool = False
    mode: str = 'qa'
    idempotency_key: str | None = None

@app.post('/tutor/answer')
def tutor_answer(body: TutorAnswerBody, request: Request):
    """Phase 2: grades the student's real typed answer, updates BKT, logs
    the interaction, and picks the next ZPD concept.

    unsure=True (PHASE 5c "I'm not sure"): skips grading and BKT entirely -
    an abstention is absence of evidence, not a wrong answer, and must
    leave mastery byte-for-byte unchanged. See
    agents.orchestrator.submit_unsure()'s docstring."""
    body.student_id = resolve_student_id(request, body.student_id)
    try:
        if body.unsure:
            state = submit_unsure(student_id=body.student_id, ka_id=body.ka_id, concept_id=body.concept_id, concept_name=body.concept_name, lesson=body.lesson, question=body.question, mode=body.mode)
        else:
            state = submit_answer(student_id=body.student_id, ka_id=body.ka_id, concept_id=body.concept_id, concept_name=body.concept_name, citations=body.citations, lesson=body.lesson, question=body.question, mastery_before_turn=body.mastery_before_turn, answer_text=body.answer_text, mode=body.mode, idempotency_key=body.idempotency_key)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {'grading': state['grading'], 'p_before': state['p_before'], 'p_after': state['p_after'], 'next_pick': state['next_pick']}

class TutorFollowupBody(BaseModel):
    student_id: str
    concept_id: str
    concept_name: str
    citations: list[dict]
    question: str

@app.post('/tutor/followup')
def tutor_followup(body: TutorFollowupBody, request: Request):
    """PHASE 5d - grounded 'ask about this concept' follow-up. Reuses the
    exact citations the current lesson was built from (passed through by
    the frontend, same as /tutor/answer) rather than re-retrieving - the
    student is asking about what they just read. Never touches BKT or the
    next ZPD pick; logged to the followups table only, as confusion data."""
    body.student_id = resolve_student_id(request, body.student_id)
    if not body.question.strip():
        raise HTTPException(status_code=400, detail='question must not be blank')
    try:
        result = answer_followup(student_id=body.student_id, concept_id=body.concept_id, concept_name=body.concept_name, citations=body.citations, question=body.question.strip())
        mastery_snapshot = get_db().all_mastery(body.student_id)
        session_id = session_policy.get_or_create_session(body.student_id, mastery_snapshot)
        get_db().log_followup(student_id=body.student_id, concept_id=body.concept_id, question=body.question.strip(), answer=result['answer'], in_scope=bool(result.get('in_scope')), session_id=session_id)
        session_policy.touch_session(session_id, followup=True)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return result

class TutorExplainBody(BaseModel):
    student_id: str
    ka_id: str = 'KA05'
    concept_id: str
    concept_name: str

@app.post('/tutor/explain')
def tutor_explain(body: TutorExplainBody, request: Request):
    """PHASE 5f - the "Explain this" bridge: lesson + citations for ONE
    concept, no question generated and no ZPD pick (the concept is fixed,
    chosen by the caller - Flashcards/Test's own item, not the policy).
    Used both by Flashcards/Test's "Explain this" action and by student5's
    LearnView when it renders a scoped (non-continuous) detour."""
    body.student_id = resolve_student_id(request, body.student_id)
    if engine is None:
        raise HTTPException(status_code=503, detail='engine not initialized')
    try:
        state = explain_concept(student_id=body.student_id, ka_id=body.ka_id, concept_id=body.concept_id, concept_name=body.concept_name, engine=engine)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {'concept_id': state['concept_id'], 'concept_name': state['concept_name'], 'mastery_before_turn': state['mastery_before_turn'], 'citations': state['citations'], 'lesson': state['lesson']}

class TestStartBody(BaseModel):
    student_id: str
    ka_id: str = 'KA05'
    concept_id: str
    concept_name: str
    run_id: str | None = None

class TestRunStartBody(BaseModel):
    student_id: str
    ka_id: str
    test_type: str = 'practice'
    retake_of: str | None = None
    run_id: str | None = None
    source_learning_session_id: str | None = None

class TestRunCompleteBody(BaseModel):
    student_id: str

class TestRunFailureBody(BaseModel):
    student_id: str
    reason: str

class TestConceptOrderBody(BaseModel):
    student_id: str
    concepts: list[dict]

@app.post('/test/concept-order')
def test_concept_order(body: TestConceptOrderBody, request: Request):
    """Progress check: the student's studied concepts first, then the rest (both shuffled)."""
    from learner_model.test_runs import progress_check_order
    body.student_id = resolve_student_id(request, body.student_id)
    if any((not isinstance(c.get('id'), str) for c in body.concepts)):
        raise HTTPException(status_code=422, detail='Every concept needs an id')
    return {'concepts': progress_check_order(body.student_id, body.concepts)}

@app.post('/test/runs/start')
def test_run_start(body: TestRunStartBody, request: Request):
    from learner_model.test_runs import start_run
    body.student_id = resolve_student_id(request, body.student_id)
    try:
        session_id = session_policy.get_or_create_session(body.student_id, get_db().all_mastery(body.student_id))
        row = start_run(body.student_id, body.ka_id, body.test_type, session_id, body.retake_of, body.run_id, body.source_learning_session_id)
        if body.source_learning_session_id:
            from learner_model.v6_learning import link_assessment_run
            link_assessment_run(body.student_id, body.source_learning_session_id, row['run_id'])
        return row
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

@app.post('/test/runs/{run_id}/complete')
def test_run_complete(run_id: str, body: TestRunCompleteBody, request: Request):
    from learner_model.test_runs import complete_run
    body.student_id = resolve_student_id(request, body.student_id)
    try:
        row = complete_run(body.student_id, run_id)
        if row.get('source_learning_session_id'):
            from learner_model.v6_learning import complete_session_assessment
            complete_session_assessment(body.student_id, row['source_learning_session_id'], run_id)
        return row
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

@app.post('/test/runs/{run_id}/preparation-failed')
def test_run_preparation_failed(run_id: str, body: TestRunFailureBody, request: Request):
    from learner_model.test_runs import fail_preparation
    body.student_id = resolve_student_id(request, body.student_id)
    try:
        return fail_preparation(body.student_id, run_id, body.reason)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

@app.get('/students/{student_id}/test-runs')
def student_test_runs(student_id: str, request: Request):
    from learner_model.test_runs import list_runs
    enforce_path_student_id(request, student_id)
    return {'runs': list_runs(student_id)}

@app.get('/students/{student_id}/test-runs/{run_id}')
def student_test_run(student_id: str, run_id: str, request: Request):
    from learner_model.test_runs import get_run
    enforce_path_student_id(request, student_id)
    row = get_run(student_id, run_id)
    if not row:
        raise HTTPException(status_code=404, detail='Test run not found')
    return row

@app.post('/test/start')
def test_start(body: TestStartBody, request: Request):
    """Phase 5g: draw a stored, separately authored MCQ for this concept.
    Return opaque attempt id and public options; keep the answer key on
    the server. /test/answer grades selection exactly and logs the result.
    """
    body.student_id = resolve_student_id(request, body.student_id)
    if engine is None:
        raise HTTPException(status_code=503, detail='engine not initialized')
    from learner_model.test_bank import start_item
    try:
        return start_item(body.student_id, body.ka_id, body.concept_id, engine, body.run_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

class TestAnswerBody(BaseModel):
    student_id: str
    attempt_id: str
    selected_option: str | None = None
    unsure: bool = False

@app.post('/test/answer')
def test_answer(body: TestAnswerBody, request: Request):
    from learner_model.test_bank import answer_item
    body.student_id = resolve_student_id(request, body.student_id)
    try:
        return answer_item(body.student_id, body.attempt_id, body.selected_option, body.unsure)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail='Test attempt not found for this student') from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

class FlashcardReviewBody(BaseModel):
    student_id: str
    concept_id: str
    rating: str

@app.post('/flashcards/review')
def flashcards_review(body: FlashcardReviewBody, request: Request):
    """PHASE 5f - log a self-rated flashcard review and schedule its next
    due date. Deliberately separate from /tutor/answer: this is the
    student's own impression of recall, not a graded answer, so it never
    touches BKT/mastery - see learner_model.flashcards' docstring."""
    body.student_id = resolve_student_id(request, body.student_id)
    try:
        due_at = flashcards.record_review(body.student_id, body.concept_id, body.rating)
        return {'due_at': due_at}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

@app.get('/flashcards/due')
def flashcards_due(request: Request, student_id: str=Query(..., min_length=1), ka_id: str=Query('KA05')):
    """PHASE 5f - this student's due flashcards for a KA: never-reviewed
    concepts first, then earliest-due. Used by student5's Home mode card
    ("N cards due") and FlashcardsView's own queue."""
    from learner_model.policy import get_ka_concept_ids
    student_id = resolve_student_id(request, student_id)
    try:
        candidates = get_ka_concept_ids(ka_id)
        due = flashcards.due_concepts(student_id, candidates)
        return {'concepts': due, 'count': len(due)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

class SessionStartBody(BaseModel):
    student_id: str

@app.post('/sessions/start')
def sessions_start(body: SessionStartBody, request: Request):
    """PHASE 5e - explicit session boundary: call right after the student
    enters the app (login/re-entry). Always closes any currently-open
    session and starts a fresh one, even if they weren't idle - see
    learner_model.sessions.start_new_session()'s docstring for why login is
    treated differently from the implicit idle-timeout rollover."""
    body.student_id = resolve_student_id(request, body.student_id)
    try:
        mastery_snapshot = get_db().all_mastery(body.student_id)
        session_id = session_policy.start_new_session(body.student_id, mastery_snapshot)
        return {'session_id': session_id}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

@app.get('/students/{student_id}/sessions')
def student_sessions(student_id: str, request: Request):
    """PHASE 5e - admin Sessions view (also used by student6's own
    HistoryView - see enforce_path_student_id): every session for this
    student, most recent first, with a duration_minutes convenience field
    computed here (ended_at - started_at, or now - started_at while still
    open)."""
    import time as _time
    enforce_path_student_id(request, student_id)
    try:
        from learner_model.history import visible_sessions
        rows = visible_sessions(get_db(), student_id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    from learner_model.sessions import _parse_ts
    now_epoch = _time.time()
    for r in rows:
        start_epoch = _parse_ts(r['started_at'])
        end_epoch = _parse_ts(r['ended_at']) if r.get('ended_at') else now_epoch
        r['duration_minutes'] = round((end_epoch - start_epoch) / 60, 1)
    return {'sessions': rows}

@app.get('/admin/students/{student_id}/sessions')
def admin_student_sessions(student_id: str):
    """Admin-only counterpart of the student's own history endpoint."""
    import time as _time
    from learner_model.sessions import _parse_ts
    try:
        rows = get_db().list_sessions(student_id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    now_epoch = _time.time()
    for row in rows:
        start_epoch = _parse_ts(row['started_at'])
        end_epoch = _parse_ts(row['ended_at']) if row.get('ended_at') else now_epoch
        row['duration_minutes'] = round((end_epoch - start_epoch) / 60, 1)
    return {'sessions': rows}

@app.get('/students/{student_id}/sessions/{session_id}')
def student_session_transcript(student_id: str, session_id: str, request: Request):
    from learner_model.history import session_transcript
    enforce_path_student_id(request, student_id)
    result = session_transcript(get_db(), student_id, session_id)
    if result is None:
        raise HTTPException(status_code=404, detail='Session not found for this student')
    return result

@app.get('/admin/metrics')
def admin_metrics():
    """Reads the agent_eval table (Phase 4b) - most recent run per agent."""
    try:
        from eval.eval_db import get_eval_db
        return {'rows': get_eval_db().latest_run_rows()}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

@app.get('/admin/asset-eval/status')
def admin_asset_eval_status():
    from eval.asset_eval import status
    return status()

@app.get('/admin/asset-eval/queue')
def admin_asset_eval_queue(stage: str=Query('calibration', pattern='^(calibration|validation)$'), limit: int=Query(100, ge=1, le=200)):
    from eval.asset_eval import review_queue
    return {'stage': stage, 'items': review_queue(stage, limit)}

@app.post('/admin/asset-eval/review')
def admin_asset_eval_review(body: AssetHumanReviewBody):
    from eval.asset_eval import status, submit_human
    try:
        submit_human(body.asset_id, body.reviewer_id, body.review_stage, {'correctness': body.correctness, 'groundedness': body.groundedness, 'pedagogy': body.pedagogy}, body.decision, body.note)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return status()

def _cost_ledger_rows() -> list[dict]:
    """Use PostgreSQL in deployment and the historical CSV in local dev."""
    from learner_model.research_log import is_durable_backend_configured, query_records
    if is_durable_backend_configured():
        return list(reversed(query_records('cost_ledger', limit=100000)))
    import csv as _csv
    csv_path = REPO_ROOT / 'data' / 'cost_ledger.csv'
    if not csv_path.exists():
        return []
    with csv_path.open(encoding='utf-8') as handle:
        return list(_csv.DictReader(handle))

@app.get('/admin/agent-activity')
def admin_agent_activity(limit: int=Query(100, ge=1, le=1000)):
    """Recent Tutoring-category agent calls (TutorAgent + AssessmentAgent)
    from data/cost_ledger.csv: latency, cost, error counts. Scoped to
    category=="Tutoring" - that's the adaptive-loop agents this dashboard
    is about, not every LLM call this project has ever made (extraction,
    review pre-labeling, eval harnesses, etc. all log to the same CSV under
    different categories)."""
    rows = [row for row in _cost_ledger_rows() if row.get('category') == 'Tutoring']
    recent = list(reversed(rows))[:limit]
    n_errors = sum((1 for r in rows if r.get('error')))
    costs = [float(r['cost_usd']) for r in rows if r.get('cost_usd')]
    latencies = [float(r['latency_ms']) for r in rows if r.get('latency_ms')]
    summary = {'n_calls': len(rows), 'n_errors': n_errors, 'total_cost_usd': round(sum(costs), 4), 'avg_latency_ms': round(sum(latencies) / len(latencies), 1) if latencies else None}
    return {'recent': recent, 'summary': summary}

@app.get('/admin/overview')
def admin_overview():
    """PHASE 5c - admin dashboard v2 summary cards + chart data. Computed
    from the same sources the other admin tabs already read (student
    store, cost_ledger.csv) - nothing new is logged here, this only
    aggregates what already exists."""
    from collections import defaultdict
    try:
        db = get_db()
        students = db.list_students()
        all_rows = _cost_ledger_rows()
        total_cost_usd = sum((float(r['cost_usd']) for r in all_rows if r.get('cost_usd')))
        tutoring_rows = [r for r in all_rows if r.get('category') == 'Tutoring']
        tutoring_cost_usd = sum((float(r['cost_usd']) for r in tutoring_rows if r.get('cost_usd')))
        n_turns = sum((1 for r in tutoring_rows if r.get('step') == 'tutor_agent'))
        avg_cost_per_turn = round(tutoring_cost_usd / n_turns, 5) if n_turns else None
        latencies = [float(r['latency_ms']) for r in tutoring_rows if r.get('latency_ms')]
        avg_latency_ms = round(sum(latencies) / len(latencies), 1) if latencies else None
        cost_by_day: dict[str, float] = defaultdict(float)
        for r in all_rows:
            if r.get('cost_usd') and r.get('timestamp'):
                cost_by_day[r['timestamp'][:10]] += float(r['cost_usd'])
        cost_over_time = [{'date': d, 'cost': round(c, 4)} for d, c in sorted(cost_by_day.items())]
        step_stats: dict[str, dict] = defaultdict(lambda: {'cost': [], 'latency': []})
        for r in tutoring_rows:
            step = r.get('step') or 'unknown'
            if r.get('cost_usd'):
                step_stats[step]['cost'].append(float(r['cost_usd']))
            if r.get('latency_ms'):
                step_stats[step]['latency'].append(float(r['latency_ms']))
        per_agent_step = [{'step': step, 'avg_cost_usd': round(sum(v['cost']) / len(v['cost']), 5) if v['cost'] else None, 'avg_latency_ms': round(sum(v['latency']) / len(v['latency']), 1) if v['latency'] else None, 'n': max(len(v['cost']), len(v['latency']))} for step, v in step_stats.items()]
        students_by_progress = []
        for s in students:
            mastery = db.all_mastery(s['student_id'])
            mastered = sum((1 for p in mastery.values() if p >= MASTERY_THRESHOLD))
            students_by_progress.append({'student_id': s['student_id'], 'mastered': mastered, 'attempted': len(mastery)})
        students_by_progress.sort(key=lambda r: -r['mastered'])
        return {'n_students': len(students), 'total_cost_usd': round(total_cost_usd, 4), 'avg_cost_per_turn_usd': avg_cost_per_turn, 'n_turns': n_turns, 'avg_latency_ms': avg_latency_ms, 'cost_over_time': cost_over_time, 'per_agent_step': per_agent_step, 'students_by_progress': students_by_progress}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
