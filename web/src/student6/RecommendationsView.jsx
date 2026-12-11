import React,{useEffect,useState} from "react";
import {fetchV6Recommendations} from "./api.js";

export default function RecommendationsView({studentId,onOpenConcept,onError}){
  const [data,setData]=useState(null);
  useEffect(()=>{let cancelled=false;fetchV6Recommendations(studentId).then(result=>{if(!cancelled)setData(result);}).catch(error=>{if(!cancelled)onError?.(error.message);});return()=>{cancelled=true;};},[studentId,onError]);
  if(!data)return <div className="s3-card s6-plan"><p>Preparing your learning plan...</p></div>;
  return <section className="s6-plan">
    <header><span>Personal learning plan</span><h2>What to work on next</h2><p>Ranked from your graded answers, misconception signals, recency, and learning-order gaps.</p></header>
    {!data.items.length?<div className="s6-plan-empty"><h3>No priority weaknesses yet</h3><p>Complete a learning-session assessment or practice test to create objective evidence.</p></div>:
      <div className="s6-plan-list">{data.items.map(item=><article className={`s6-plan-card ${item.recommendation_type}`} key={`${item.recommendation_type}-${item.concept_id}`}>
        <div className="s6-plan-main"><span className="s6-plan-badge">{item.badge}</span><h3>{item.concept_name}</h3><p><b>Why:</b> {item.why}</p><p className="s6-plan-evidence"><b>Evidence:</b> {item.evidence}</p><button onClick={()=>onOpenConcept(item.ka_id||"KA05",{id:item.concept_id,name:item.concept_name,recommendedAction:item.recommended_action})}>{item.cta_label}</button></div>
        <div className="s6-plan-mastery"><strong>{Math.round(item.mastery*100)}%</strong><span>mastery</span></div>
      </article>)}</div>}
    <footer>{data.ranking_note}</footer>
  </section>;
}
