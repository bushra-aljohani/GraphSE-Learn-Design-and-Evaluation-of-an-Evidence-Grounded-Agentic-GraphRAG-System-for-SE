// PHASE 5f - reuses student3/4's fetch functions as-is (same backend
// contract - createStudent, tutorStart, tutorAnswer, fetchFollowup,
// fetchPreview, startSession, etc.) and adds the calls unique to student5's
// three dedicated surfaces: the "Explain this" bridge, Test-mode item
// draws, and flashcard self-rating/due lookups.
export * from "../student4/api.js";

// Vite supplies /api as a development proxy. In the built Render image the
// frontend and FastAPI share one origin and routes live at the origin root.
const API_BASE = import.meta.env.DEV ? "/api" : "";

export class ApiError extends Error {
  constructor(status, detail, path) {
    super(detail && typeof detail === "object" ? (detail.message || JSON.stringify(detail)) : detail);
    this.status = status; this.path = path; this.detail = detail;
  }
}
async function parse(res, path) {
  const text = await res.text(); let data;
  try { data = text ? JSON.parse(text) : {}; } catch { data = { detail: text || res.statusText }; }
  if (!res.ok) throw new ApiError(res.status, data.detail || `Request failed (${res.status})`, path);
  return data;
}
async function get(path) {
  const res = await fetch(`${API_BASE}${path}`);
  return parse(res, path);
}
export const fetchSessions = (studentId) => get(`/students/${encodeURIComponent(studentId)}/sessions`);
export const fetchTranscript = (studentId, sessionId) => get(`/students/${encodeURIComponent(studentId)}/sessions/${encodeURIComponent(sessionId)}`);
export const fetchCapabilities = () => get("/v6/capabilities");
export const startV6LearningSession = (studentId, sessionId) => post("/v6/learning-sessions/start", {student_id:studentId,session_id:sessionId});
export const recordV6Turn = (sessionId, body) => post(`/v6/learning-sessions/${encodeURIComponent(sessionId)}/turns`, body);
export const finishV6LearningSession = (sessionId, studentId) => post(`/v6/learning-sessions/${encodeURIComponent(sessionId)}/finish`, {student_id:studentId});
export const fetchV6SessionSatisfaction = (sessionId, studentId) => get(`/v6/learning-sessions/${encodeURIComponent(sessionId)}/satisfaction?student_id=${encodeURIComponent(studentId)}`);
export const saveV6SessionSatisfaction = (sessionId, body) => post(`/v6/learning-sessions/${encodeURIComponent(sessionId)}/satisfaction`, {event_id:crypto.randomUUID(),...body});
export const fetchV6Recommendations = (studentId) => get(`/v6/students/${encodeURIComponent(studentId)}/recommendations`);
export const askV6Tutor = (body) => post("/v6/chat", body);
export const fetchV6Conversation = (sessionId, studentId, conceptId) => get(`/v6/learning-sessions/${encodeURIComponent(sessionId)}/concepts/${encodeURIComponent(conceptId)}/conversation?student_id=${encodeURIComponent(studentId)}`);
export const fetchEntryAssessmentStatus = (studentId) => get(`/assessments/entry/status?student_id=${encodeURIComponent(studentId)}`);
export const fetchPosttestStatus = (studentId) => get(`/assessments/posttest/status?student_id=${encodeURIComponent(studentId)}`);
export const startAssessment = (studentId, kind="entry_pretest") => post("/assessments/start", {student_id:studentId,kind});
export const submitAssessment = (studentId, instanceId, answers) => post("/assessments/submit", {student_id:studentId,instance_id:instanceId,answers});
export const fetchConceptHistory = (studentId, conceptId, mode) => get(`/v5/students/${encodeURIComponent(studentId)}/concepts/${encodeURIComponent(conceptId)}/history?mode=${encodeURIComponent(mode)}`);
export const fetchStructuredConcepts = (kaId) => get(`/concepts/structured?ka_id=${encodeURIComponent(kaId)}`);

function readCookie(name) {
  const match = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
  return match ? decodeURIComponent(match[1]) : null;
}

async function post(path, body) {
  const csrf = readCookie("gs_csrf");
  const res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(csrf ? { "X-CSRF-Token": csrf } : {}) },
    body: JSON.stringify(body),
  });
  return parse(res, path);
}

// Study-code login (student6 only - see docs/deployment/access-model.md).
// Sets the session cookie server-side; the returned student_id is what the
// caller uses from then on - the browser never picks its own id anymore.
export const loginWithStudyCode = (code) => post("/auth/login", { code });
// Class QR access (step 2): "who am I" restores a remembered device; join issues one code per scan.
export const whoAmI = () => get("/auth/me");
export const joinClassSession = (s) => post("/auth/join", { s });
// Optional recovery name (step 2b; shown only when the server's COLLECT_NAMES flag is on).
export const fetchAuthFeatures = () => get("/auth/features");
export const fetchRecoveryName = () => get("/auth/recovery-name");
export async function saveRecoveryName(name) {
  const csrf = readCookie("gs_csrf");
  const res = await fetch(`${API_BASE}/auth/recovery-name`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...(csrf ? { "X-CSRF-Token": csrf } : {}) },
    body: JSON.stringify({ name }),
  });
  return parse(res, "/auth/recovery-name");
}
export const logoutStudent = () => post("/auth/logout", {});

export const saveStudyEvent = ({ event_id=crypto.randomUUID(), ...body }) => post("/v5/events", { event_id, ...body });
export const tutorStart = (studentId, kaId, justAnsweredConceptId, justAnsweredCorrect, conceptId=null) => post("/tutor/start", {
  student_id:studentId, ka_id:kaId, just_answered_concept_id:justAnsweredConceptId??null,
  just_answered_correct:justAnsweredCorrect??null, concept_id:conceptId,
});

export const fetchExplain = ({ student_id, ka_id, concept_id, concept_name }) =>
  post("/tutor/explain", { student_id, ka_id, concept_id, concept_name });

export const testStart = ({ student_id, ka_id, concept_id, concept_name, run_id }) =>
  post("/test/start", { student_id, ka_id, concept_id, concept_name, run_id });

export const testAnswer = (body) => post("/test/answer", body);
export const startTestRun = (body) => post("/test/runs/start", body);
// Progress check: studied concepts first, then the rest of the course or unit (server-side order).
export const orderTestConcepts = (studentId, concepts) => post("/test/concept-order", { student_id: studentId, concepts })
  .then((r) => r.concepts);
export const completeTestRun = (runId, studentId) => post(`/test/runs/${encodeURIComponent(runId)}/complete`, { student_id: studentId });
export const failTestRunPreparation = (runId, studentId, reason) => post(`/test/runs/${encodeURIComponent(runId)}/preparation-failed`, { student_id: studentId, reason });
export const fetchTestRuns = (studentId) => get(`/students/${encodeURIComponent(studentId)}/test-runs`);

export const flashcardsReview = ({ student_id, concept_id, rating }) =>
  post("/flashcards/review", { student_id, concept_id, rating });

export async function flashcardsDue(studentId, kaId) {
  const res = await fetch(`${API_BASE}/flashcards/due?student_id=${encodeURIComponent(studentId)}&ka_id=${encodeURIComponent(kaId)}`);
  if (!res.ok) throw new Error(`API error ${res.status}: ${await res.text().catch(() => res.statusText)}`);
  return res.json();
}
