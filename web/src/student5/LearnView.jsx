import React, { useCallback, useEffect, useState } from "react";
import { fetchConcepts, fetchExplain, fetchFollowup, saveStudyEvent, tutorAnswer, tutorStart } from "./api.js";
import { KA_DISPLAY } from "../student3/App.jsx";
import ThinkingIndicator from "../student4/ThinkingIndicator.jsx";
import { CompletedTurn } from "./StudyControls.jsx";
import StudyHeader from "./StudyHeader.jsx";

// PHASE 5f - Learn is now its OWN dedicated full-screen surface (no mode
// toggle, no boxed "quick check" panel - that lived in student4's ChatView,
// which this replaces for student5). The check question is asked AS A CHAT
// MESSAGE and the student answers in the SAME input box used for
// follow-ups - see ContinuousLearn's send(). The check itself is NOT
// removed: grade_answer() + bkt.update() still run exactly as before, only
// the presentation changed. This still stays ZPD-guided end to end - the
// input box can never be used to name a different concept to jump to.
//
// LearnView also renders a second, SCOPED mode: the "Explain this" bridge
// Flashcards/Test open (see App.jsx's explainOverlay). Scoped mode teaches
// ONE fixed concept with follow-ups only - no check, no BKT update, no ZPD
// pick - because the whole point of that bridge is a quick remedial
// explanation, not another graded turn on top of whatever Flashcards/Test
// is already measuring.
export default function LearnView(props) {
  if (props.scopedConcept) return <ScopedLearn {...props} />;
  return <ContinuousLearn {...props} />;
}

function feedbackLine(grading) {
  const why = (grading.why || "").trim();
  if (grading.label === "correct") return `Nice — that's right! ${why}`.trim();
  if (grading.label === "partial") return `You're partway there. ${why}`.trim();
  if (grading.label === "unsure") return why || "No worries — everyone skips one sometimes.";
  return `Not quite. ${why}`.trim();
}

function emptyActive() {
  return {
    phase: "loading", // loading | conversing | grading | feedback | done
    turn: null,
    checkVisible: true,
    inputMode: "answer",
    followups: [],
    inputText: "",
    inputBusy: false,
    answerText: "",
    lastResult: null,
    doneReason: null,
    error: null,
  };
}

function ConceptBlock({ turn, kaId, followups, checkNode, answerNode, feedbackNode }) {
  return (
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
      {checkNode}
      {answerNode}
      {feedbackNode}
    </div>
  );
}

function ContinuousLearn({ studentId, kaId, initialConcept, onBackToHome, onDone, onError, onProgressChange, onNavigate, threshold }) {
  const [history, setHistory] = useState([]);
  const [active, setActive] = useState(emptyActive());
  const [totalConcepts, setTotalConcepts] = useState(null);

  useEffect(() => {
    fetchConcepts(kaId).then((cs) => setTotalConcepts(cs.length)).catch(() => {});
  }, [kaId]);

  const [forcedPending, setForcedPending] = useState(initialConcept || null);
  const beginTurn = useCallback((justAnsweredConceptId, justAnsweredCorrect) => {
    setActive(emptyActive());
    const selected = forcedPending;
    tutorStart(studentId, kaId, justAnsweredConceptId, justAnsweredCorrect, selected?.id)
      .then((d) => {
        setForcedPending(null);
        if (d.concept_id == null) {
          setActive((a) => ({ ...a, phase: "done", doneReason: d.next_pick?.reason || null }));
          return;
        }
        setActive((a) => ({ ...a, turn: d, phase: "conversing",
          retry: d.concept_id === justAnsweredConceptId && justAnsweredCorrect !== true }));
        saveStudyEvent({student_id:studentId,mode:"learn",event_type:"presented",concept_id:d.concept_id,payload:{concept_name:d.concept_name,lesson:d.lesson,question:d.question,citations:d.citations,selection_reason:selected?"student_selected":"recommended"}}).catch(()=>{});
      })
      .catch((err) => { setActive((a) => ({ ...a, phase: "error", error: err.message })); onError?.(err.message); });
  }, [studentId, kaId, onError, forcedPending]);

  useEffect(() => {
    setHistory([]);
    beginTurn(null, null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kaId, initialConcept?.id]);

  function send() {
    const text = active.inputText.trim();
    if (!text || !active.turn) return;
    if (active.inputMode === "answer") {
      const turn = active.turn;
      setActive((a) => ({ ...a, phase: "grading", inputText: "", answerText: text }));
      tutorAnswer({
        student_id: studentId, ka_id: kaId, concept_id: turn.concept_id, concept_name: turn.concept_name,
        citations: turn.citations, lesson: turn.lesson, question: turn.question,
        mastery_before_turn: turn.mastery_before_turn, answer_text: text, unsure: false, mode: "learn",
      })
        .then((r) => { setActive((a) => ({ ...a, phase: "feedback", lastResult: r })); onProgressChange?.(); saveStudyEvent({student_id:studentId,mode:"learn",event_type:"answer_submitted",concept_id:turn.concept_id,payload:{question:turn.question,answer_text:text,grading:r.grading,p_before:r.p_before,p_after:r.p_after}}).catch(()=>{}); })
        .catch((err) => { setActive((a) => ({ ...a, phase: "conversing", error: err.message, inputText: text })); onError?.(err.message); });
    } else {
      const turn = active.turn;
      setActive((a) => ({ ...a, inputBusy: true, inputText: "" }));
      fetchFollowup({ student_id: studentId, concept_id: turn.concept_id, concept_name: turn.concept_name, citations: turn.citations, question: text })
        .then((r) => { setActive((a) => ({
          ...a, inputBusy: false,
          followups: [...a.followups, { question: text, answer: r.answer, inScope: r.in_scope, page: r.citations_used?.[0]?.page }],
        })); saveStudyEvent({student_id:studentId,mode:"learn",event_type:"displayed",concept_id:turn.concept_id,payload:{kind:"followup",question:text,answer:r.answer,in_scope:r.in_scope,citations_used:r.citations_used}}).catch(()=>{}); })
        .catch((err) => { onError?.(err.message); setActive((a) => ({ ...a, inputBusy: false })); });
    }
  }

  function notSure() {
    const turn = active.turn;
    if (!active.checkVisible || !turn) return;
    setActive((a) => ({ ...a, phase: "grading", answerText: "(I'm not sure)" }));
    tutorAnswer({
      student_id: studentId, ka_id: kaId, concept_id: turn.concept_id, concept_name: turn.concept_name,
      citations: turn.citations, lesson: turn.lesson, question: turn.question,
      mastery_before_turn: turn.mastery_before_turn, answer_text: "", unsure: true, mode: "learn",
    })
      .then((r) => { setActive((a) => ({ ...a, phase: "feedback", lastResult: r })); onProgressChange?.(); saveStudyEvent({student_id:studentId,mode:"learn",event_type:"answer_submitted",concept_id:turn.concept_id,payload:{question:turn.question,answer_text:null,unsure:true,grading:r.grading,p_before:r.p_before,p_after:r.p_after}}).catch(()=>{}); })
      .catch((err) => { setActive((a) => ({ ...a, phase: "conversing", error: err.message })); onError?.(err.message); });
  }

  function handleContinue() {
    const { turn, followups, answerText, lastResult } = active;
    setHistory((h) => [...h, { turn, followups, answerText, lastResult }]);
    const label = lastResult?.grading?.label;
    const justCorrect = label === "correct" ? true : label === "unsure" ? null : false;
    beginTurn(turn.concept_id, justCorrect);
  }

  const { phase, turn, checkVisible, inputMode, followups, inputText, inputBusy, answerText, lastResult, doneReason, error } = active;
  const startPending = phase === "loading";
  const answerPending = phase === "grading";

  return (
    <div className="s4-chat-wrap s5-learn">
      <StudyHeader kaId={kaId} mode="Learn" onBack={onBackToHome} onNavigate={onNavigate || onBackToHome}
        detail={totalConcepts != null && phase !== "done" ? `${new Set(history.map((h) => h.turn.concept_id).concat(turn?.concept_id || [])).size} studied · ${history.length + (turn ? 1 : 0)} attempts · ${totalConcepts} concepts` : null} />
      {/* Legacy progress content intentionally replaced by the shared study header. */}
      <div className="s5-learn-header s5h-hidden-header" aria-hidden="true">
        <button className="s5-back-link" onClick={onBackToHome}>&larr; {KA_DISPLAY[kaId]}</button>
        {totalConcepts != null && phase !== "done" && (
          <div className="s5-learn-progress">{new Set(history.map((h) => h.turn.concept_id).concat(turn?.concept_id || [])).size} unique studied · {history.length + (turn ? 1 : 0)} attempts · {totalConcepts} concepts</div>
        )}
      </div>

      {phase === "done" ? (
        <div className="s4-chat-scroll">
          <div className="s4-block s4-done-block">
            <div className="s4-done-emoji">🎉</div>
            <h2>Nice work!</h2>
            <p className="s4-muted">{doneReason || `You're all caught up on ${KA_DISPLAY[kaId]} for now.`}</p>
            <button className="s4-primary" onClick={onDone}>Back to topic</button>
          </div>
        </div>
      ) : (
        <>
          <div className="s4-chat-scroll">
            {error && <div className="s5h-inline-error" role="alert"><strong>This step could not finish.</strong><span>{error}</span>{phase === "error" && <button className="s4-ghost" onClick={() => beginTurn(null, null)}>Retry lesson</button>}</div>}
            {history.map((block, i) => (
              <CompletedTurn name={block.turn.concept_name} key={i}>
              <ConceptBlock
                turn={block.turn}
                kaId={kaId}
                followups={block.followups}
                checkNode={<div className="s4-msg s4-msg-tutor s5-check-bubble">{block.turn.question.question}</div>}
                answerNode={<div className="s4-msg s4-msg-user">{block.answerText}</div>}
                feedbackNode={<div className={"s4-msg s4-msg-tutor s4-feedback-line " + block.lastResult.grading.label}>{feedbackLine(block.lastResult.grading)}</div>}
              />
              </CompletedTurn>
            ))}

            {!startPending && active.retry && <p className="s5-retry" role="status">Let's try that a different way.</p>}
            {!startPending && turn && (
              <ConceptBlock
                turn={turn}
                kaId={kaId}
                followups={followups}
                checkNode={checkVisible && <div className="s4-msg s4-msg-tutor s5-check-bubble">{turn.question.question}</div>}
                answerNode={(phase === "grading" || phase === "feedback") && <div className="s4-msg s4-msg-user">{answerText}</div>}
                feedbackNode={phase === "feedback" && lastResult && (
                  <>
                    <div className={"s4-msg s4-msg-tutor s4-feedback-line " + lastResult.grading.label}>{feedbackLine(lastResult.grading)}</div>
                    <div className="s5h-mastery-result">Mastery: {Math.round((lastResult.p_before || 0) * 100)}% &rarr; {Math.round((lastResult.p_after || 0) * 100)}% <span>Mastered at {Math.round((threshold ?? 0.95) * 100)}%</span></div>
                    <button className="s4-primary s5-continue-inline" onClick={handleContinue}>Continue &rarr;</button>
                  </>
                )}
              />
            )}

            <ThinkingIndicator labels={["Retrieving", "Tutor writing"]} running={startPending} />
            <ThinkingIndicator labels={["Assessment grading", "BKT updating", "Picking next"]} running={answerPending} />
          </div>

          {turn && phase !== "feedback" && (
            <div className="s5-learn-input">
              <div className="s5h-compose-tabs" role="tablist" aria-label="Choose what to send">
                <button role="tab" aria-selected={inputMode === "answer"} onClick={() => setActive((a) => ({ ...a, inputMode: "answer", inputText: "" }))}>Answer the question</button>
                <button role="tab" aria-selected={inputMode === "ask"} onClick={() => setActive((a) => ({ ...a, inputMode: "ask", inputText: "" }))}>Ask about this concept</button>
              </div>
              <div className="s4-followup-row">
                <input
                  className="s4-followup-input"
                  value={inputText}
                  onChange={(e) => setActive((a) => ({ ...a, inputText: e.target.value }))}
                  placeholder={inputMode === "answer" ? "Type your answer…" : "Ask a clarification…"}
                  disabled={answerPending || inputBusy}
                  onKeyDown={(e) => { if (e.key === "Enter" && inputText.trim()) send(); }}
                />
                <button className="s4-primary" disabled={answerPending || inputBusy || !inputText.trim()} onClick={send}>
                  {answerPending ? "Checking…" : inputBusy ? "Asking…" : inputMode === "answer" ? "Submit answer" : "Ask tutor"}
                </button>
              </div>
              {inputMode === "answer" && phase === "conversing" && (
                <button className="s4-link-btn s5-notsure-link" onClick={notSure}>I'm not sure</button>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}

function ScopedLearn({ studentId, kaId, scopedConcept, backLabel, onBackToHome, onError }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [followups, setFollowups] = useState([]);
  const [inputText, setInputText] = useState("");
  const [inputBusy, setInputBusy] = useState(false);

  useEffect(() => {
    setLoading(true);
    setData(null);
    setFollowups([]);
    fetchExplain({ student_id: studentId, ka_id: kaId, concept_id: scopedConcept.id, concept_name: scopedConcept.name })
      .then((d) => { setData(d); setLoading(false); })
      .catch((err) => { onError?.(err.message); setLoading(false); });
  }, [studentId, kaId, scopedConcept.id, scopedConcept.name, onError]);

  function send() {
    const text = inputText.trim();
    if (!text || !data) return;
    setInputBusy(true);
    setInputText("");
    fetchFollowup({ student_id: studentId, concept_id: data.concept_id, concept_name: data.concept_name, citations: data.citations, question: text })
      .then((r) => setFollowups((f) => [...f, { question: text, answer: r.answer, inScope: r.in_scope, page: r.citations_used?.[0]?.page }]))
      .catch((err) => onError?.(err.message))
      .finally(() => setInputBusy(false));
  }

  return (
    <div className="s4-chat-wrap s5-learn s5-scoped-learn">
      <div className="s5-learn-header">
        <button className="s5-back-link" onClick={onBackToHome}>&larr; {backLabel}</button>
        <div className="s5-scoped-tag">Explaining this concept</div>
      </div>
      <div className="s4-chat-scroll">
        {loading && <ThinkingIndicator labels={["Retrieving", "Tutor writing"]} running />}
        {data && (
          <div className="s4-block">
            <div className="s4-block-label">{data.concept_name}</div>
            <p className="s4-lesson-text">{data.lesson.explanation}</p>
            {data.lesson.example && <div className="s4-example-box">{data.lesson.example}</div>}
            {data.citations?.[0] && (
              <div className="s4-citation-chip">📄 Grounded in: SWEBOK v4 · {KA_DISPLAY[kaId]} · p.{data.citations[0].page}</div>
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
          </div>
        )}
      </div>
      {data && (
        <div className="s5-learn-input">
          <div className="s4-followup-row">
            <input
              className="s4-followup-input"
              value={inputText}
              onChange={(e) => setInputText(e.target.value)}
              placeholder="Ask a follow-up…"
              disabled={inputBusy}
              onKeyDown={(e) => { if (e.key === "Enter" && inputText.trim()) send(); }}
            />
            <button className="s4-primary" disabled={inputBusy || !inputText.trim()} onClick={send}>{inputBusy ? "Asking…" : "Ask"}</button>
          </div>
        </div>
      )}
    </div>
  );
}
