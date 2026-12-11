import React, { useEffect, useMemo, useState } from "react";
import { ChartLegend, HorizontalBars, LineChart } from "../shared/charts.jsx";
import { KAS, KA_DISPLAY } from "../student3/App.jsx";

function TestRunCard({ run, focused }) {
  const complete=run.status==="completed";
  return <details className={`s5h-run-card ${focused?"focused":""}`} open={focused}>
    <summary><div><strong>{run.legacy?"Historical test":KA_DISPLAY[run.ka_id]||run.ka_id} &middot; {run.test_type} test</strong><span>{new Date(run.started_at).toLocaleString()}{run.retake_of?" · Retake":""}{run.legacy?" · saved before run tracking":""}</span></div><div><b>{complete?`${run.correct}/${run.total}`:run.status.replaceAll("_"," ")}</b>{complete&&<span>{Math.round(run.score*100)}%</span>}</div></summary>
    {complete?<div className="s5h-run-responses">{run.legacy&&<p className="s4-muted">This score was reconstructed from the original saved answers. The former system did not save the answer key or mastery change inside a test-run record.</p>}{run.responses.map((response,index)=><article className={response.correct?"correct":"incorrect"} key={response.attempt_id}><div><strong>{index+1}. {response.concept_name}</strong><span>{response.grading_label}</span></div><p>{response.question}</p><p><b>Your answer:</b> {response.selected_answer||"Skipped"}</p>{!response.correct&&response.correct_answer&&<p><b>Correct answer:</b> {response.correct_answer}</p>}{Number.isFinite(response.p_before)&&Number.isFinite(response.p_after)&&<p><b>Mastery estimate:</b> {Math.round(response.p_before*100)}% &rarr; {Math.round(response.p_after*100)}%</p>}</article>)}</div>:<p className="s4-muted">{run.failure_reason?`Question preparation failed: ${run.failure_reason}`:"This run was started but did not reach a completed score."}</p>}
  </details>;
}

export default function StatsView({ conceptsByKa, studentDump, threshold, onOpenConcept, selectedTestRunId }) {
  const [section,setSection]=useState(selectedTestRunId?"tests":"overview");
  const [attemptMode,setAttemptMode]=useState("all");
  useEffect(()=>{if(selectedTestRunId)setSection("tests");},[selectedTestRunId]);
  const mastery=studentDump?.mastery||{},attempts=studentDump?.interactions||[],testRuns=studentDump?.test_runs||[],assessments=studentDump?.assessment_completions||[];
  const concepts=useMemo(()=>Object.entries(conceptsByKa).flatMap(([ka,rows])=>rows.map((concept)=>({...concept,ka,mastery:mastery[concept.id],status:mastery[concept.id]==null?"unseen":mastery[concept.id]>=threshold?"mastered":"learning"}))),[conceptsByKa,mastery,threshold]);
  const names=Object.fromEntries(concepts.map((concept)=>[concept.id,concept.name]));
  const learned=concepts.filter((concept)=>concept.status==="mastered");
  const learning=concepts.filter((concept)=>concept.status==="learning");
  const completeRuns=testRuns.filter((run)=>run.status==="completed");
  const filteredAttempts=attempts.filter((attempt)=>attemptMode==="all"||(attemptMode==="learn"?(attempt.mode||"qa")!=="test":attempt.mode==="test"));
  const series=useMemo(()=>{const grouped={};[...(studentDump?.mastery_log||[])].sort((a,b)=>a.ts.localeCompare(b.ts)||a.id-b.id).forEach((row)=>(grouped[row.concept_id]||=[]).push(row.p_after));return Object.entries(grouped).map(([id,points])=>({name:names[id]||id,points})).slice(0,7);},[studentDump,concepts]);
  const topicBars=KAS.map((ka)=>({label:KA_DISPLAY[ka],value:(conceptsByKa[ka]||[]).filter((concept)=>(mastery[concept.id]??0)>=threshold).length,color:"var(--accent)"}));

  return <div className="s5h-stats">
    <nav className="s5h-progress-tabs" aria-label="Progress sections">{[["overview","Mastery"],["tests","Assessments & tests"],["attempts","Learning attempts"]].map(([key,label])=><button className={section===key?"active":""} onClick={()=>setSection(key)} key={key}>{label}</button>)}</nav>

    {section==="overview"&&<>
      <div className="s5h-stat-grid"><div className="s5h-stat-card learned"><strong>{learned.length}</strong><span>Mastered concepts</span></div><div className="s5h-stat-card"><strong>{learning.length}</strong><span>In progress</span></div><div className="s5h-stat-card remaining"><strong>{concepts.length-learned.length-learning.length}</strong><span>Not started</span></div><div className="s5h-stat-card correct"><strong>{attempts.filter((row)=>row.correct).length}/{attempts.length}</strong><span>Correct graded attempts</span></div></div>
      <section className="s3-card"><h3>Mastery by assessed attempt</h3><p className="s4-muted">BKT estimates from graded Learn and Test answers. These percentages are not test scores.</p><LineChart series={series} yMax={1} formatY={(value)=>`${Math.round(value*100)}%`}/><ChartLegend series={series}/></section>
      <section className="s3-card"><h3>Mastered concepts by topic</h3><HorizontalBars items={topicBars} formatValue={(value)=>`${value} mastered`}/></section>
    </>}

    {section==="tests"&&<>
      <section className="s3-card s5h-assessment-section"><h3>Entry assessment</h3>{assessments.length===0?<p className="s4-muted">No entry assessment has been completed.</p>:assessments.map((assessment)=><article className="s5h-assessment-result" key={assessment.instance_id}><div><strong>{assessment.development_mock?"Development mock pretest":"Reviewed entry pretest"}</strong><span>{new Date(assessment.completed_at).toLocaleString()} &middot; Form {assessment.form_version}</span></div><b>{assessment.correct}/{assessment.total} &middot; {Math.round(assessment.score*100)}%</b></article>)}</section>
      <section className="s3-card s5h-assessment-section"><div className="s5h-section-heading"><div><h3>Test runs</h3><p className="s4-muted">Each card is one complete test, separate from the BKT mastery estimate.</p></div><b>{completeRuns.length} completed</b></div>{testRuns.length===0?<p className="s4-muted">No tests have been started.</p>:testRuns.map((run)=><TestRunCard run={run} focused={run.run_id===selectedTestRunId} key={run.run_id}/>)}</section>
    </>}

    {section==="attempts"&&<section className="s3-card s5h-attempt-section"><div className="s5h-section-heading"><div><h3>Individual graded attempts</h3><p className="s4-muted">These records feed mastery. Repeated answers remain separate evidence.</p></div><div className="s5h-filter-row">{["all","learn","test"].map((mode)=><button className={attemptMode===mode?"active":""} onClick={()=>setAttemptMode(mode)} key={mode}>{mode}</button>)}</div></div><div className="s5h-record-list">{filteredAttempts.slice().reverse().map((attempt,index)=><details key={attempt.id||index}><summary><span><strong>{attempt.concept_name||names[attempt.concept_id]||attempt.concept_id}</strong><small>{new Date(attempt.ts).toLocaleString()} &middot; {(attempt.mode||"qa")==="test"?"Test":"Learn"} &middot; {attempt.grading_label||(attempt.correct?"correct":"incorrect")}</small></span><b>{attempt.correct?"Correct":"Review"}</b></summary><p><strong>Question:</strong> {attempt.question}</p><p><strong>Answer:</strong> {attempt.answer||"No answer"}</p><p><strong>Feedback:</strong> {attempt.feedback||"Detailed feedback was not saved for this older attempt."}</p>{concepts.find((concept)=>concept.id===attempt.concept_id)&&<button className="s5h-record-link" onClick={()=>{const concept=concepts.find((item)=>item.id===attempt.concept_id);onOpenConcept(concept.ka,concept);}}>Study this concept &rarr;</button>}</details>)}</div></section>}
  </div>;
}
