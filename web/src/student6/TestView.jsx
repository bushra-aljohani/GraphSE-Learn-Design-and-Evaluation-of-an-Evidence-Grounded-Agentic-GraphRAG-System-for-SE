import React, { useEffect, useMemo, useState } from "react";
import { completeTestRun, failTestRunPreparation, fetchConcepts, orderTestConcepts, saveStudyEvent, startTestRun, testAnswer, testStart } from "./api.js";
import { KA_DISPLAY } from "../student3/App.jsx";
import ThinkingIndicator from "../student4/ThinkingIndicator.jsx";
import { McqOptions, TestExplainAction } from "./StudyControls.jsx";
import StudyHeader from "./StudyHeader.jsx";

const ITEM_COUNT = 10;
function sample(rows) { const copy=[...rows]; for(let i=copy.length-1;i>0;i--){const j=Math.floor(Math.random()*(i+1));[copy[i],copy[j]]=[copy[j],copy[i]];} return copy; }
function valid(item) { return item?.attempt_id && item?.question?.question && Array.isArray(item?.question?.options) && item.question.options.length >= 2; }
function feedback(grading) { const why=(grading.why||"").trim(); return `${grading.label==="correct"?"Correct":grading.label==="partial"?"Partly right":grading.label==="unsure"?"Skipped":"Not quite"}. ${why}`.trim(); }

export default function TestView({ studentId, kaId, testType, onBackToHome, onExplain, onError, onProgressChange, onNavigate, onViewProgress,
  conceptsOverride=null, sourceLearningSessionId=null, sessionAssessment=false }) {
  const [items,setItems]=useState(null),[answers,setAnswers]=useState({}),[results,setResults]=useState(null);
  const [error,setError]=useState(null),[preparing,setPreparing]=useState(0),[submitting,setSubmitting]=useState(false);
  const [runId,setRunId]=useState(()=>crypto.randomUUID()),[retakeOf,setRetakeOf]=useState(null),[runSummary,setRunSummary]=useState(null);

  useEffect(() => {
    let cancelled=false;
    setItems(null);setResults(null);setRunSummary(null);setAnswers({});setError(null);setPreparing(0);
    (async () => {
      try {
        await startTestRun({student_id:studentId,ka_id:kaId,test_type:testType,retake_of:retakeOf,run_id:runId,source_learning_session_id:sourceLearningSessionId});
        if(cancelled)return;
        // Studied concepts first; other concepts fill the check only if fewer than 10 give a question.
        const pool=conceptsOverride||await fetchConcepts(kaId);
        const concepts=await orderTestConcepts(studentId,pool).catch(()=>sample(pool)),built=[],failures=[];
        const target=Math.min(ITEM_COUNT,concepts.length);
        for(const concept of concepts){
          if(cancelled)return;
          if(built.length>=target)break;
          try{
            const candidate=await testStart({student_id:studentId,ka_id:kaId,concept_id:concept.id,concept_name:concept.name,run_id:runId});
            if(cancelled)return;
            if(!valid(candidate))throw new Error("The question author returned an invalid format.");
            built.push(candidate);if(!cancelled)setPreparing(built.length);
          }catch(requestError){failures.push(`${concept.name}: ${requestError.message}`);}
        }
        if(built.length<target){
          const preparationError=new Error(built.length===0
            ?"We could not prepare a grounded question for this test. Please try again."
            :`Only ${built.length} of ${target} grounded questions were ready. Please try again.`);
          preparationError.technicalDetail=`Only ${built.length} valid questions could be prepared. ${failures.at(-1)||"No eligible concepts were found."}`;
          throw preparationError;
        }
        if(cancelled)return;
        setItems(built);
        built.forEach((item,index)=>saveStudyEvent({student_id:studentId,mode:"test",event_type:"presented",concept_id:item.concept_id,payload:{run_id:runId,attempt_id:item.attempt_id,concept_name:item.concept_name,question:item.question,position:index+1,total:built.length,test_type:testType}}).catch(()=>{}));
      }catch(requestError){if(!cancelled){failTestRunPreparation(runId,studentId,requestError.technicalDetail||requestError.message).catch(()=>{});setError(requestError.message);onError?.(requestError.message);}}
    })();
    return()=>{cancelled=true;};
  },[studentId,kaId,testType,runId,retakeOf,onError,conceptsOverride,sourceLearningSessionId]);

  const answered=Object.values(answers).filter((value)=>value!=null).length;
  const correct=useMemo(()=>results?Object.values(results).filter((result)=>result.grading.label==="correct").length:0,[results]);
  const reviewConcepts=runSummary?.responses?.filter((response)=>!response.correct).map((response)=>response.concept_name) || [];

  async function submit(){
    if(!items||submitting)return;
    setSubmitting(true);setError(null);const graded={};
    try{
      for(const item of items){
        const selected=answers[item.attempt_id]??null;
        const result=await testAnswer({student_id:studentId,attempt_id:item.attempt_id,selected_option:selected,unsure:selected==null});
        graded[item.attempt_id]=result;
        saveStudyEvent({student_id:studentId,mode:"test",event_type:"answer_submitted",concept_id:item.concept_id,payload:{run_id:runId,attempt_id:item.attempt_id,selected_option:selected,unsure:selected==null,grading:result.grading,p_before:result.p_before,p_after:result.p_after}}).catch(()=>{});
      }
      const completed=await completeTestRun(runId,studentId);
      setResults(graded);setRunSummary(completed);onProgressChange?.();
      saveStudyEvent({student_id:studentId,mode:"test",event_type:"displayed",concept_id:null,payload:{kind:"test_completed",run_id:runId,test_type:testType,total:completed.total,correct:completed.correct}}).catch(()=>{});
      window.scrollTo({top:0,behavior:"smooth"});
    }catch(requestError){setError(`Submission stopped: ${requestError.message}. Already saved answers remain recorded.`);onError?.(requestError.message);}
    finally{setSubmitting(false);}
  }

  function retake(){setRetakeOf(runId);setRunId(crypto.randomUUID());window.scrollTo({top:0,behavior:"smooth"});}
  function retryPreparation(){setRetakeOf(null);setRunId(crypto.randomUUID());}

  const targetCount=Math.min(ITEM_COUNT,conceptsOverride?.length??ITEM_COUNT);
  const detail=items?`${answered} of ${items.length} answered${results?` | ${correct} correct`:""}`:`Preparing ${preparing} of ${targetCount}`;
  return <main className="s5-test-wrap">
    <StudyHeader kaId={kaId} mode="Test" detail={detail} onBack={onBackToHome} onNavigate={onNavigate||onBackToHome}/>
    {!items&&!error&&<div className="s5h-test-preparing"><ThinkingIndicator labels={["Preparing complete test","Validating questions"]} running/><p>{preparing} of {targetCount} questions ready. The test opens only when the complete set is valid.</p></div>}
    {error&&<div className="s3-card s5h-test-error" role="alert"><h2>Test could not continue</h2><p>{error}</p>{!items&&<button className="s4-primary" onClick={retryPreparation}>Prepare a new test</button>}</div>}
    {items&&<div className="s5h-test-page">
      <header><span className="s5h-eyebrow">{sessionAssessment?"Session assessment":testType==="graded"?"Graded assessment":"Progress check"}</span><h1>{sessionAssessment?"Check what you learned":KA_DISPLAY[kaId]}</h1><p>{sessionAssessment?"These questions cover the concepts recorded in this learning session. ":""}Answer all questions on this page. Unanswered questions will be submitted as &quot;I&apos;m not sure.&quot;</p><div className="s5h-question-nav">{items.map((item,index)=><a key={item.attempt_id} className={answers[item.attempt_id]!=null?"answered":""} href={`#question-${index+1}`}>{index+1}</a>)}</div></header>
      {items.map((item,index)=>{const result=results?.[item.attempt_id];return <section className="s4-block s5h-test-question" id={`question-${index+1}`} key={item.attempt_id}><div className="s5h-question-number">Question {index+1} of {items.length}</div><div className="s4-question-text">{item.question.question}</div><McqOptions options={item.question.options} selectedOption={answers[item.attempt_id]??null} disabled={!!results||submitting} onSelect={(value)=>setAnswers((current)=>({...current,[item.attempt_id]:value}))}/>{result&&<div className={`s4-feedback-line ${result.grading.label}`}>{feedback(result.grading)}<p><strong>Correct answer:</strong> {result.correct_answer}</p><div className="s5h-mastery-result">Mastery: {Math.round((result.p_before||0)*100)}% &rarr; {Math.round((result.p_after||0)*100)}%</div></div>}{!results&&<TestExplainAction graded={testType==="graded"} onExplain={()=>onExplain(item.concept_id,item.concept_name)}/>}</section>;})}
      <footer className="s5h-test-submit">{results?<div className="s5h-test-result-actions"><div><h2>{runSummary?.correct??correct} / {runSummary?.total??items.length}</h2><p>{Math.round((runSummary?.score??correct/items.length)*100)}% on this test</p>{reviewConcepts.length>0&&<small>Review: {[...new Set(reviewConcepts)].join(", ")}</small>}</div><div><button className="s4-ghost" onClick={()=>onViewProgress?.(runId)}>View this result</button>{testType==="practice"&&!sessionAssessment&&<button className="s4-primary" onClick={retake}>Retake progress check</button>}</div></div>:<><strong>{answered} answered | {items.length-answered} unanswered</strong><button className="s4-primary" disabled={submitting} onClick={submit}>{submitting?"Submitting...":"Submit test"}</button></>}</footer>
    </div>}
  </main>;
}
