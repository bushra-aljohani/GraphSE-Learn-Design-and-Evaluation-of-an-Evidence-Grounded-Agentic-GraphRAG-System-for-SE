import React, { useEffect, useMemo, useState } from "react";
import { HorizontalBars, LineChart } from "../shared/charts.jsx";
import { KAS, KA_DISPLAY } from "../student3/App.jsx";
import RecommendationsView from "./RecommendationsView.jsx";

function TestRunCard({ run, focused }) {
  const complete=run.status==="completed";
  return <details className={`s5h-run-card ${focused?"focused":""}`} open={focused}>
    <summary><div><strong>{run.legacy?"Historical test":KA_DISPLAY[run.ka_id]||run.ka_id} &middot; {run.test_type==="practice"?"Progress check":`${run.test_type} test`}</strong><span>{new Date(run.started_at).toLocaleString()}{run.retake_of?" · Retake":""}{run.legacy?" · saved before run tracking":""}</span></div><div><b>{complete?`${run.correct}/${run.total}`:run.status.replaceAll("_"," ")}</b>{complete&&<span>{Math.round(run.score*100)}%</span>}</div></summary>
    {complete?<div className="s5h-run-responses">{run.legacy&&<p className="s4-muted">This score was reconstructed from the original saved answers. The former system did not save the answer key or mastery change inside a test-run record.</p>}{run.responses.map((response,index)=><article className={response.correct?"correct":"incorrect"} key={response.attempt_id}><div><strong>{index+1}. {response.concept_name}</strong><span>{response.grading_label}</span></div><p>{response.question}</p><p><b>Your answer:</b> {response.selected_answer||"Skipped"}</p>{!response.correct&&response.correct_answer&&<p><b>Correct answer:</b> {response.correct_answer}</p>}{Number.isFinite(response.p_before)&&Number.isFinite(response.p_after)&&<p><b>Mastery estimate:</b> {Math.round(response.p_before*100)}% &rarr; {Math.round(response.p_after*100)}%</p>}</article>)}</div>:<p className="s4-muted">{run.failure_reason?`Question preparation failed: ${run.failure_reason}`:"This run was started but did not reach a completed score."}</p>}
  </details>;
}

export default function StatsView({ studentId, conceptsByKa, studentDump, threshold, onOpenConcept, selectedTestRunId, onViewPretest, onError, initialSection }) {
  const [section,setSection]=useState(selectedTestRunId?"tests":initialSection||"overview");
  const [attemptMode,setAttemptMode]=useState("all");
  useEffect(()=>{if(selectedTestRunId)setSection("tests");},[selectedTestRunId]);
  useEffect(()=>{if(initialSection)setSection(initialSection);},[initialSection]);
  const mastery=studentDump?.mastery||{},attempts=studentDump?.interactions||[],testRuns=studentDump?.test_runs||[],assessments=studentDump?.assessment_completions||[];
  const concepts=useMemo(()=>Object.entries(conceptsByKa).flatMap(([ka,rows])=>rows.map((concept)=>({...concept,ka,mastery:mastery[concept.id],status:mastery[concept.id]==null?"unseen":mastery[concept.id]>=threshold?"mastered":"learning"}))),[conceptsByKa,mastery,threshold]);
  const names=Object.fromEntries(concepts.map((concept)=>[concept.id,concept.name]));
  const learned=concepts.filter((concept)=>concept.status==="mastered");
  const learning=concepts.filter((concept)=>concept.status==="learning");
  const completeRuns=testRuns.filter((run)=>run.status==="completed");
  const correctAttempts=attempts.filter((row)=>row.correct).length;
  const correctPct=attempts.length?Math.round((correctAttempts/attempts.length)*100):0;
  const filteredAttempts=attempts.filter((attempt)=>attemptMode==="all"||(attemptMode==="learn"?(attempt.mode||"qa")!=="test":attempt.mode==="test"));
  const closest=useMemo(()=>[...learning].sort((a,b)=>(b.mastery??0)-(a.mastery??0)).slice(0,4),[learning]);
  const masteredOverTime=useMemo(()=>{
    const firstCrossing={};
    [...(studentDump?.mastery_log||[])].sort((a,b)=>a.ts.localeCompare(b.ts)||a.id-b.id).forEach((row)=>{
      if(row.p_after>=threshold&&!(row.concept_id in firstCrossing))firstCrossing[row.concept_id]=row.ts;
    });
    const dates=Object.values(firstCrossing).sort();
    if(!dates.length)return {points:[],xLabels:[]};
    const points=dates.map((_,i)=>i+1);
    const step=Math.max(1,Math.ceil(dates.length/6));
    const xLabels=dates.map((d,i)=>i%step===0||i===dates.length-1?new Date(d).toISOString().slice(5,10):"");
    return {points,xLabels};
  },[studentDump,threshold]);
  const topicBars=KAS.map((ka)=>{
    const total=(conceptsByKa[ka]||[]).length,masteredCount=(conceptsByKa[ka]||[]).filter((concept)=>(mastery[concept.id]??0)>=threshold).length;
    return {label:KA_DISPLAY[ka],value:masteredCount,total,color:"var(--accent)"};
  });

  return <div className="s5h-stats">
    <nav className="s5h-progress-tabs" aria-label="Progress sections">{[["overview","Mastery"],["recommendations","Recommendations"],["tests","Assessments & tests"],["attempts","Learning attempts"]].map(([key,label])=><button className={section===key?"active":""} onClick={()=>setSection(key)} key={key}>{label}</button>)}</nav>

    {section==="overview"&&<>
      <div className="s5h-stat-grid"><div className="s5h-stat-card learned"><strong>{learned.length}</strong><span>Mastered</span><small>of {concepts.length} concepts</small></div><div className="s5h-stat-card"><strong>{learning.length}</strong><span>In progress</span><small>started, not yet mastered</small></div><div className="s5h-stat-card remaining"><strong>{concepts.length-learned.length-learning.length}</strong><span>Not started</span><small>still open to explore</small></div><div className="s5h-stat-card correct"><strong>{correctPct}%</strong><span>Correct answers</span><small>{correctAttempts} of {attempts.length} graded attempts</small></div></div>
      <section className="s3-card"><header className="s6-by-course-head"><h3>By course</h3><span className="s4-muted">mastered of total concepts</span></header><HorizontalBars items={topicBars} formatValue={(value,item)=>`${value} / ${item.total} · ${item.total?Math.round(value/item.total*100):0}%`}/></section>
      <div className="s6-mastery-grid">
        <section className="s3-card"><h3>Concepts mastered over time</h3><p className="s4-muted">Count of mastered concepts, not a test score.</p><LineChart series={[{name:"Mastered",points:masteredOverTime.points}]} xLabels={masteredOverTime.xLabels} yMax={Math.max(5,learned.length)} area formatY={(v)=>`${Math.round(v)}`}/></section>
        <section className="s3-card s6-closest"><header><h3>Closest to mastery</h3><button onClick={()=>setSection("recommendations")}>All recommendations</button></header>
          {closest.length?<div className="s6-closest-list">{closest.map((concept)=><div className="s6-closest-row" key={concept.id}><div><strong>{concept.name}</strong><small>{KA_DISPLAY[concept.ka]}</small></div><div className="s3-progress-bar small"><div className="s3-progress-fill" style={{width:`${(concept.mastery||0)*100}%`}}/></div><span>{Math.round((concept.mastery||0)*100)}%</span><button onClick={()=>onOpenConcept(concept.ka,concept)}>Continue</button></div>)}</div>
          :<p className="s4-muted">Nothing in progress yet - open a concept in Learn to get started.</p>}
        </section>
      </div>
    </>}

    {section==="recommendations"&&<RecommendationsView studentId={studentId} onOpenConcept={onOpenConcept} onError={onError}/>}

    {section==="tests"&&<>
      <section className="s3-card s5h-assessment-section"><h3>Pre-test and post-test</h3>{assessments.length===0?<p className="s4-muted">No entry assessment is stored for this participant. If you completed it with another study code, sign in with that code to view its result.</p>:assessments.map((assessment)=>{const post=assessment.kind==="exit_posttest";return <article className="s5h-assessment-result" key={assessment.instance_id}><div><strong>{assessment.development_mock?"Development mock pretest":post?"Post-test":"Entry pre-test"}</strong><span>{new Date(assessment.completed_at).toLocaleString()}</span></div><div className="s5h-assessment-actions"><b>{assessment.correct}/{assessment.total} &middot; {Math.round(assessment.score*100)}%</b>{!post&&<button className="s4-ghost" onClick={onViewPretest}>View starting point</button>}</div></article>;})}</section>
      <section className="s3-card s5h-assessment-section"><div className="s5h-section-heading"><div><h3>Test runs</h3><p className="s4-muted">Each card is one complete test, separate from the BKT mastery estimate.</p></div><b>{completeRuns.length} completed</b></div>{testRuns.length===0?<p className="s4-muted">No tests have been started.</p>:testRuns.map((run)=><TestRunCard run={run} focused={run.run_id===selectedTestRunId} key={run.run_id}/>)}</section>
    </>}

    {section==="attempts"&&<section className="s3-card s5h-attempt-section"><div className="s5h-section-heading"><div><h3>Individual graded attempts</h3><p className="s4-muted">These records feed mastery. Repeated answers remain separate evidence.</p></div><div className="s5h-filter-row">{["all","learn","test"].map((mode)=><button className={attemptMode===mode?"active":""} onClick={()=>setAttemptMode(mode)} key={mode}>{mode}</button>)}</div></div><div className="s5h-record-list">{filteredAttempts.slice().reverse().map((attempt,index)=><details key={attempt.id||index}><summary><span><strong>{attempt.concept_name||names[attempt.concept_id]||attempt.concept_id}</strong><small>{new Date(attempt.ts).toLocaleString()} &middot; {(attempt.mode||"qa")==="test"?"Test":"Learn"} &middot; {attempt.grading_label||(attempt.correct?"correct":"incorrect")}</small></span><b>{attempt.correct?"Correct":"Review"}</b></summary><p><strong>Question:</strong> {attempt.question}</p><p><strong>Answer:</strong> {attempt.answer||"No answer"}</p><p><strong>Feedback:</strong> {attempt.feedback||"Detailed feedback was not saved for this older attempt."}</p>{concepts.find((concept)=>concept.id===attempt.concept_id)&&<button className="s5h-record-link" onClick={()=>{const concept=concepts.find((item)=>item.id===attempt.concept_id);onOpenConcept(concept.ka,concept);}}>Study this concept &rarr;</button>}</details>)}</div></section>}
  </div>;
}
