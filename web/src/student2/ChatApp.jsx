import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createStudent, fetchConcepts, fetchHealth, fetchStudent, tutorAnswer, tutorStart } from "../student/api.js";
import { AttemptedVsCorrectBar, ChartLegend, MasteryLineChart, ProgressRing } from "./charts.jsx";

const KAS = ["KA03", "KA04", "KA05"];
const THEME_KEY = "graphse-learn-student2-theme";

const ACTIVITY_STEPS = [
  { key: "retrieving", label: "Retrieving" },
  { key: "tutor_writing", label: "Tutor writing" },
  { key: "assessment_grading", label: "Assessment grading" },
  { key: "bkt_updating", label: "BKT updating" },
  { key: "picking_next", label: "Picking next" },
];

// Same documented approximation as v1 (web/src/student/StudentApp.jsx):
// /tutor/start and /tutor/answer are each ONE backend call (retrieve+tutor,
// and grade+bkt+pick-next respectively) - no SSE/streaming, so only the
// two phase boundaries are real; the sub-step cycling within each call is
// a readable approximation, not a fabricated trace.
function useActivityAnimation(stepKeys, running) {
  const [highlighted, setHighlighted] = useState(null);
  useEffect(() => {
    if (!running || stepKeys.length === 0) { setHighlighted(null); return; }
    let i = 0;
    setHighlighted(stepKeys[0]);
    const id = setInterval(() => {
      i = Math.min(i + 1, stepKeys.length - 1);
      setHighlighted(stepKeys[i]);
    }, 550);
    return () => clearInterval(id);
  }, [running, stepKeys]);
  return highlighted;
}

function useTheme() {
  const [theme, setTheme] = useState(() => {
    try { return localStorage.getItem(THEME_KEY) || "light"; } catch { return "light"; }
  });
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    try { localStorage.setItem(THEME_KEY, theme); } catch { /* ignore - per-viewer convenience only */ }
  }, [theme]);
  return [theme, setTheme];
}

// Plain-language feedback - NEVER a raw number, NEVER a concept id. The
// grading agent's `why` is already short/plain (see agents/assessment_agent.py's
// GRADE_SYSTEM_PROMPT), so it's safe to surface directly.
function feedbackLine(grading) {
  const why = (grading.why || "").trim();
  if (grading.label === "correct") return `Nice — that's right! ${why}`.trim();
  if (grading.label === "partial") return `You're partway there. ${why}`.trim();
  return `Not quite. ${why}`.trim();
}

let msgSeq = 0;
function nextId() { return ++msgSeq; }

export default function ChatApp() {
  const [theme, setTheme] = useTheme();
  const [studentId, setStudentId] = useState("");
  const [activeStudentId, setActiveStudentId] = useState(null);
  const [kaId, setKaId] = useState("KA05");
  const [threshold, setThreshold] = useState(0.6);

  const [messages, setMessages] = useState([]);
  const [pendingTurn, setPendingTurn] = useState(null); // fields needed for /tutor/answer
  const [phase, setPhase] = useState("idle"); // idle | lesson | feedback
  const [answerText, setAnswerText] = useState("");
  const [loadingStart, setLoadingStart] = useState(false);
  const [loadingAnswer, setLoadingAnswer] = useState(false);
  const [error, setError] = useState(null);
  const [activityOpen, setActivityOpen] = useState(false);

  const [concepts, setConcepts] = useState([]);
  const [studentDump, setStudentDump] = useState(null);
  const [showDashboard, setShowDashboard] = useState(false);

  const transcriptRef = useRef(null);

  const startKeys = useMemo(() => ["retrieving", "tutor_writing"], []);
  const answerKeys = useMemo(() => ["assessment_grading", "bkt_updating", "picking_next"], []);
  const startHighlight = useActivityAnimation(startKeys, loadingStart);
  const answerHighlight = useActivityAnimation(answerKeys, loadingAnswer);
  const highlighted = loadingStart ? startHighlight : loadingAnswer ? answerHighlight : null;

  useEffect(() => {
    fetchHealth().then((h) => setThreshold(h.mastery_threshold)).catch(() => {});
  }, []);

  useEffect(() => {
    if (transcriptRef.current) transcriptRef.current.scrollTop = transcriptRef.current.scrollHeight;
  }, [messages, loadingStart, loadingAnswer]);

  const refreshDashboard = useCallback((sid, ka) => {
    fetchConcepts(ka).then(setConcepts).catch(() => {});
    fetchStudent(sid).then(setStudentDump).catch(() => {});
  }, []);

  useEffect(() => {
    if (activeStudentId) refreshDashboard(activeStudentId, kaId);
  }, [activeStudentId, kaId, refreshDashboard]);

  async function handleEnter(e) {
    e.preventDefault();
    const sid = studentId.trim();
    if (!sid) return;
    setError(null);
    try {
      await createStudent(sid);
      setActiveStudentId(sid);
      setMessages([]);
      setPendingTurn(null);
      setPhase("idle");
    } catch (err) {
      setError(err.message);
    }
  }

  function randomId() {
    setStudentId("student-" + Math.random().toString(16).slice(2, 10));
  }

  async function beginTurn(justAnsweredConceptId, justAnsweredCorrect) {
    setError(null);
    setLoadingStart(true);
    try {
      const d = await tutorStart(activeStudentId, kaId, justAnsweredConceptId, justAnsweredCorrect);
      if (d.concept_id == null) {
        setMessages((m) => [...m, { id: nextId(), role: "tutor", kind: "note", text: d.next_pick?.reason || "Nothing eligible right now." }]);
        setPhase("idle");
        setPendingTurn(null);
        return;
      }
      setPendingTurn(d);
      setMessages((m) => [...m, { id: nextId(), role: "tutor", kind: "lesson", conceptName: d.concept_name, lesson: d.lesson, citations: d.citations, question: d.question }]);
      setPhase("lesson");
      setAnswerText("");
    } catch (err) {
      setError(err.message);
    } finally {
      setLoadingStart(false);
    }
  }

  async function submitAnswer(e) {
    e.preventDefault();
    if (!pendingTurn) return;
    const text = answerText.trim();
    setMessages((m) => [...m, { id: nextId(), role: "student", kind: "answer", text: text || "(no answer)" }]);
    setAnswerText("");
    setLoadingAnswer(true);
    setError(null);
    try {
      const r = await tutorAnswer({
        student_id: activeStudentId, ka_id: kaId,
        concept_id: pendingTurn.concept_id, concept_name: pendingTurn.concept_name,
        citations: pendingTurn.citations, lesson: pendingTurn.lesson, question: pendingTurn.question,
        mastery_before_turn: pendingTurn.mastery_before_turn, answer_text: text,
      });
      setMessages((m) => [
        ...m,
        {
          id: nextId(), role: "tutor", kind: "feedback", grading: r.grading,
          recap: r.grading.label !== "correct" ? pendingTurn.lesson.explanation : null,
        },
      ]);
      setPhase("feedback");
      setPendingTurn((pt) => ({ ...pt, _justAnsweredCorrect: r.grading.correct }));
      refreshDashboard(activeStudentId, kaId);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoadingAnswer(false);
    }
  }

  function handleNext() {
    const justConceptId = pendingTurn?.concept_id ?? null;
    const justCorrect = pendingTurn?._justAnsweredCorrect ?? null;
    beginTurn(justConceptId, justCorrect);
  }

  const conceptNameById = useMemo(() => {
    const m = {};
    concepts.forEach((c) => { m[c.id] = c.name; });
    return m;
  }, [concepts]);

  if (!activeStudentId) {
    return (
      <div className="s2-app">
        <header className="s2-header">
          <h1>GraphSE-Learn Tutor</h1>
          <button className="s2-theme-toggle" onClick={() => setTheme(theme === "light" ? "dark" : "light")}>
            {theme === "light" ? "🌙 Dark" : "☀️ Light"}
          </button>
        </header>
        <form className="s2-entry" onSubmit={handleEnter}>
          <input
            type="text" value={studentId} onChange={(e) => setStudentId(e.target.value)}
            placeholder="enter a student id (any pseudonym)"
          />
          <button type="button" className="s2-ghost" onClick={randomId}>Generate id</button>
          <button type="submit" className="s2-primary">Start learning</button>
        </form>
        {error && <div className="s2-error">{error}</div>}
      </div>
    );
  }

  return (
    <div className="s2-app">
      <header className="s2-header">
        <div>
          <h1>GraphSE-Learn Tutor</h1>
          <span className="s2-muted">{activeStudentId} · {kaId}</span>
        </div>
        <div className="s2-header-actions">
          {KAS.map((ka) => (
            <button key={ka} className={"s2-chip" + (ka === kaId ? " active" : "")} onClick={() => setKaId(ka)}>{ka}</button>
          ))}
          <button className="s2-theme-toggle" onClick={() => setTheme(theme === "light" ? "dark" : "light")}>
            {theme === "light" ? "🌙" : "☀️"}
          </button>
        </div>
      </header>

      {error && <div className="s2-error">{error}</div>}

      <div className="s2-layout">
        <div className="s2-chat-col">
          <div className="s2-transcript" ref={transcriptRef}>
            {messages.length === 0 && phase === "idle" && (
              <div className="s2-empty">
                <p>Ready when you are.</p>
                <button className="s2-primary" onClick={() => beginTurn(null, null)} disabled={loadingStart}>
                  {loadingStart ? "Thinking…" : "Begin"}
                </button>
              </div>
            )}
            {messages.map((m) => (
              <ChatMessage key={m.id} message={m} />
            ))}
            {loadingStart && messages.length > 0 && <TypingIndicator />}
          </div>

          {phase === "lesson" && !loadingAnswer && (
            <form className="s2-composer" onSubmit={submitAnswer}>
              <input
                type="text" value={answerText} onChange={(e) => setAnswerText(e.target.value)}
                placeholder="type your answer…" autoFocus
              />
              <button type="submit" className="s2-primary">Send</button>
            </form>
          )}
          {loadingAnswer && <TypingIndicator label="grading…" />}

          {phase === "feedback" && !loadingStart && (
            <div className="s2-next-prompt">
              <button className="s2-primary" onClick={handleNext}>Ready for the next idea? →</button>
            </div>
          )}

          <div className={"s2-activity" + (activityOpen ? " open" : "")}>
            <button className="s2-activity-toggle" onClick={() => setActivityOpen((v) => !v)}>
              {activityOpen ? "▾" : "▸"} What's happening (demo view)
            </button>
            {activityOpen && (
              <ol className="s2-activity-steps">
                {ACTIVITY_STEPS.map((s) => (
                  <li key={s.key} className={highlighted === s.key ? "active" : ""}>{s.label}</li>
                ))}
              </ol>
            )}
          </div>
        </div>

        <div className="s2-dash-col">
          <button className="s2-ghost s2-dash-toggle" onClick={() => setShowDashboard((v) => !v)}>
            {showDashboard ? "Hide" : "Show"} progress
          </button>
          {showDashboard && (
            <Dashboard
              studentDump={studentDump}
              concepts={concepts}
              conceptNameById={conceptNameById}
              threshold={threshold}
              kaId={kaId}
            />
          )}
        </div>
      </div>
    </div>
  );
}

function TypingIndicator({ label }) {
  return (
    <div className="s2-bubble s2-bubble-tutor s2-typing">
      <span className="s2-dot" /><span className="s2-dot" /><span className="s2-dot" />
      {label && <span className="s2-typing-label">{label}</span>}
    </div>
  );
}

function ChatMessage({ message }) {
  if (message.kind === "note") {
    return <div className="s2-note">{message.text}</div>;
  }
  if (message.role === "student") {
    return <div className="s2-bubble s2-bubble-student">{message.text}</div>;
  }
  if (message.kind === "lesson") {
    return (
      <div className="s2-bubble s2-bubble-tutor">
        <div className="s2-lesson-topic">Let's talk about <strong>{message.conceptName}</strong></div>
        <p>{message.lesson.explanation}</p>
        {message.lesson.example && <p className="s2-example">{message.lesson.example}</p>}
        {message.citations?.length > 0 && (
          <div className="s2-citations">
            {message.citations.map((c, i) => (
              <span key={i} className="s2-citation-chip" title={c.source_text_span}>
                📖 Grounded in: SWEBOK p.{c.page}
              </span>
            ))}
          </div>
        )}
        <div className="s2-question">{message.question.question}</div>
      </div>
    );
  }
  if (message.kind === "feedback") {
    const cls = message.grading.label === "correct" ? "good" : message.grading.label === "partial" ? "ok" : "retry";
    return (
      <div className={"s2-bubble s2-bubble-tutor s2-feedback " + cls}>
        <p>{feedbackLine(message.grading)}</p>
        {message.recap && <p className="s2-recap">Here's the idea again: {message.recap}</p>}
      </div>
    );
  }
  return null;
}

function Dashboard({ studentDump, concepts, conceptNameById, threshold, kaId }) {
  // useMemoSeries (a custom hook, via useMemo) must run on every render in
  // the same order - called before the "still loading" early return below,
  // with a safe [] default, or React throws once studentDump later loads.
  const byConceptSeries = useMemoSeries(studentDump?.mastery_log || [], conceptNameById);

  if (!studentDump) return <div className="s2-empty">Loading…</div>;

  const masteryEntries = Object.entries(studentDump.mastery || {});
  const mastered = masteryEntries.filter(([, p]) => p >= threshold).length;
  const learning = masteryEntries.filter(([, p]) => p < threshold).length;
  const unseen = Math.max(0, concepts.length - masteryEntries.length);

  const interactions = studentDump.interactions || [];
  const attempted = interactions.length;
  const correct = interactions.filter((i) => i.correct).length;

  return (
    <div className="s2-dashboard">
      <div className="s2-dash-row">
        <ProgressRing fraction={concepts.length ? mastered / concepts.length : 0} label={`${kaId} mastered`} />
        <div className="s2-dash-stack">
          <div className="s2-stat"><span className="s2-stat-dot mastered" />{mastered} mastered</div>
          <div className="s2-stat"><span className="s2-stat-dot learning" />{learning} learning</div>
          <div className="s2-stat"><span className="s2-stat-dot unseen" />{unseen} not started</div>
        </div>
      </div>

      <div className="s2-dash-section">
        <div className="s2-dash-label">Attempted vs. correct</div>
        <AttemptedVsCorrectBar attempted={attempted} correct={correct} />
      </div>

      <div className="s2-dash-section">
        <div className="s2-dash-label">Mastery over time</div>
        <MasteryLineChart series={byConceptSeries} />
        <ChartLegend series={byConceptSeries} />
      </div>
    </div>
  );
}

function useMemoSeries(masteryLog, conceptNameById) {
  return useMemo(() => {
    const byConcept = {};
    [...masteryLog]
      .sort((a, b) => new Date(a.ts) - new Date(b.ts))
      .forEach((row) => {
        (byConcept[row.concept_id] ||= []).push(row.p_after);
      });
    return Object.entries(byConcept).map(([id, points]) => ({
      name: conceptNameById[id] || "concept",
      points,
    }));
  }, [masteryLog, conceptNameById]);
}
