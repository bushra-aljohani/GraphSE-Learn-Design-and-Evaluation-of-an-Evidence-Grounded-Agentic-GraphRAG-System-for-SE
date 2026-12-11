import React, { useEffect, useMemo, useState } from "react";
import { activateAssessmentForm, fetchAssessmentItems, generateAssessmentCandidate, submitAssessmentAdjudication, submitAssessmentReview } from "./api.js";

const REVIEWERS = ["reviewer_1", "reviewer_2"];
const CRITERIA = [["source_grounding", "Source grounding"], ["concept_alignment", "Concept alignment"], ["single_best_answer", "Single best answer"], ["distractor_quality", "Distractor quality"], ["clarity", "Clarity"], ["answer_cues", "No answer cues"]];
const blank = () => Object.fromEntries(CRITERIA.map(([key]) => [key, 3]));

export default function AssessmentItemsTab() {
  const [data, setData] = useState(null);
  const [selected, setSelected] = useState(null);
  const [reviewer, setReviewer] = useState(REVIEWERS[0]);
  const [scores, setScores] = useState(blank);
  const [decision, setDecision] = useState("revise");
  const [note, setNote] = useState("");
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = () => fetchAssessmentItems().then((result) => {
    setData(result);
    setSelected((current) => current || result.items[0]?.item_id || null);
  }).catch((requestError) => setError(requestError.message));

  useEffect(() => { load(); }, []);
  const row = useMemo(() => data?.items.find((item) => item.item_id === selected), [data, selected]);

  useEffect(() => {
    const existing = row?.reviews?.[reviewer];
    setScores(existing?.scores || blank());
    setDecision(existing?.decision || "revise");
    setNote(existing?.note || "");
  }, [row, reviewer]);

  async function save() {
    setBusy(true); setError(null);
    try { await submitAssessmentReview({ reviewer_id: reviewer, item_id: selected, decision, scores, note }); await load(); }
    catch (requestError) { setError(requestError.message); }
    finally { setBusy(false); }
  }

  async function adjudicate(value) {
    setBusy(true);
    try { await submitAssessmentAdjudication({ item_id: selected, decision: value, note }); await load(); }
    catch (requestError) { setError(requestError.message); }
    finally { setBusy(false); }
  }

  async function generate(kaId) {
    setBusy(true); setError(null);
    try { await generateAssessmentCandidate(kaId); await load(); }
    catch (requestError) { setError(requestError.message); }
    finally { setBusy(false); }
  }

  async function activate() {
    setBusy(true); setError(null);
    try { const result = await activateAssessmentForm(); await load(); alert(`Activated ${result.form_id} with ${result.items} items`); }
    catch (requestError) { setError(requestError.message); }
    finally { setBusy(false); }
  }

  if (!data) return <p>{error || "Loading assessment items..."}</p>;
  const summary = data.summary;

  return <section className="assessment-review">
    <h2>Assessment Items</h2>
    <p className="subtitle">Generate grounded candidates, review them independently, then activate a balanced locked pretest.</p>
    {error && <div className="error-banner">{error}</div>}
    <div className="assessment-actions"><span>Generate next candidate:</span>{["KA03", "KA04", "KA05"].map((kaId) => <button className="ghost" disabled={busy} onClick={() => generate(kaId)} key={kaId}>{kaId}</button>)}<button className="toggle active" disabled={busy || summary.eligible < 6} onClick={activate}>Activate accepted pretest</button></div>
    <div className="assessment-summary"><div><b>{summary.total}</b><span>Candidates</span></div><div><b>{summary.reviewed_by_both}</b><span>Reviewed by both</span></div><div><b>{summary.eligible}</b><span>Accepted</span></div><div><b>{summary.raw_agreement == null ? "—" : `${Math.round(summary.raw_agreement * 100)}%`}</b><span>Raw agreement</span></div><div><b>{summary.cohens_kappa == null ? "—" : summary.cohens_kappa.toFixed(2)}</b><span>Cohen's kappa</span></div></div>
    {data.items.length === 0 ? <div className="empty-note">No candidate test-bank items exist yet.</div> : <div className="assessment-layout">
      <aside className="assessment-item-list">{data.items.map((item) => <button className={item.item_id === selected ? "active" : ""} onClick={() => setSelected(item.item_id)} key={item.item_id}><strong>{item.item.concept_name}</strong><span>{item.eligible ? "Accepted" : `${Object.values(item.reviews).filter(Boolean).length}/2 reviewed`}</span></button>)}</aside>
      {row && <article className="assessment-item-card">
        <span className="type-badge">{row.item.ka_id} &middot; {row.item.concept_name}</span><h3>{row.item.question}</h3>
        <ol type="A">{row.item.options.map((option, index) => <li className={index === row.item.correct_index ? "correct-option" : ""} key={index}>{option}{index === row.item.correct_index && <strong>Correct</strong>}</li>)}</ol>
        <div className="assessment-evidence"><b>Answer explanation</b><p>{row.item.explanation}</p><b>Source support</b><blockquote>{row.item.support_quote}</blockquote>{row.item.citations?.map((citation, index) => <small key={index}>SWEBOK p.{citation.page} &middot; {citation.section}</small>)}</div>
        <div className="reviewer-switch">{REVIEWERS.map((reviewerId) => <button className={reviewerId === reviewer ? "toggle active" : "toggle"} onClick={() => setReviewer(reviewerId)} key={reviewerId}>{reviewerId}</button>)}</div>
        <div className="rubric-grid">{CRITERIA.map(([key, label]) => <label key={key}><span>{label}</span><select value={scores[key]} onChange={(event) => setScores((current) => ({ ...current, [key]: Number(event.target.value) }))}>{[1, 2, 3, 4, 5].map((number) => <option key={number}>{number}</option>)}</select></label>)}</div>
        <label className="review-note">Reviewer note<textarea value={note} onChange={(event) => setNote(event.target.value)} /></label>
        <div className="verdict-buttons">{["accept", "revise", "reject"].map((value) => <button className={value === "accept" ? "accept" : value === "reject" ? "reject" : "ghost"} aria-pressed={decision === value} onClick={() => setDecision(value)} key={value}>{value}</button>)}<button className="toggle active" disabled={busy} onClick={save}>{busy ? "Saving..." : "Save independent review"}</button></div>
        <div className="independent-results"><h4>Independent decisions</h4>{REVIEWERS.map((reviewerId) => <p key={reviewerId}><b>{reviewerId}:</b> {row.reviews[reviewerId]?.decision || "pending"}</p>)}</div>
        {row.reviews.reviewer_1 && row.reviews.reviewer_2 && row.reviews.reviewer_1.decision !== row.reviews.reviewer_2.decision && <div className="adjudication"><h4>Disagreement requires adjudication</h4><div className="verdict-buttons">{["accept", "revise", "reject"].map((value) => <button key={value} onClick={() => adjudicate(value)}>{value}</button>)}</div></div>}
      </article>}
    </div>}
  </section>;
}
