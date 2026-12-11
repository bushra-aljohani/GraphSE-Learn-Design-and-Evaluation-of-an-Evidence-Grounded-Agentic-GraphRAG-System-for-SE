import React, { useEffect, useMemo, useState } from "react";
import { fetchSessions, fetchTranscript } from "./api.js";
import { KA_DISPLAY } from "../student3/App.jsx";

export default function HistoryView({ studentId, conceptsByKa, onOpenConcept }) {
  const [sessions, setSessions] = useState(null);
  const [selected, setSelected] = useState(null);
  const [transcript, setTranscript] = useState(null);
  const [error, setError] = useState(null);
  const [retry, setRetry] = useState(0);
  const [mode, setMode] = useState("all");
  const concepts = useMemo(() => Object.fromEntries(Object.entries(conceptsByKa).flatMap(([ka, cs]) => cs.map((c) => [c.id, { ...c, ka }]))), [conceptsByKa]);
  useEffect(() => {
    let cancelled = false;
    setError(null);
    fetchSessions(studentId).then((r) => { if (!cancelled) setSessions(r.sessions); }).catch((e) => { if (!cancelled) setError(e); });
    return () => { cancelled = true; };
  }, [studentId, retry]);
  useEffect(() => {
    if (!selected) return;
    let cancelled = false;
    setTranscript(null);
    setError(null);
    fetchTranscript(studentId, selected).then((r) => { if (!cancelled) setTranscript(r); }).catch((e) => { if (!cancelled) setError(e); });
    return () => { cancelled = true; };
  }, [studentId, selected, retry]);
  return <section className="s5-history">
    <h2>{selected ? "Session transcript" : "Your history"}</h2>
    {error && <div role="alert" className="s5h-inline-error"><strong>We could not open this history.</strong><span>{error.status === 404 ? "The frontend and backend may be running different versions. Restart the backend, then retry." : error.message}</span><button className="s4-ghost" onClick={()=>setRetry(n=>n+1)}>Retry</button></div>}
    {selected ? <>
      <button className="s5-back-link" onClick={() => { setSelected(null); setError(null); }}>← All sessions</button>
      {!transcript && !error && <p role="status">Loading transcript…</p>}
      {transcript && <>
        <p className="s4-muted">{new Date(transcript.session.started_at).toLocaleString()} · Read-only</p>
        <div className="s5h-filter-row">{["all","learn","test","flashcards"].map(m=><button className={mode===m?"active":""} onClick={()=>setMode(m)} key={m}>{m}</button>)}</div>
        {transcript.events.length === 0 && <p>No saved conversation in this session yet.</p>}
        {transcript.events.filter(event=>mode==="all"||(event.mode==="qa"?"learn":event.mode)===mode).map((event) => <article className="s3-card" key={`${event.kind}-${event.id}`}>
          <h3>{event.concept_name || concepts[event.concept_id]?.name || event.concept_id}</h3>
          <p className="s4-muted">{new Date(event.ts).toLocaleTimeString()} · {event.kind === "followup" ? "Follow-up" : event.mode || "Learn"}</p>
          {event.shown && <p className="s5-transcript-text">{event.shown}</p>}
          <p><strong>{event.kind === "followup" ? "You asked" : "Question"}:</strong> {event.question}</p>
          <p className="s5-transcript-text"><strong>{event.kind === "followup" ? "Tutor" : "Your answer"}:</strong> {event.answer || "(No answer)"}</p>
          {event.kind === "interaction" && <p><strong>Feedback:</strong> {event.feedback || "Detailed feedback was not saved for this older turn."}{event.grading_label && <span className="s5-result-label"> ({event.grading_label})</span>}</p>}
          {concepts[event.concept_id] && <button className="s5h-record-link" onClick={()=>onOpenConcept(concepts[event.concept_id].ka,concepts[event.concept_id])}>Study this concept →</button>}
        </article>)}
        {(transcript.study_events||[]).filter(event=>mode==="all"||event.mode===mode).length>0&&<><h3>Detailed activity</h3><p className="s4-muted">Includes content presented before an answer, card actions, and technical events.</p>{(transcript.study_events||[]).filter(event=>mode==="all"||event.mode===mode).map(event=><details className="s3-card" key={event.event_id}><summary><strong>{event.payload?.concept_name||concepts[event.concept_id]?.name||event.event_type.replaceAll('_',' ')}</strong> · {event.mode} · {new Date(event.ts).toLocaleString()}</summary><pre className="s5h-event-payload">{JSON.stringify(event.payload,null,2)}</pre></details>)}</>}
      </>}
    </> : <>
      {!sessions && !error && <p role="status">Loading sessions…</p>}
      {sessions?.length === 0 && <p>Your study sessions will appear here after you start learning.</p>}
      {sessions?.map((session) => {
        const ids = session.concepts_covered || [];
        const topics = [...new Set(ids.map((id) => KA_DISPLAY[concepts[id]?.ka]).filter(Boolean))];
        return <button className="s3-card s5-session-card" key={session.session_id} onClick={() => setSelected(session.session_id)}>
          <strong>{new Date(session.started_at).toLocaleString()}</strong>
          <span>{topics.join(" · ") || "No topic recorded yet"}</span>
          <span className="s4-muted">{ids.length} concepts covered{session.ended_at ? "" : " · Open session"}</span>
          <span>{ids.map((id) => concepts[id]?.name || id).join(", ") || "No saved turns yet"}</span>
          <span className="s5-mode-cta">Open transcript →</span>
        </button>;
      })}
    </>}
  </section>;
}
