import React,{useEffect,useMemo,useState} from "react";
import {askV6Tutor,fetchExplain,fetchPreview,fetchStructuredConcepts,fetchV6Conversation,fetchV6SessionSatisfaction,finishV6LearningSession,recordV6Turn,saveV6SessionSatisfaction} from "./api.js";
import ThinkingIndicator from "../student4/ThinkingIndicator.jsx";
import LearnTopBar from "./LearnTopBar.jsx";
import LearnConceptPanel from "./LearnConceptPanel.jsx";
import RichTutorContent,{AssetContent} from "./RichTutorContent.jsx";

const RESTORE_TIMEOUT_MS=12000;

function withTimeout(promise, milliseconds, message){
  let timer;
  return Promise.race([
    promise,
    new Promise((_,reject)=>{timer=setTimeout(()=>reject(new Error(message)),milliseconds);}),
  ]).finally(()=>clearTimeout(timer));
}

function restoredMessages(turns){
  const rows=[];
  for(const turn of turns||[]){
    if(turn.question&&turn.intent!=="initial_explanation")rows.push({role:"student",text:turn.question,turnId:turn.turn_id});
    if(turn.answer)rows.push({role:"tutor",text:turn.answer,citations:turn.citations||[],kind:turn.response_type,asset:turn.asset,presentation:turn.presentation,level:turn.learner_level?.level,turnId:turn.turn_id});
  }
  return rows;
}

const SATISFACTION_OPTIONS=[{value:"bad",label:"Bad"},{value:"fine",label:"Fine"},{value:"good",label:"Good"}];

function SessionSatisfaction({studentId,sessionId,conceptId,turnCount,onError}){
  const [rating,setRating]=useState(null),[saving,setSaving]=useState(false),[saved,setSaved]=useState(false);
  useEffect(()=>{let cancelled=false;setRating(null);setSaved(false);
    fetchV6SessionSatisfaction(sessionId,studentId).then(data=>{if(!cancelled)setRating(data.latest?.rating||null);}).catch(error=>{if(!cancelled)onError?.(error.message);});
    return()=>{cancelled=true;};
  },[studentId,sessionId,onError]);
  async function choose(next){if(saving||next===rating)return;const previous=rating;setRating(next);setSaving(true);setSaved(false);
    try{await saveV6SessionSatisfaction(sessionId,{student_id:studentId,rating:next,concept_id:conceptId||null,turn_count:turnCount});setSaved(true);}
    catch(error){setRating(previous);onError?.(error.message);}finally{setSaving(false);}
  }
  return <section className="s6-satisfaction" aria-label="Learning session satisfaction"><span>How is this learning session going?</span><div className="s6-satisfaction-actions" role="group" aria-label="Choose your satisfaction"><span className="s6-satisfaction-status" aria-live="polite">{saving?"Saving...":saved?"Saved":""}</span>{SATISFACTION_OPTIONS.map(option=><button type="button" className={rating===option.value?"selected":""} aria-pressed={rating===option.value} disabled={saving} onClick={()=>choose(option.value)} key={option.value}>{option.label}</button>)}</div></section>;
}

export default function ConversationLearnView({studentId,sessionId,kaId,initialConcept,mastery,threshold,onSelectConcept,onBackToHome,onError,onFinishSession,onQuizConcept}){
  const [concept,setConcept]=useState(initialConcept||null),[lesson,setLesson]=useState(null),[messages,setMessages]=useState([]);
  const [text,setText]=useState(""),[busy,setBusy]=useState(false),[ending,setEnding]=useState(false);
  const [structured,setStructured]=useState(null);
  const [restoreError,setRestoreError]=useState(null),[restoreAttempt,setRestoreAttempt]=useState(0),[loadingStage,setLoadingStage]=useState("restoring");

  useEffect(()=>{let cancelled=false;fetchStructuredConcepts(kaId).then((result)=>{if(!cancelled)setStructured(result);}).catch(()=>{});return()=>{cancelled=true;};},[kaId]);
  const units=structured?.units||[];
  const flatByUnit=useMemo(()=>units.flatMap((u)=>u.concepts.map((c)=>({...c,unitNumber:Number(u.number),unitName:u.name}))),[units]);
  const activeInfo=useMemo(()=>flatByUnit.find((c)=>c.id===concept?.id)||null,[flatByUnit,concept]);
  const turnCount=useMemo(()=>messages.filter((m)=>m.role==="tutor").length,[messages]);
  const compareTarget=activeInfo?.successors?.[0]?.name||activeInfo?.predecessors?.[0]?.name||"a related concept";
  const suggestions=[
    {text:"Explain this more simply",kind:"ask"},
    {text:"Give me a small example",kind:"ask"},
    {text:`Compare this with ${compareTarget}`,kind:"ask"},
    {text:"Quiz me on this concept",kind:"quiz"},
  ];
  useEffect(()=>{let cancelled=false;(async()=>{try{
    setLesson(null);setMessages([]);setRestoreError(null);setLoadingStage("restoring");
    const chosen=initialConcept||await fetchPreview(studentId,kaId);const conceptId=chosen?.concept_id||chosen?.id;if(cancelled||!conceptId)return;
    const current={id:conceptId,name:chosen.name};setConcept(current);
    const conversation=await withTimeout(fetchV6Conversation(sessionId,studentId,current.id),RESTORE_TIMEOUT_MS,"Your saved conversation took too long to load.");if(cancelled)return;
    if(conversation.turns?.length){
      const citations=conversation.turns.flatMap(turn=>turn.citations||[]);
      setLesson({citations});setMessages(restoredMessages(conversation.turns));return;
    }
    setLoadingStage("preparing");
    const result=await fetchExplain({student_id:studentId,ka_id:kaId,concept_id:current.id,concept_name:current.name});if(cancelled)return;
    setLesson(result);
    setMessages([{role:"tutor",text:result.lesson.explanation,citations:result.citations,kind:"grounded_explanation"}]);
    await recordV6Turn(sessionId,{student_id:studentId,ka_id:kaId,concept_id:current.id,concept_name:current.name,intent:"initial_explanation",question:"Introduce this concept",answer:result.lesson.explanation,citations:result.citations,response_type:"grounded_text",source_type:"swebok_grounded"});
  }catch(error){if(!cancelled)setRestoreError(error.message||"We could not restore this conversation.");}})();return()=>{cancelled=true;};},[studentId,sessionId,kaId,initialConcept?.id,restoreAttempt]);

  async function ask(question=text){const value=question.trim();if(!value||!lesson||busy)return;setMessages(rows=>[...rows,{role:"student",text:value}]);setText("");setBusy(true);try{
    const result=await askV6Tutor({student_id:studentId,session_id:sessionId,ka_id:kaId,concept_id:concept.id,concept_name:concept.name,citations:lesson.citations,question:value});
    setMessages(rows=>[...rows,{role:"tutor",text:result.answer,citations:result.citations_used||[],kind:result.in_scope?result.response_type:"insufficient_evidence",asset:result.asset,presentation:result.presentation,level:result.learner_level?.level,turnId:result.turn_id}]);
  }catch(error){onError?.(error.message);}finally{setBusy(false);}}
  async function finish(){if(ending)return;setEnding(true);try{onFinishSession(await finishV6LearningSession(sessionId,studentId));}catch(error){onError?.(error.message);setEnding(false);}}
  function onComposerKeyDown(event){if(event.key==="Enter"&&!event.shiftKey){event.preventDefault();ask();}}

  return <main className="s6-learn"><LearnTopBar kaId={kaId} conceptName={concept?.name} unitNumber={activeInfo?.unitNumber} unitName={activeInfo?.unitName} turnCount={turnCount} ending={ending} onFinish={finish} onBack={onBackToHome}/>
    <LearnConceptPanel units={units} activeId={concept?.id} mastery={mastery||{}} threshold={threshold} onSelect={onSelectConcept}/>
    <div className="s6-conversation">
      {!lesson&&!restoreError&&<ThinkingIndicator labels={loadingStage==="restoring"?["Opening saved messages","Restoring this conversation"]:["Retrieving evidence","Preparing your explanation"]} running/>}
      {!lesson&&restoreError&&<div className="s6-restore-error" role="alert"><strong>{loadingStage==="restoring"?"We could not open this conversation.":"We could not prepare this explanation."}</strong><p>{restoreError}</p><button onClick={()=>setRestoreAttempt(value=>value+1)}>Retry</button></div>}
      <div className="s6-messages">{messages.map((message,index)=><article className={`s6-message ${message.role}`} key={message.turnId||index}><small>{message.role==="student"?"You":"Tutor"}{message.role==="tutor"&&<span className="s6-level-chip">{message.kind==="insufficient_evidence"?"evidence limit":message.level||"adaptive"}</span>}</small>
        {message.role==="student"?<p dir="auto">{message.text}</p>:<RichTutorContent message={message}/>} 
        {message.asset&&<div className={`s6-asset ${message.asset.type||"code"}`}><b>{message.asset.title}</b><em>Generated teaching illustration</em><AssetContent asset={message.asset}/></div>}
        {message.citations?.length>0&&<div className="s6-citations" aria-label="Source citations">{message.citations.map((citation,i)=><span key={i}>SWEBOK v4 - p.{citation.page}</span>)}</div>}
      </article>)}{busy&&<ThinkingIndicator labels={["Checking the source","Adapting the answer"]} running/>}</div>
      {lesson&&<div className="s6-suggestions">{suggestions.map(item=><button disabled={busy} onClick={()=>item.kind==="quiz"?onQuizConcept?.(concept):ask(item.text)} key={item.text}>{item.text}</button>)}</div>}
      <div className="s6-compose">{lesson&&<SessionSatisfaction studentId={studentId} sessionId={sessionId} conceptId={concept?.id} turnCount={turnCount} onError={onError}/>}<textarea value={text} onChange={event=>setText(event.target.value)} onKeyDown={onComposerKeyDown} placeholder="Ask anything about this concept..." aria-label="Ask the tutor"/><button disabled={busy||!text.trim()} onClick={()=>ask()}>Send</button></div>
    </div>
  </main>;
}
