import React,{useEffect,useMemo,useState} from "react";
import {fetchPreview,fetchV6Recommendations} from "./api.js";
import {KAS,KA_DISPLAY} from "../student3/App.jsx";
import StatsView from "./StatsView.jsx";
import HistoryView from "./HistoryView.jsx";
import CoursePage from "./CoursePage.jsx";
import {buildPretestPlacement} from "./pretestPlacement.js";
import RecoveryNameField from "./RecoveryNameField.jsx";

function bucketize(concepts,mastery,threshold){
  let mastered=0,learning=0;
  concepts.forEach((concept)=>{
    const value=mastery[concept.id];
    if(value==null)return;
    if(value>=threshold)mastered++;else learning++;
  });
  return {mastered,learning,total:concepts.length};
}

// The placement comes from the entry pre-test only, never from the post-test.
function latestCompletion(studentDump){
  return [...(studentDump?.assessment_completions||[])].filter((c)=>c.kind!=="exit_posttest").sort((a,b)=>
    String(b.completed_at||"").localeCompare(String(a.completed_at||""))
  )[0]||null;
}

function recommendationStatus(item){
  if(item.recommendation_type==="misconception"||item.recommendation_type==="slipping")return "Review";
  if(item.fromPlacement)return item.placementBand==="review"?"Review":"Start";
  if(item.recommendation_type==="foundation")return "Start";
  return item.mastery>0?"Finish":"Start";
}

export default function HomeView({
  studentId,theme,setTheme,threshold,conceptsByKa,studentDump,selectedKa,onSelectKa,onOpenMode,onOpenConcept,onError,tab,onTabChange,selectedTestRunId,onSwitchStudent,onViewPretest,collectNames,posttestAvailable,onOpenPosttest,
}){
  const mastery=studentDump?.mastery||{};
  const [previews,setPreviews]=useState({});
  const [recommendations,setRecommendations]=useState(null);
  const completion=useMemo(()=>latestCompletion(studentDump),[studentDump]);
  const placement=useMemo(()=>completion?buildPretestPlacement(completion):null,[completion]);
  const placementByKa=useMemo(()=>Object.fromEntries((placement?.courses||[]).map((course)=>[course.kaId,course])),[placement]);
  const lastInteraction=[...(studentDump?.interactions||[])].sort((a,b)=>String(b.ts).localeCompare(String(a.ts))||(b.id||0)-(a.id||0))[0];
  const resumeKa=KAS.find((ka)=>(conceptsByKa[ka]||[]).some((concept)=>concept.id===lastInteraction?.concept_id))||placement?.recommended?.kaId||KAS[0];

  useEffect(()=>{
    let cancelled=false;
    Promise.all(KAS.map((ka)=>fetchPreview(studentId,ka).then((result)=>[ka,result])))
      .then((rows)=>{if(!cancelled)setPreviews(Object.fromEntries(rows));})
      .catch((error)=>{if(!cancelled)onError?.(error.message);});
    fetchV6Recommendations(studentId).then((result)=>{if(!cancelled)setRecommendations(result);})
      .catch((error)=>{if(!cancelled)onError?.(error.message);});
    return()=>{cancelled=true;};
  },[studentId,studentDump,onError]);

  const overall=useMemo(()=>{
    let mastered=0,learning=0,total=0;
    KAS.forEach((ka)=>{const bucket=bucketize(conceptsByKa[ka]||[],mastery,threshold);mastered+=bucket.mastered;learning+=bucket.learning;total+=bucket.total;});
    return {mastered,learning,total,toGo:Math.max(0,total-mastered-learning)};
  },[conceptsByKa,mastery,threshold]);

  const nextUp=useMemo(()=>{
    if(lastInteraction){
      const concept=(conceptsByKa[resumeKa]||[]).find((candidate)=>candidate.id===lastInteraction.concept_id);
      if(concept)return {kaId:resumeKa,concept,reason:"Continue where you left off."};
    }
    if(placement?.recommended){
      const course=placement.recommended;
      return {kaId:course.kaId,concept:{id:course.unit.concept_id,name:course.unit.concept_name},reason:`Recommended from your entry pretest · ${course.band.label}`};
    }
    const preview=previews[resumeKa];
    return preview?.concept_id?{kaId:resumeKa,concept:{id:preview.concept_id,name:preview.name},reason:"Your next available concept."}:null;
  },[lastInteraction,conceptsByKa,resumeKa,placement,previews]);

  const homeRecommendations=useMemo(()=>{
    const items=[...(recommendations?.items||[])];
    for(const course of placement?.courses||[]){
      if(items.length>=3)break;
      if(items.some((item)=>item.concept_id===course.unit.concept_id))continue;
      items.push({concept_id:course.unit.concept_id,concept_name:course.unit.concept_name,ka_id:course.kaId,mastery:mastery[course.unit.concept_id]??0,
        recommendation_type:"placement",fromPlacement:true,placementBand:course.band.key,why:`${course.band.label} based on your ${course.correct}/${course.total} pretest result.`});
    }
    return items.slice(0,3);
  },[recommendations,placement,mastery]);

  const navTab=tab.startsWith("courses")?"courses":tab.startsWith("progress")?"progress":tab;
  return <div className="s5-home">
    <header className="s4-topbar">
      <h1 className="s4-brand" onClick={()=>{onTabChange("home");onSelectKa(null);}}>GraphSE-Learn</h1>
      <nav className="s5-nav" aria-label="Student navigation">
        {["home","courses","progress","history"].map((name)=><button key={name} aria-current={navTab===name?"page":undefined} onClick={()=>{onTabChange(name);if(name!=="courses")onSelectKa(null);}}>{name[0].toUpperCase()+name.slice(1)}</button>)}
      </nav>
      <div className="s4-topbar-right">
        <button className="s5h-student-switch" onClick={onSwitchStudent} title="Use another student ID"><span>{studentId}</span><small>Switch student</small></button>
        {collectNames && <details className="s6-recovery-menu"><summary>Recovery name</summary><RecoveryNameField compact /></details>}
        <div className="s4-theme-switch"><button className={theme==="light"?"active":""} onClick={()=>setTheme("light")}>Light</button><button className={theme==="dark"?"active":""} onClick={()=>setTheme("dark")}>Dark</button></div>
      </div>
    </header>

    <div className="s5-home-wrap s6-home-wrap">
      {tab.startsWith("progress")?<><h2>Your progress</h2><StatsView studentId={studentId} conceptsByKa={conceptsByKa} studentDump={studentDump} threshold={threshold} onOpenConcept={onOpenConcept} selectedTestRunId={selectedTestRunId} onViewPretest={onViewPretest} onError={onError} initialSection={tab==="progress-recommendations"?"recommendations":tab==="progress-assessments"?"tests":undefined}/></>
      :tab==="history"?<HistoryView studentId={studentId} conceptsByKa={conceptsByKa} onOpenConcept={onOpenConcept}/>
      :tab==="courses"?<CoursePage studentId={studentId} kaId={selectedKa||resumeKa} conceptsByKa={conceptsByKa} mastery={mastery} threshold={threshold} placementByKa={placementByKa} onSelectKa={onSelectKa} onOpenConcept={onOpenConcept} onOpenMode={onOpenMode} onError={onError}/>
      :<HomeDashboard posttestAvailable={posttestAvailable} onOpenPosttest={onOpenPosttest} overall={overall} threshold={threshold} conceptsByKa={conceptsByKa} mastery={mastery} placementByKa={placementByKa} previews={previews}
        nextUp={nextUp} recommendations={homeRecommendations} onOpenConcept={onOpenConcept} onOpenMode={onOpenMode}
        onOpenCourse={(ka)=>{onSelectKa(ka);onTabChange("courses");}} onSeeAll={()=>onTabChange("progress-recommendations")} resumeKa={resumeKa}/>}
    </div>
  </div>;
}

function HomeDashboard({posttestAvailable,onOpenPosttest,overall,threshold,conceptsByKa,mastery,placementByKa,previews,nextUp,recommendations,onOpenConcept,onOpenMode,onOpenCourse,onSeeAll,resumeKa}){
  const progress=overall.total?overall.mastered/overall.total:0;
  return <main className="s6-home-dashboard">
    <section className="s3-card s6-home-status">
      <div><h1>Welcome back</h1><p>You’ve mastered <strong>{overall.mastered} of {overall.total}</strong> concepts across the three courses.</p><div className="s3-progress-bar"><div className="s3-progress-fill" style={{width:`${progress*100}%`}}/></div></div>
      <div className="s3-stat-chips"><div className="s3-stat-chip mastered">{overall.mastered}<span>mastered</span></div><div className="s3-stat-chip learning">{overall.learning}<span>learning</span></div><div className="s3-stat-chip unseen">{overall.toGo}<span>to go</span></div></div>
    </section>

    <div className="s6-home-focus-grid">
      <section className="s6-next-up">
        <span>Next up for you</span><h2>{nextUp?.concept.name||"Choose your first concept"}</h2><p>{nextUp?KA_DISPLAY[nextUp.kaId]:"Open Courses to choose where to begin."}</p><small>{nextUp?.reason}</small>
        {nextUp&&<button onClick={()=>onOpenConcept(nextUp.kaId,nextUp.concept)}>Continue learning →</button>}
      </section>
      <section className="s3-card s6-home-recommended">
        <header><h2>Recommended</h2><button onClick={onSeeAll}>See all</button></header>
        {recommendations.length?recommendations.map((item)=><button className="s6-home-rec-row" key={item.concept_id} onClick={()=>onOpenConcept(item.ka_id||"KA05",{id:item.concept_id,name:item.concept_name,recommendedAction:item.recommended_action})}>
          <span className="s6-home-rec-dot"/><strong>{item.concept_name}</strong><small>{Math.round((item.mastery||0)*100)}%</small><em>{recommendationStatus(item)}</em>
          <span className="s6-home-rec-reason">{item.why}</span>
        </button>):<p className="s4-muted">Complete a learning-session assessment to create personalized recommendations.</p>}
      </section>
    </div>

    <div className="s6-home-section-heading"><h2>Your courses</h2><span>Starting points set by your pretest</span></div>
    <section className="s6-course-cards">
      {KAS.map((ka)=>{
        const bucket=bucketize(conceptsByKa[ka]||[],mastery,threshold),pct=bucket.total?bucket.mastered/bucket.total:0,placement=placementByKa[ka];
        return <button className="s3-card s6-course-card" onClick={()=>onOpenCourse(ka)} key={ka}>
          <div className="s6-course-card-top"><span>KA · {KA_DISPLAY[ka].replace("Software ","")}</span><em className={placement?.band.key||"open"}>{placement?.band.label||"Open"}</em></div>
          <h3>{KA_DISPLAY[ka]}</h3><div className="s3-progress-bar small"><div className="s3-progress-fill" style={{width:`${pct*100}%`}}/></div><p>{bucket.mastered} of {bucket.total} mastered · {Math.round(pct*100)}%</p>
          <footer><span>Current unit</span><strong>{placement?`${placement.unit.id.split("::")[1]}. ${placement.unit.title}`:previews[ka]?.name||"Choose a concept"}</strong></footer>
        </button>;
      })}
    </section>

    {posttestAvailable&&<section className="s3-card s6-home-test-cta s6-posttest-cta"><div><strong>Post-test is open</strong><p>Your instructor has opened the post-test. It covers the same concepts as your entry test with different questions.</p></div><button onClick={onOpenPosttest}>Take the post-test</button></section>}
    <section className="s3-card s6-home-test-cta"><div><strong>Ready to check yourself?</strong><p>Take a progress check in your current course: 10 questions. It updates mastery separately from Learn chats.</p></div><button onClick={()=>onOpenMode(nextUp?.kaId||resumeKa,"test")}>Progress check</button></section>
  </main>;
}

