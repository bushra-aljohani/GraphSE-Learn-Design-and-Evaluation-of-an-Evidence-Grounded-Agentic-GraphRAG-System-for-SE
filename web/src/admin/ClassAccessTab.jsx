import React, { useCallback, useEffect, useState } from "react";
import { classSessionQrUrl, closeClassSession, fetchAdminAuthConfig, fetchClassSessions, openClassSession,
  fetchPosttestWindow, reissueRecoveryCode, searchRecoveryNames, setPosttestWindow } from "./api.js";

// Class QR access (ECD deployment step 2). The admin opens a class session (cohort label, class
// size, test flag); one QR on the projector issues one personal study code per scan, up to
// 1.5 x the class size. Sessions close automatically after 2 hours or when closed here; existing
// participants can always still sign in with their code.
const STATUS_LABEL = { open: "Open", full: "Full (cap reached)", closed: "Closed", expired: "Ended (2 h)" };

function fmt(ts) {
  if (!ts) return "—";
  const d = new Date(ts);
  return Number.isNaN(d.getTime()) ? ts : d.toLocaleString();
}

export default function ClassAccessTab() {
  const [sessions, setSessions] = useState([]);
  const [form, setForm] = useState({ cohort_label: "", class_size: 30, is_test: false });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [projector, setProjector] = useState(null);

  const load = useCallback(() => fetchClassSessions().then(setSessions).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); const t = window.setInterval(load, 15000); return () => window.clearInterval(t); }, [load]);

  async function open(e) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const created = await openClassSession({ ...form, class_size: Number(form.class_size) });
      setForm({ ...form, cohort_label: "" });
      await load();
      setProjector(created);
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  }

  async function close(token) {
    if (!window.confirm("Close this class session? No new codes will be issued; students who already have a code can still sign in.")) return;
    try { await closeClassSession(token); await load(); if (projector?.session_token === token) setProjector(null); }
    catch (err) { setError(err.message); }
  }

  return <section className="admin-panel">
    <h1>Class access (QR)</h1>
    <p>One QR per class session. Each scan creates a new pseudonymous participant with a personal
      16-character study code, linked to the cohort. No names are stored.</p>
    {error && <div className="admin-error" role="alert">{error}</div>}

    <form className="admin-card" onSubmit={open} style={{ display: "grid", gap: "0.6rem", maxWidth: "32rem" }}>
      <h2>Open a class session</h2>
      <label>Cohort label (no names)
        <input value={form.cohort_label} maxLength={80} required placeholder="e.g. SE101-section-A"
          onChange={(e) => setForm({ ...form, cohort_label: e.target.value })} /></label>
      <label>Class size
        <input type="number" min={1} max={2000} value={form.class_size} required
          onChange={(e) => setForm({ ...form, class_size: e.target.value })} /></label>
      <small>Issuing cap: {Math.ceil(1.5 * Number(form.class_size || 0))} codes (1.5 × class size). Closes automatically after 2 hours.</small>
      <label><input type="checkbox" checked={form.is_test} onChange={(e) => setForm({ ...form, is_test: e.target.checked })} />
        {" "}Test session (accounts are excluded from analysis)</label>
      <button className="primary" disabled={busy || !form.cohort_label.trim()}>{busy ? "Opening…" : "Open session and show QR"}</button>
    </form>

    <h2>Sessions</h2>
    <table className="admin-table">
      <thead><tr><th>Cohort</th><th>Status</th><th>Codes issued</th><th>Closes</th><th>Test</th><th /></tr></thead>
      <tbody>{sessions.map((s) => <tr key={s.session_token}>
        <td>{s.cohort_label}</td>
        <td>{STATUS_LABEL[s.status] || s.status}</td>
        <td>{s.issued_count} / {s.issue_cap}</td>
        <td>{fmt(s.closed_at || s.closes_at)}</td>
        <td>{s.is_test ? "yes" : ""}</td>
        <td style={{ whiteSpace: "nowrap" }}>
          {(s.status === "open" || s.status === "full") && <>
            <button className="ghost" onClick={() => setProjector(s)}>Show QR</button>{" "}
            <a className="ghost" href={classSessionQrUrl(s.session_token, 20)} download>Download PNG</a>{" "}
            <button className="ghost" onClick={() => close(s.session_token)}>Close</button>
          </>}
        </td>
      </tr>)}
      {!sessions.length && <tr><td colSpan={6}>No class sessions yet.</td></tr>}</tbody>
    </table>

    <PosttestWindow />

    <AccountRecovery />

    {projector && <div role="dialog" aria-label="Class QR" onClick={() => setProjector(null)}
      style={{ position: "fixed", inset: 0, background: "#fff", color: "#111", zIndex: 1000, display: "flex",
               flexDirection: "column", alignItems: "center", justifyContent: "center", gap: "1rem", cursor: "zoom-out" }}>
      <h1 style={{ margin: 0, fontSize: "2.4rem" }}>Scan to join: {projector.cohort_label}</h1>
      <img src={classSessionQrUrl(projector.session_token, 16)} alt="Class QR code"
        style={{ width: "min(70vh, 80vw)", height: "min(70vh, 80vw)", imageRendering: "pixelated" }} />
      <p style={{ fontSize: "1.3rem", margin: 0 }}>Your phone will show a personal code: save or screenshot it.</p>
      <p style={{ margin: 0 }}>Closes {fmt(projector.closes_at)} · click anywhere to exit full screen</p>
    </div>}
  </section>;
}

// Optional recovery name (step 2b): find a participant by the name they chose to enter, then issue
// a new code (the old code and every signed-in device stop working). Hidden unless COLLECT_NAMES is on.
function AccountRecovery() {
  const [enabled, setEnabled] = useState(false);
  const [query, setQuery] = useState("");
  const [rows, setRows] = useState(null);
  const [issued, setIssued] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => { fetchAdminAuthConfig().then((c) => setEnabled(Boolean(c.collect_names))).catch(() => {}); }, []);
  if (!enabled) return null;

  async function search(e) {
    e.preventDefault(); setError(null); setIssued(null);
    try { setRows(await searchRecoveryNames(query)); } catch (err) { setError(err.message); }
  }
  async function reissue(row) {
    if (!window.confirm(`Issue a new code for "${row.name}"? Their old code and signed-in devices stop working.`)) return;
    try { setIssued(await reissueRecoveryCode(row.student_id)); } catch (err) { setError(err.message); }
  }
  return <section className="admin-card" style={{ marginTop: "1.5rem" }}>
    <h2>Account recovery (by name)</h2>
    <p>Only participants who chose to enter a recovery name can be found here.</p>
    <form onSubmit={search} style={{ display: "flex", gap: "0.5rem", maxWidth: "32rem" }}>
      <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="At least 2 characters" style={{ flex: 1 }} />
      <button className="primary" disabled={query.trim().length < 2}>Find</button>
    </form>
    {error && <div className="admin-error" role="alert">{error}</div>}
    {rows && <table className="admin-table" style={{ marginTop: "0.75rem" }}>
      <thead><tr><th>Name</th><th>Participant</th><th>Cohort</th><th /></tr></thead>
      <tbody>{rows.map((r) => <tr key={r.student_id}><td>{r.name}</td><td>{r.student_id}</td><td>{r.cohort_label || "—"}</td>
        <td><button className="ghost" onClick={() => reissue(r)}>Issue new code</button></td></tr>)}
      {!rows.length && <tr><td colSpan={4}>No match.</td></tr>}</tbody>
    </table>}
    {issued && <div className="admin-card" role="status" style={{ marginTop: "0.75rem" }}>
      New code for {issued.student_id}: <strong style={{ fontFamily: "monospace", fontSize: "1.2rem" }}>{issued.study_code}</strong>
      <br /><small>Shown once. Give it to the student privately; the old code no longer works.</small></div>}
  </section>;
}

// Post-test window (step 5): the parallel post-test is available to students only while open.
function PosttestWindow() {
  const [state, setState] = useState(null);
  const [error, setError] = useState(null);
  const load = useCallback(() => fetchPosttestWindow().then(setState).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);
  async function toggle(action) {
    if (action === "open" && !window.confirm("Open the post-test for all students now?")) return;
    setError(null);
    try { await setPosttestWindow(action); await load(); } catch (err) { setError(err.message); }
  }
  return <section className="admin-card" style={{ marginTop: "1.5rem" }}>
    <h2>Post-test</h2>
    {error && <div className="admin-error" role="alert">{error}</div>}
    {state && <p>{state.form_id ? `Form ${state.form_id} (${state.items} questions). ` : "No approved post-test form is active yet. "}
      Status: <strong>{state.open ? "open" : "closed"}</strong>{state.form_id ? ` · ${state.completed} completed` : ""}</p>}
    <button className="primary" disabled={!state?.form_id || state?.open} onClick={() => toggle("open")}>Open post-test</button>{" "}
    <button className="ghost" disabled={!state?.open} onClick={() => toggle("close")}>Close post-test</button>
  </section>;
}
