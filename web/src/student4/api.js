// PHASE 5e - student4 reuses the exact same backend contract as v3 (same
// /tutor/start, /tutor/answer with a `mode` field, /tutor/followup,
// /tutor/preview) - only the presentation changes (full-page chat +
// flashcard toggle), see web/src/student4/ChatView.jsx.
export * from "../student3/api.js";

const API_BASE = import.meta.env.DEV ? "/api" : "";

function csrfHeader(){const match=document.cookie.match(/(?:^|; )gs_csrf=([^;]*)/);return match?{"X-CSRF-Token":decodeURIComponent(match[1])}:{};}

export async function startSession(studentId) {
  const res = await fetch(`${API_BASE}/sessions/start`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...csrfHeader() },
    body: JSON.stringify({ student_id: studentId }),
  });
  if (!res.ok) throw new Error(`API error ${res.status}: ${await res.text().catch(() => res.statusText)}`);
  return res.json();
}
