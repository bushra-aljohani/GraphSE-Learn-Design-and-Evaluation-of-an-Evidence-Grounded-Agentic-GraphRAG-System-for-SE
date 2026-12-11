const API_BASE = import.meta.env.DEV ? "/api" : "";

export class AdminApiError extends Error {
  constructor(status, detail, path) { super(detail); this.status = status; this.path = path; }
}

function readCookie(name) {
  const match = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
  return match ? decodeURIComponent(match[1]) : null;
}

async function parse(res, path) {
  const text = await res.text(); let data;
  try { data = text ? JSON.parse(text) : {}; } catch { data = { detail: text || res.statusText }; }
  if (!res.ok) throw new AdminApiError(res.status, data.detail || `Request failed (${res.status})`, path);
  return data;
}

async function req(path) {
  const res = await fetch(`${API_BASE}${path}`);
  return parse(res, path);
}

export const fetchAdminAuthConfig = () => req("/admin/auth/config");
export const fetchAdminWhoAmI = () => req("/admin/auth/whoami");

export const fetchQueueSummary = () => req("/admin/review/queues");
export const fetchNext = (tier, reviewerId) => req(`/admin/review/next?tier=${tier}&reviewer_id=${encodeURIComponent(reviewerId)}`);
export const fetchBatch = (tier, reviewerId) => req(`/admin/review/batch?tier=${tier}&reviewer_id=${encodeURIComponent(reviewerId)}`);
export const fetchMetrics = () => req("/admin/review/metrics");

// PHASE 5a - admin dashboard
export const fetchStudents = () => req("/admin/students");
export const fetchStudentDetail = (studentId) => req(`/admin/students/${encodeURIComponent(studentId)}`);
export const fetchAgentActivity = (limit = 100) => req(`/admin/agent-activity?limit=${limit}`);
export const fetchEvalMetrics = () => req("/admin/metrics");

// PHASE 5c - admin dashboard v2
export const fetchConcepts = (kaId) => req(`/admin/concepts?ka_id=${encodeURIComponent(kaId)}`);
export const fetchOverview = () => req("/admin/overview");
export const fetchAssessmentItems = () => req("/admin/assessment-items");
export const fetchAssetEvalStatus = () => req("/admin/asset-eval/status");
export const fetchAssetEvalQueue = (stage="calibration") => req(`/admin/asset-eval/queue?stage=${encodeURIComponent(stage)}&limit=100`);

async function postJson(path, body) {
  const csrf = readCookie("gs_csrf");
  const res=await fetch(`${API_BASE}${path}`,{method:"POST",headers:{"Content-Type":"application/json",...(csrf?{"X-CSRF-Token":csrf}:{})},body:JSON.stringify(body)});
  return parse(res,path);
}
export const loginAdminWithGoogle = (idToken) => postJson("/admin/auth/google-login", {id_token:idToken});
export const loginAdminWithCode = (code) => postJson("/admin/auth/code-login", {code});
export const logoutAdmin = () => postJson("/admin/auth/logout", {});
export const issueStudyCode = (body={}) => postJson("/admin/study-codes/issue", body);
// Class QR access (step 2)
export const fetchClassSessions = () => req("/admin/class-sessions");
export const openClassSession = (body) => postJson("/admin/class-sessions", body);
export const closeClassSession = (token) => postJson(`/admin/class-sessions/${encodeURIComponent(token)}/close`, {});
// Optional recovery name (step 2b; COLLECT_NAMES)
export const searchRecoveryNames = (q) => req(`/admin/recovery/search?q=${encodeURIComponent(q)}`);
export const reissueRecoveryCode = (studentId) => postJson("/admin/recovery/reissue", {student_id:studentId});
// Post-test window (step 5): the admin opens/closes the parallel post-test
export const fetchPosttestWindow = () => req("/admin/assessments/posttest");
export const setPosttestWindow = (action) => postJson(`/admin/assessments/posttest/${action}`, {});
export const classSessionQrUrl = (token, scale=12) => `${API_BASE}/admin/class-sessions/${encodeURIComponent(token)}/qr.png?scale=${scale}`;
export const setParticipantLabel = (studentId, studyLabel) => postJson(`/admin/students/${encodeURIComponent(studentId)}/label`, {study_label:studyLabel});
export const submitAssessmentReview = (body) => postJson("/admin/assessment-items/review",body);
export const submitAssessmentAdjudication = (body) => postJson("/admin/assessment-items/adjudicate",body);
export const generateAssessmentCandidate = (kaId) => postJson("/admin/assessment-items/generate",{ka_id:kaId});
export const activateAssessmentForm = () => postJson("/admin/assessment-items/activate-form",{});
export const submitAssetReview = (body) => postJson("/admin/asset-eval/review",body);
export const reviewMisconception = (recordId,body) => postJson(`/admin/misconceptions/${encodeURIComponent(recordId)}/review`,body);

// PHASE 5e - sessions (research data model)
export const fetchStudentSessions = (studentId) => req(`/admin/students/${encodeURIComponent(studentId)}/sessions`);

export async function submitVerdict({ reviewerId, itemId, verdict, note, edited }) {
  const csrf = readCookie("gs_csrf");
  const res = await fetch(`${API_BASE}/admin/review/submit`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(csrf ? { "X-CSRF-Token": csrf } : {}) },
    body: JSON.stringify({ reviewer_id: reviewerId, item_id: itemId, verdict, note: note || "", edited: edited || null }),
  });
  return parse(res,"/admin/review/submit");
}
