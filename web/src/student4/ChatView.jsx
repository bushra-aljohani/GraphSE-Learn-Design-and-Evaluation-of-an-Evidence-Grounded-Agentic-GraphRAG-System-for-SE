import React, { useCallback, useEffect, useState } from "react";
import { fetchFollowup, tutorAnswer, tutorStart } from "./api.js";
import { KA_DISPLAY } from "./App.jsx";
import ThinkingIndicator from "./ThinkingIndicator.jsx";

// PHASE 5e - full-page chat surface for the tutor loop. This is a LAYOUT
// change, not a behavior change: the concept sequence is still entirely
// decided by the ZPD policy (agents.orchestrator.start_turn ->
// learner_model.policy.pick_next_concept) exactly as in student3's
// LessonView - "Continue" always calls beginTurn() the same way LessonView
// did, carrying just_answered_concept_id/correct through for the
// misconception-routing override. The chat surface only changes how
// FINISHED concepts are presented (appended to a running transcript
// instead of being replaced card-by-card) and how the check step looks
// (Q&A or flashcard - same generate_question/grade_answer/bkt.update()
// call either way). The "ask about this concept" follow-up is scoped to
// citations already retrieved for the CURRENT concept only (same guardrail
// as student3) - it can never change what gets taught next; there is no
// text input anywhere that lets the student name a concept to jump to.
const START_LABELS = ["Retrieving", "Tutor writing"];
const ANSWER_LABELS = ["Assessment grading", "BKT updating", "Picking next"];

const MODE_KEY = "graphse-learn-check-mode";

function feedbackLine(grading) {
  const why = (grading.why || "").trim();
  if (grading.label === "correct") return `Nice — that's right! ${why}`.trim();
  if (grading.label === "partial") return `You're partway there. ${why}`.trim();
  if (grading.label === "unsure") return why || "No worries — everyone skips one sometimes.";
  return `Not quite. ${why}`.trim();
}

function emptyActive() {
  return {
    phase: "loading", // loading | question | grading | feedback
    turn: null,
    answerText: "",
    flipped: false,
    lastResult: null,
    followups: [],
    followupText: "",
    followupLoading: false,
  };
}

function FrozenBlock({ block, kaId }) {
  return (
    <div className="s4-block s4-block-frozen">
      <div className="s4-block-label">{block.turn.concept_name}</div>
      <p className="s4-lesson-text">{block.turn.lesson.explanation}</p>
      {block.turn.lesson.example && <div className="s4-example-box">{block.turn.lesson.example}</div>}
      {block.turn.citations?.[0] && (
        <div className="s4-citation-chip">📄 Grounded in: SWEBOK v4 · {KA_DISPLAY[kaId]} · p.{block.turn.citations[0].page}</div>
      )}
      {block.followups.map((f, i) => (
        <div key={i} className="s4-followup-item">
          <div className="s4-msg s4-msg-user">{f.question}</div>
          <div className="s4-msg s4-msg-tutor">
            {f.answer}
            {f.inScope && f.page != null && <span className="s4-followup-citation">Grounded in SWEBOK p.{f.page}</span>}
          </div>
        </div>
      ))}
      <div className="s4-msg s4-msg-tutor s4-check-msg">Quick check ({block.mode === "flashcard" ? "flashcard" : "Q&A"}): {block.turn.question.question}</div>
      <div className="s4-msg s4-msg-user">{block.answerText || "(I'm not sure)"}</div>
      <div className={"s4-feedback-line " + block.lastResult.grading.label}>{feedbackLine(block.lastResult.grading)}</div>
    </div>
  );
}

export default function ChatView({ studentId, kaId, onDone, onError }) {
  const [history, setHistory] = useState([]);
  const [active, setActive] = useState(emptyActive());
  const [doneReason, setDoneReason] = useState(null);
  const [mode, setMode] = useState(() => {
    try { return localStorage.getItem(MODE_KEY) || "qa"; } catch { return "qa"; }
  });

  function setModePersist(m) {
    setMode(m);
    try { localStorage.setItem(MODE_KEY, m); } catch { /* per-viewer convenience only */ }
  }

  const beginTurn = useCallback((justAnsweredConceptId, justAnsweredCorrect) => {
    setActive(emptyActive());
    tutorStart(studentId, kaId, justAnsweredConceptId, justAnsweredCorrect)
      .then((d) => {
        if (d.concept_id == null) {
          setDoneReason(d.next_pick?.reason || null);
          setActive((a) => ({ ...a, phase: "done" }));
          return;
        }
        setActive((a) => ({ ...a, turn: d, phase: "question" }));
      })
      .catch((err) => onError?.(err.message));
  }, [studentId, kaId, onError]);

  useEffect(() => {
    setHistory([]);
    beginTurn(null, null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kaId]);

  function submit(unsure) {
    const { turn, answerText } = active;
    if (!turn) return;
    if (!unsure && !answerText.trim()) return;
    // if they'd typed a draft then hit "I'm not sure" instead, the frozen
    // transcript should reflect what was actually SUBMITTED, not the
    // abandoned draft still sitting in the input.
    setActive((a) => ({ ...a, phase: "grading", answerText: unsure ? "(I'm not sure)" : a.answerText }));
    tutorAnswer({
      student_id: studentId, ka_id: kaId, concept_id: turn.concept_id, concept_name: turn.concept_name,
      citations: turn.citations, lesson: turn.lesson, question: turn.question,
      mastery_before_turn: turn.mastery_before_turn, answer_text: unsure ? "" : answerText.trim(), unsure, mode,
    })
      .then((r) => setActive((a) => ({ ...a, phase: "feedback", lastResult: r })))
      .catch((err) => onError?.(err.message));
  }

  function askFollowup() {
    const { turn, followupText } = active;
    const q = followupText.trim();
    if (!q || !turn) return;
    setActive((a) => ({ ...a, followupLoading: true }));
    fetchFollowup({ student_id: studentId, concept_id: turn.concept_id, concept_name: turn.concept_name, citations: turn.citations, question: q })
      .then((r) => {
        setActive((a) => ({
          ...a,
          followups: [...a.followups, { question: q, answer: r.answer, inScope: r.in_scope, page: r.citations_used?.[0]?.page }],
          followupText: "",
          followupLoading: false,
        }));
      })
      .catch((err) => { onError?.(err.message); setActive((a) => ({ ...a, followupLoading: false })); });
  }

  function handleContinue() {
    setHistory((h) => [...h, { turn: active.turn, mode, answerText: active.answerText, followups: active.followups, lastResult: active.lastResult }]);
    const label = active.lastResult?.grading?.label;
    const justCorrect = label === "correct" ? true : label === "unsure" ? null : false;
    beginTurn(active.turn.concept_id, justCorrect);
  }

  if (active.phase === "done") {
    return (
      <div className="s4-chat-wrap">
        <div className="s4-block s4-done-block">
          <div className="s4-done-emoji">🎉</div>
          <h2>Nice work!</h2>
          <p className="s4-muted">{doneReason || `You're all caught up on ${KA_DISPLAY[kaId]} for now.`}</p>
          <button className="s4-primary" onClick={onDone}>Back to Home</button>
        </div>
      </div>
    );
  }

  const { phase, turn, answerText, flipped, lastResult, followups, followupText, followupLoading } = active;
  const startPending = phase === "loading";
  const answerPending = phase === "grading";

  return (
    <div className="s4-chat-wrap">
      <div className="s4-chat-header">
        <div className="s4-breadcrumb">{KA_DISPLAY[kaId]}</div>
      </div>

      <div className="s4-chat-scroll">
        {history.map((block, i) => <FrozenBlock key={i} block={block} kaId={kaId} />)}

        {!startPending && turn && (
          <div className="s4-block">
            <div className="s4-block-label">{turn.concept_name}</div>
            <p className="s4-lesson-text">{turn.lesson.explanation}</p>
            {turn.lesson.example && <div className="s4-example-box">{turn.lesson.example}</div>}
            {turn.citations?.[0] && (
              <div className="s4-citation-chip">📄 Grounded in: SWEBOK v4 · {KA_DISPLAY[kaId]} · p.{turn.citations[0].page}</div>
            )}

            {followups.map((f, i) => (
              <div key={i} className="s4-followup-item">
                <div className="s4-msg s4-msg-user">{f.question}</div>
                <div className="s4-msg s4-msg-tutor">
                  {f.answer}
                  {f.inScope && f.page != null && <span className="s4-followup-citation">Grounded in SWEBOK p.{f.page}</span>}
                </div>
              </div>
            ))}
            <div className="s4-followup-row">
              <input
                className="s4-followup-input"
                value={followupText}
                onChange={(e) => setActive((a) => ({ ...a, followupText: e.target.value }))}
                placeholder="Ask about this concept…"
                disabled={followupLoading}
                onKeyDown={(e) => { if (e.key === "Enter" && followupText.trim()) askFollowup(); }}
              />
              <button className="s4-ghost" disabled={followupLoading || !followupText.trim()} onClick={askFollowup}>
                {followupLoading ? "Asking…" : "Ask"}
              </button>
            </div>

            {phase !== "feedback" && (
              <div className="s4-check-area">
                <div className="s4-mode-toggle">
                  <button className={mode === "qa" ? "active" : ""} onClick={() => setModePersist("qa")} disabled={answerPending}>Q&A</button>
                  <button className={mode === "flashcard" ? "active" : ""} onClick={() => setModePersist("flashcard")} disabled={answerPending}>Flashcard</button>
                </div>

                {mode === "qa" && (
                  <>
                    <div className="s4-question-text">{turn.question.question}</div>
                    <input
                      className="s4-answer-input"
                      value={answerText}
                      onChange={(e) => setActive((a) => ({ ...a, answerText: e.target.value }))}
                      placeholder="Type your answer…"
                      disabled={answerPending}
                      onKeyDown={(e) => { if (e.key === "Enter" && answerText.trim()) submit(false); }}
                    />
                    <div className="s4-answer-row">
                      <button className="s4-link-btn" disabled={answerPending} onClick={() => submit(true)}>I'm not sure</button>
                      <button className="s4-primary" disabled={answerPending || !answerText.trim()} onClick={() => submit(false)}>
                        {answerPending ? "Checking…" : "Submit answer"}
                      </button>
                    </div>
                  </>
                )}

                {mode === "flashcard" && (
                  <div className={"s4-flashcard" + (flipped ? " flipped" : "")}>
                    <div className="s4-flashcard-inner">
                      <div className="s4-flashcard-face s4-flashcard-front">
                        <div className="s4-flashcard-label">Front</div>
                        <div className="s4-question-text">{turn.question.question}</div>
                        <button className="s4-primary" disabled={answerPending} onClick={() => setActive((a) => ({ ...a, flipped: true }))}>
                          Flip card
                        </button>
                      </div>
                      <div className="s4-flashcard-face s4-flashcard-back">
                        <div className="s4-flashcard-label">Back</div>
                        <input
                          className="s4-answer-input"
                          value={answerText}
                          onChange={(e) => setActive((a) => ({ ...a, answerText: e.target.value }))}
                          placeholder="Type your answer…"
                          disabled={answerPending}
                          onKeyDown={(e) => { if (e.key === "Enter" && answerText.trim()) submit(false); }}
                        />
                        <div className="s4-answer-row">
                          <button className="s4-link-btn" disabled={answerPending} onClick={() => submit(true)}>I'm not sure</button>
                          <button className="s4-primary" disabled={answerPending || !answerText.trim()} onClick={() => submit(false)}>
                            {answerPending ? "Checking…" : "Submit answer"}
                          </button>
                        </div>
                        <button className="s4-ghost s4-flip-back" disabled={answerPending} onClick={() => setActive((a) => ({ ...a, flipped: false }))}>
                          ↺ Flip back
                        </button>
                      </div>
                    </div>
                  </div>
                )}
              </div>
            )}

            {phase === "feedback" && lastResult && (
              <div className={"s4-feedback-box " + lastResult.grading.label}>
                <p>{feedbackLine(lastResult.grading)}</p>
                <button className="s4-primary" onClick={handleContinue}>Continue</button>
              </div>
            )}
          </div>
        )}

        <ThinkingIndicator labels={START_LABELS} running={startPending} />
        <ThinkingIndicator labels={ANSWER_LABELS} running={answerPending} />
      </div>
    </div>
  );
}
