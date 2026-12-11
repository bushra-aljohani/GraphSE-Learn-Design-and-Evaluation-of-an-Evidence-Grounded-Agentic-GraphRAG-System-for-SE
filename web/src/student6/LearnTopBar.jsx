import React from "react";
import {KA_DISPLAY} from "../student3/App.jsx";

export default function LearnTopBar({kaId,conceptName,unitNumber,unitName,turnCount,onBack,ending,onFinish}){
  return <header className="s6-learn-topbar">
    <button className="s5-back-link" onClick={()=>onBack("courses")}>&larr; {KA_DISPLAY[kaId]}</button>
    <div className="s6-learn-topbar-title">
      <strong>{conceptName||"Preparing your concept"}</strong>
      {unitNumber&&<small>Unit {unitNumber}{unitName?` · ${unitName}`:""}</small>}
    </div>
    <div className="s6-learn-topbar-actions">
      <span className="s6-turn-count">{turnCount} turn{turnCount===1?"":"s"}</span>
      <button className="s4-primary" disabled={ending} onClick={onFinish}>{ending?"Closing session…":"Finish & check understanding"}</button>
    </div>
  </header>;
}
