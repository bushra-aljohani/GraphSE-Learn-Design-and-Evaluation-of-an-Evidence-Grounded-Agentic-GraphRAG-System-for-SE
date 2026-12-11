import React, { useCallback, useEffect, useMemo, useState } from "react";
import { createStudent, fetchConcepts, fetchHealth, fetchStudent, tutorAnswer, tutorStart } from "./api.js";

const KAS = ["KA03", "KA04", "KA05"];

const ACTIVITY_STEPS = [
  { key: "retrieving", label: "Retrieving" },
  { key: "tutor_writing", label: "Tutor writing" },
  { key: "assessment_grading", label: "Assessment grading" },
  { key: "bkt_updating", label: "BKT updating" },
  { key: "picking_next", label: "Picking next" },
];

// The backend runs /tutor/start as ONE call covering retrieve+tutor, and
// /tutor/answer as ONE call covering grade+bkt+pick-next - there's no
// streaming/SSE here, so we don't get true step-by-step server events.
// This just cycles the highlighted step while each call is in flight, so
// the two REAL phase boundaries (start vs answer) are honest, and the
// sub-step animation within each phase is a readable approximation of
// what's actually happening server-side, not a fabricated trace.
function useActivityAnimation(activeStepKeys, running) {
  const [highlighted, setHighlighted] = useState(null);
  useEffect(() => {
    if (!running || activeStepKeys.length === 0) {
      setHighlighted(null);
      return;
    }
    let i = 0;
    setHighlighted(activeStepKeys[0]);
    const id = setInterval(() => {
      i = Math.min(i + 1, activeStepKeys.length - 1);
      setHighlighted(activeStepKeys[i]);
    }, 550);
    return () => clearInterval(id);
  }, [running, activeStepKeys]);
  return highlighted;
}

function ActivityPanel({ highlighted, completedKeys }) {
  return (
    <div className="activity-panel">
      <div className="activity-title">What's happening</div>
      <ol className="activity-steps">
        {ACTIVITY_STEPS.map((s) => {
          const done = completedKeys.has(s.key);
          const active = highlighted === s.key;
          return (
            <li key={s.key} className={"activity-step" + (active ? " active" : "") + (done ? " done" : "")}>
              <span className="activity-dot" />
              {s.label}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function MasteryBucket(mastery, threshold) {
  if (mastery == null) return "unseen";
  return mastery >= threshold ? "mastered" : "learning";
}

function MiniDashboard({ concepts, masteryMap, threshold, interactions }) {
  const buckets = useMemo(() => {
    const out = { mastered: 0, learning: 0, unseen: 0 };
    concepts.forEach((c) => out[MasteryBucket(masteryMap[c.id], threshold)]++);
    return out;
  }, [concepts, masteryMap, threshold]);

  const attempted = interactions.length;
  const correct = interactions.filter((i) => i.correct).length;

  const sorted = useMemo(
    () => [...concepts].sort((a, b) => (masteryMap[b.id] ?? -1) - (masteryMap[a.id] ?? -1)),
    [concepts, masteryMap]
  );

  return (
    <div className="mini-dashboard">
      <div className="dashboard-summary">
        <span className="bucket-chip mastered">{buckets.mastered} mastered</span>
        <span className="bucket-chip learning">{buckets.learning} learning</span>
        <span className="bucket-chip unseen">{buckets.unseen} unseen</span>
        <span className="dashboard-attempts muted">
          {attempted} attempt{attempted === 1 ? "" : "s"} · {correct} correct
        </span>
      </div>
      <div className="mastery-bars">
        {sorted.map((c) => {
          const p = masteryMap[c.id];
          const bucket = MasteryBucket(p, threshold);
          return (
            <div key={c.id} className="mastery-bar-row">
              <span className="mastery-bar-label" title={c.name}>{c.name}</span>
              <div className="mastery-bar-track">
                <div className={"mastery-bar-fill " + bucket} style={{ width: `${Math.round((p ?? 0) * 100)}%` }} />
              </div>
              <span className="mastery-bar-pct muted">{p != null ? `${Math.round(p * 100)}%` : "—"}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export default function StudentApp() {
  const [studentId, setStudentId] = useState("");
  const [activeStudentId, setActiveStudentId] = useState(null);
  const [kaId, setKaId] = useState("KA05");
  const [threshold, setThreshold] = useState(0.6);

  const [turn, setTurn] = useState(null); // result of /tutor/start
  const [answerText, setAnswerText] = useState("");
  const [result, setResult] = useState(null); // result of /tutor/answer
  const [loadingStart, setLoadingStart] = useState(false);
  const [loadingAnswer, setLoadingAnswer] = useState(false);
  const [error, setError] = useState(null);

  const [concepts, setConcepts] = useState([]);
  const [studentDump, setStudentDump] = useState(null);

  const startHighlight = useActivityAnimation(["retrieving", "tutor_writing"], loadingStart);
  const answerHighlight = useActivityAnimation(["assessment_grading", "bkt_updating", "picking_next"], loadingAnswer);
  const highlighted = loadingStart ? startHighlight : loadingAnswer ? answerHighlight : null;
  const completedKeys = useMemo(() => {
    const s = new Set();
    if (turn && !loadingStart) { s.add("retrieving"); s.add("tutor_writing"); }
    if (result && !loadingAnswer) { s.add("assessment_grading"); s.add("bkt_updating"); s.add("picking_next"); }
    return s;
  }, [turn, result, loadingStart, loadingAnswer]);

  useEffect(() => {
    fetchHealth().then((h) => setThreshold(h.mastery_threshold)).catch(() => {});
  }, []);

  const refreshStudentPanels = useCallback((sid, ka) => {
    fetchConcepts(ka).then(setConcepts).catch((e) => setError(e.message));
    fetchStudent(sid).then(setStudentDump).catch(() => setStudentDump(null));
  }, []);

  useEffect(() => {
    if (activeStudentId) refreshStudentPanels(activeStudentId, kaId);
  }, [activeStudentId, kaId, refreshStudentPanels]);

  async function handleEnter(e) {
    e.preventDefault();
    const sid = studentId.trim();
    if (!sid) return;
    setError(null);
    try {
      await createStudent(sid);
      setActiveStudentId(sid);
      setTurn(null);
      setResult(null);
    } catch (err) {
      setError(err.message);
    }
  }

  function randomId() {
    const id = "student-" + Math.random().toString(16).slice(2, 10);
    setStudentId(id);
  }

  async function startNextTurn(justAnsweredConceptId, justAnsweredCorrect) {
    setError(null);
    setResult(null);
    setAnswerText("");
    setLoadingStart(true);
    try {
      const data = await tutorStart(activeStudentId, kaId, justAnsweredConceptId, justAnsweredCorrect);
      setTurn(data);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoadingStart(false);
    }
  }

  async function submitAnswer(e) {
    e.preventDefault();
    if (!answerText.trim() || !turn || turn.concept_id == null) return;
    setError(null);
    setLoadingAnswer(true);
    try {
      const data = await tutorAnswer({
        student_id: activeStudentId,
        ka_id: kaId,
        concept_id: turn.concept_id,
        concept_name: turn.concept_name,
        citations: turn.citations,
        lesson: turn.lesson,
        question: turn.question,
        mastery_before_turn: turn.mastery_before_turn,
        answer_text: answerText.trim(),
      });
      setResult(data);
      refreshStudentPanels(activeStudentId, kaId);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoadingAnswer(false);
    }
  }

  if (!activeStudentId) {
    return (
      <div className="app student-app">
        <header>
          <h1>GraphSE-Learn — Tutor</h1>
          <p className="subtitle">adaptive micro-lessons over SWEBOK v4, grounded and cited</p>
        </header>
        <form className="student-entry" onSubmit={handleEnter}>
          <input
            type="text"
            value={studentId}
            onChange={(e) => setStudentId(e.target.value)}
            placeholder="enter a student id (any pseudonym - never a real name)"
          />
          <button type="button" className="ghost" onClick={randomId}>Generate id</button>
          <button type="submit">Start / Continue</button>
        </form>
        <p className="muted">
          No IRB/consent process exists yet - this is a local demo store (see PROJECT_STATUS.md Phase 4), not a real study.
        </p>
        {error && <div className="error-banner">Error: {error}</div>}
      </div>
    );
  }

  const masteryMap = studentDump?.mastery || {};
  const grading = result?.grading;
  const nextPick = result?.next_pick;

  return (
    <div className="app student-app">
      <header>
        <h1>GraphSE-Learn — Tutor</h1>
        <p className="subtitle">
          student: <strong>{activeStudentId}</strong>{" "}
          <button className="ghost small" onClick={() => setActiveStudentId(null)}>switch</button>
        </p>
      </header>

      <div className="ka-select">
        {KAS.map((ka) => (
          <button key={ka} className={ka === kaId ? "toggle active" : "toggle"} onClick={() => setKaId(ka)}>{ka}</button>
        ))}
      </div>

      {error && <div className="error-banner">Error: {error}</div>}

      <div className="student-main">
        <div className="chat-column">
          {!turn && (
            <button disabled={loadingStart} onClick={() => startNextTurn(null, null)}>
              {loadingStart ? "Loading…" : "Get next lesson"}
            </button>
          )}

          {turn && turn.concept_id == null && (
            <div className="no-match-banner">{turn.next_pick?.reason || "Nothing eligible right now."}</div>
          )}

          {turn && turn.concept_id != null && (
            <div className="lesson-card">
              <div className="lesson-header">
                <h2>{turn.concept_name}</h2>
                <span className="muted">mastery before this turn: {Math.round(turn.mastery_before_turn * 100)}%</span>
              </div>
              <p className="lesson-explanation">{turn.lesson.explanation}</p>
              {turn.lesson.example && <p className="lesson-example"><em>{turn.lesson.example}</em></p>}
              {!turn.lesson.grounded && (
                <div className="error-banner">This lesson could not be grounded in a SWEBOK excerpt.</div>
              )}

              <div className="grounded-in">
                <div className="grounded-in-header">Grounded in</div>
                <ul>
                  {turn.citations.map((c, i) => (
                    <li key={i} className="citation">
                      <div className="citation-ref">{c.source_ref}</div>
                      <blockquote>&ldquo;{c.source_text_span}&rdquo;</blockquote>
                    </li>
                  ))}
                </ul>
              </div>

              {!result && (
                <div className="question-block">
                  <div className="question-text">{turn.question.question}</div>
                  <form onSubmit={submitAnswer}>
                    <textarea
                      value={answerText}
                      onChange={(e) => setAnswerText(e.target.value)}
                      placeholder="type your answer…"
                      disabled={loadingAnswer}
                    />
                    <button type="submit" disabled={loadingAnswer || !answerText.trim()}>
                      {loadingAnswer ? "Grading…" : "Submit answer"}
                    </button>
                  </form>
                </div>
              )}

              {result && (
                <div className={"grading-result " + grading.label}>
                  <div className="grading-label">{grading.label.toUpperCase()}</div>
                  <div className="grading-why">{grading.why}</div>
                  <div className="mastery-change">
                    mastery: {Math.round(result.p_before * 100)}% → {Math.round(result.p_after * 100)}%
                    <span className={result.p_after >= result.p_before ? "delta-up" : "delta-down"}>
                      {" "}({result.p_after >= result.p_before ? "+" : ""}{Math.round((result.p_after - result.p_before) * 100)} pts)
                    </span>
                  </div>
                  <div className="next-pick muted">next up: {nextPick?.name || "—"} — {nextPick?.reason}</div>
                  <button
                    onClick={() => startNextTurn(turn.concept_id, grading.correct)}
                    disabled={loadingStart}
                  >
                    {loadingStart ? "Loading…" : "Next turn"}
                  </button>
                </div>
              )}
            </div>
          )}

          <ActivityPanel highlighted={highlighted} completedKeys={completedKeys} />
        </div>

        <div className="dashboard-column">
          <h3>Your progress ({kaId})</h3>
          <MiniDashboard
            concepts={concepts}
            masteryMap={masteryMap}
            threshold={threshold}
            interactions={studentDump?.interactions || []}
          />
        </div>
      </div>
    </div>
  );
}
