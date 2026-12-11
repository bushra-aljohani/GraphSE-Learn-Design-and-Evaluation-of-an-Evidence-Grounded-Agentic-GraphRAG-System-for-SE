// PHASE 5c - reuses v1/v2's fetch functions as-is (same backend contract,
// see web/src/student/api.js - untouched) and adds the two new v3-only
// calls (preview, and "unsure" rides along inside tutorAnswer's payload
// object, no new function needed there).
export * from "../student/api.js";

const API_BASE = import.meta.env.DEV ? "/api" : "";

function csrfHeader(){const match=document.cookie.match(/(?:^|; )gs_csrf=([^;]*)/);return match?{"X-CSRF-Token":decodeURIComponent(match[1])}:{};}

export async function fetchPreview(studentId, kaId) {
  const res = await fetch(`${API_BASE}/tutor/preview?student_id=${encodeURIComponent(studentId)}&ka_id=${encodeURIComponent(kaId)}`);
  if (!res.ok) throw new Error(`API error ${res.status}: ${await res.text().catch(() => res.statusText)}`);
  return res.json();
}

export async function fetchFollowup({ student_id, concept_id, concept_name, citations, question }) {
  const res = await fetch(`${API_BASE}/tutor/followup`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...csrfHeader() },
    body: JSON.stringify({ student_id, concept_id, concept_name, citations, question }),
  });
  if (!res.ok) throw new Error(`API error ${res.status}: ${await res.text().catch(() => res.statusText)}`);
  return res.json();
}
