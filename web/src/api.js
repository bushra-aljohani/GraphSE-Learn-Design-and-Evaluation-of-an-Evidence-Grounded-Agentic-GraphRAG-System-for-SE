const API_BASE = "/api";

export async function fetchTrace(query, studentId) {
  const params = new URLSearchParams({ q: query });
  if (studentId) params.set("student_id", studentId);
  const res = await fetch(`${API_BASE}/retrieve?${params.toString()}`);
  if (!res.ok) {
    const detail = await res.text().catch(() => res.statusText);
    throw new Error(`API error ${res.status}: ${detail}`);
  }
  return res.json();
}
