// PHASE 5f - reuses student3/4's fetch functions as-is (same backend
// contract - createStudent, tutorStart, tutorAnswer, fetchFollowup,
// fetchPreview, startSession, etc.) and adds the calls unique to student5's
// three dedicated surfaces: the "Explain this" bridge, Test-mode item
// draws, and flashcard self-rating/due lookups.
export * from "../student4/api.js";

const API_BASE = "/api";

function csrfHeader(){const match=document.cookie.match(/(?:^|; )gs_csrf=([^;]*)/);return match?{"X-CSRF-Token":decodeURIComponent(match[1])}:{};}

export class ApiError extends Error {
  constructor(status, detail, path) { super(detail); this.status = status; this.path = path; }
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
export const fetchCapabilities = () => get("/v5/capabilities");
export const fetchEntryAssessmentStatus = (studentId) => get(`/assessments/entry/status?student_id=${encodeURIComponent(studentId)}`);
export const startAssessment = (studentId, kind="entry_pretest") => post("/assessments/start", {student_id:studentId,kind});
export const submitAssessment = (studentId, instanceId, answers) => post("/assessments/submit", {student_id:studentId,instance_id:instanceId,answers});
export const fetchConceptHistory = (studentId, conceptId, mode) => get(`/v5/students/${encodeURIComponent(studentId)}/concepts/${encodeURIComponent(conceptId)}/history?mode=${encodeURIComponent(mode)}`);

async function post(path, body) {
  const res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...csrfHeader() },
    body: JSON.stringify(body),
  });
  return parse(res, path);
}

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
