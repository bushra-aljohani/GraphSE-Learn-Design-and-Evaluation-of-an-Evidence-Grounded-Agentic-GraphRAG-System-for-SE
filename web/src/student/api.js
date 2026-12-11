const API_BASE = import.meta.env.DEV ? "/api" : "";

function csrfHeaders() {
  const match=document.cookie.match(/(?:^|; )gs_csrf=([^;]*)/);
  return match?{"X-CSRF-Token":decodeURIComponent(match[1])}:{};
}

async function req(path, opts) {
  const request=opts&&opts.method&&opts.method!=="GET"?{...opts,headers:{...(opts.headers||{}),...csrfHeaders()}}:opts;
  const res = await fetch(`${API_BASE}${path}`, request);
  if (!res.ok) throw new Error(`API error ${res.status}: ${await res.text().catch(() => res.statusText)}`);
  return res.json();
}

export const fetchHealth = () => req("/health");
export const fetchConcepts = (kaId) => req(`/concepts?ka_id=${encodeURIComponent(kaId)}`);
export const fetchStudent = (studentId) => req(`/students/${encodeURIComponent(studentId)}`);

export const createStudent = (studentId) =>
  req("/students", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ student_id: studentId }),
  });

export const tutorStart = (studentId, kaId, justAnsweredConceptId, justAnsweredCorrect) =>
  req("/tutor/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      student_id: studentId, ka_id: kaId,
      just_answered_concept_id: justAnsweredConceptId ?? null,
      just_answered_correct: justAnsweredCorrect ?? null,
    }),
  });

export const tutorAnswer = (payload) =>
  req("/tutor/answer", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
