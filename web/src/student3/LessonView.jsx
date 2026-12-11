import React, { useCallback, useEffect, useState } from "react";
import { fetchConcepts, fetchFollowup, fetchStudent, tutorAnswer, tutorStart } from "./api.js";
import { KA_DISPLAY } from "./App.jsx";

function feedbackLine(grading) {
  const why = (grading.why || "").trim();
  if (grading.label === "correct") return `Nice — that's right! ${why}`.trim();
  if (grading.label === "partial") return `You're partway there. ${why}`.trim();
  if (grading.label === "unsure") return why || "No worries — everyone skips one sometimes.";
  return `Not quite. ${why}`.trim();
}

export default function LessonView({ studentId, kaId, onDone, onError }) {
  const [phase, setPhase] = useState("loading"); // loading | question | grading | feedback | done
  const [turn, setTurn] = useState(null);
  const [answerText, setAnswerText] = useState("");
  const [lastResult, setLastResult] = useState(null);
  const [doneReason, setDoneReason] = useState(null);

  // PHASE 5d - grounded "ask about this concept" follow-up thread. Reset
  // every time a new concept's turn begins (beginTurn, below); never feeds
  // BKT/next-pick, purely a Q&A scoped to the citations this lesson used.
  const [followups, setFollowups] = useState([]);
  const [followupText, setFollowupText] = useState("");
  const [followupLoading, setFollowupLoading] = useState(false);

  const [topicConcepts, setTopicConcepts] = useState([]);
  const [masteryMap, setMasteryMap] = useState({});
  const threshold = 0.6; // display-only progress indicator; the real gate is server-side (learner_model.policy.MASTERY_THRESHOLD)

  const refreshTopicProgress = useCallback(() => {
    fetchConcepts(kaId).then(setTopicConcepts).catch(() => {});
    fetchStudent(studentId).then((d) => setMasteryMap(d.mastery || {})).catch(() => {});
  }, [kaId, studentId]);

  const beginTurn = useCallback((justAnsweredConceptId, justAnsweredCorrect) => {
    setPhase("loading");
    tutorStart(studentId, kaId, justAnsweredConceptId, justAnsweredCorrect)
      .then((d) => {
        if (d.concept_id == null) {
          setDoneReason(d.next_pick?.reason || null);
          setPhase("done");
          return;
        }
        setTurn(d);
        setAnswerText("");
        setFollowups([]);
        setFollowupText("");
        setPhase("question");
      })
      .catch((err) => onError?.(err.message));
  }, [studentId, kaId, onError]);

  function askFollowup() {
    const q = followupText.trim();
    if (!q || !turn) return;
    setFollowupLoading(true);
    fetchFollowup({
      student_id: studentId, concept_id: turn.concept_id, concept_name: turn.concept_name,
      citations: turn.citations, question: q,
    })
      .then((r) => {
        setFollowups((prev) => [...prev, { question: q, answer: r.answer, inScope: r.in_scope, page: r.citations_used?.[0]?.page }]);
        setFollowupText("");
      })
      .catch((err) => onError?.(err.message))
      .finally(() => setFollowupLoading(false));
  }

  useEffect(() => {
    refreshTopicProgress();
    beginTurn(null, null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kaId]);

  function submit(unsure) {
    if (!turn) return;
    if (!unsure && !answerText.trim()) return; // require an answer OR an explicit "I'm not sure"
    setPhase("grading");
    tutorAnswer({
      student_id: studentId, ka_id: kaId, concept_id: turn.concept_id, concept_name: turn.concept_name,
      citations: turn.citations, lesson: turn.lesson, question: turn.question,
      mastery_before_turn: turn.mastery_before_turn, answer_text: unsure ? "" : answerText.trim(), unsure,
    })
      .then((r) => {
        setLastResult(r);
        setPhase("feedback");
        refreshTopicProgress();
      })
      .catch((err) => onError?.(err.message));
  }

  function handleContinue() {
    const label = lastResult?.grading?.label;
    const justCorrect = label === "correct" ? true : label === "unsure" ? null : false;
    beginTurn(turn.concept_id, justCorrect);
  }

  const masteredInTopic = topicConcepts.filter((c) => (masteryMap[c.id] ?? 0) >= threshold).length;
  const totalInTopic = topicConcepts.length || 1;
  const positionInTopic = Math.min(masteredInTopic + 1, totalInTopic);

  if (phase === "done") {
    return (
      <div className="s3-lesson-wrap">
        <div className="s3-card s3-done-card">
          <div className="s3-done-emoji">🎉</div>
          <h2>Nice work!</h2>
          <p className="s3-muted">{doneReason || `You're all caught up on ${KA_DISPLAY[kaId]} for now.`}</p>
          <button className="s3-primary" onClick={onDone}>Back to Home</button>
        </div>
      </div>
    );
  }

  const breadcrumbTail = turn?.citations?.[0]?.section_title;

  return (
    <div className="s3-lesson-wrap">
      <div className="s3-lesson-header">
        <div className="s3-breadcrumb">
          {KA_DISPLAY[kaId]}{breadcrumbTail ? <> <span className="s3-breadcrumb-sep">›</span> {breadcrumbTail}</> : null}
        </div>
        <div className="s3-position">
          <span className="s3-muted">concept {positionInTopic} of {totalInTopic}</span>
          <div className="s3-progress-bar tiny"><div className="s3-progress-fill" style={{ width: `${(positionInTopic / totalInTopic) * 100}%` }} /></div>
        </div>
      </div>

      <div className="s3-card s3-lesson-card">
        {(phase === "loading") && <div className="s3-lesson-loading">Preparing your next concept…</div>}

        {phase !== "loading" && turn && (
          <>
            <div className="s3-lesson-label">Today's concept</div>
            <h1 className="s3-lesson-title">{turn.concept_name}</h1>
            <p className="s3-lesson-text">{turn.lesson.explanation}</p>
            {turn.lesson.example && <div className="s3-example-box">{turn.lesson.example}</div>}
            {turn.citations?.[0] && (
              <div className="s3-citation-chip">
                📄 Grounded in: SWEBOK v4 · {KA_DISPLAY[kaId]} · p.{turn.citations[0].page}
              </div>
            )}

            <div className="s3-followup">
              {followups.length > 0 && (
                <div className="s3-followup-thread">
                  {followups.map((f, i) => (
                    <div key={i} className="s3-followup-item">
                      <div className="s3-followup-q">{f.question}</div>
                      <div className="s3-followup-a">
                        {f.answer}
                        {f.inScope && f.page != null && (
                          <span className="s3-followup-citation">Grounded in SWEBOK p.{f.page}</span>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
              <div className="s3-followup-row">
                <input
                  className="s3-followup-input"
                  value={followupText}
                  onChange={(e) => setFollowupText(e.target.value)}
                  placeholder="Ask about this concept…"
                  disabled={followupLoading}
                  onKeyDown={(e) => { if (e.key === "Enter" && followupText.trim()) askFollowup(); }}
                />
                <button className="s3-ghost" disabled={followupLoading || !followupText.trim()} onClick={askFollowup}>
                  {followupLoading ? "Asking…" : "Ask"}
                </button>
              </div>
            </div>

            {phase !== "feedback" && (
              <>
                <hr className="s3-divider" />
                <div className="s3-quick-check-label">Quick check</div>
                <div className="s3-question-text">{turn.question.question}</div>
                <input
                  className="s3-answer-input"
                  value={answerText}
                  onChange={(e) => setAnswerText(e.target.value)}
                  placeholder="Type your answer…"
                  disabled={phase === "grading"}
                  onKeyDown={(e) => { if (e.key === "Enter" && answerText.trim()) submit(false); }}
                />
                <div className="s3-answer-row">
                  <button className="s3-link-btn" disabled={phase === "grading"} onClick={() => submit(true)}>
                    I'm not sure
                  </button>
                  <button className="s3-primary" disabled={phase === "grading" || !answerText.trim()} onClick={() => submit(false)}>
                    {phase === "grading" ? "Checking…" : "Submit answer"}
                  </button>
                </div>
              </>
            )}

            {phase === "feedback" && lastResult && (
              <div className={"s3-feedback-box " + lastResult.grading.label}>
                <p>{feedbackLine(lastResult.grading)}</p>
                {lastResult.grading.label !== "correct" && lastResult.grading.label !== "unsure" && (
                  <p className="s3-recap">Here's the idea again: {turn.lesson.explanation}</p>
                )}
                <button className="s3-primary" onClick={handleContinue}>Continue</button>
              </div>
            )}
          </>
        )}
      </div>

      <p className="s3-autosave-note muted">Your progress saves automatically · you can stop any time</p>
    </div>
  );
}
