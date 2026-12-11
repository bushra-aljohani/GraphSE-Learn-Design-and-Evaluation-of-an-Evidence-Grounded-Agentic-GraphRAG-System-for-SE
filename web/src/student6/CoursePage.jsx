import React,{useEffect,useMemo,useState} from "react";
import {fetchStructuredConcepts} from "./api.js";
import {KAS,KA_DISPLAY} from "../student3/App.jsx";
import {statusOf,STATUS_META} from "./conceptStatus.js";

const ITEM_COUNT=10;

function subtitle(status,concept){
  if(status.state==="mastered")return "Mastered";
  if(status.state==="in-progress")return `${Math.round((status.value||0)*100)}% mastery so far`;
  if(status.state==="blocked")return `Needs ${status.unmet[0]?.name||"a prerequisite"}`;
  return concept.predecessors?.length?`Ready · needs ${concept.predecessors.map((p)=>p.name).join(", ")} ✓`:"Ready to start";
}

function actionLabel(status){
  if(status.state==="mastered")return "Review";
  if(status.state==="in-progress")return "Continue";
  if(status.state==="blocked")return "Preview";
  return "Learn";
}

export default function CoursePage({studentId,kaId,conceptsByKa,mastery,threshold,placementByKa,onSelectKa,onOpenConcept,onOpenMode,onError}){
  const [structured,setStructured]=useState(null);
  const [viewMode,setViewMode]=useState("path");
  const [expanded,setExpanded]=useState(null);

  useEffect(()=>{
    let cancelled=false;
    setStructured(null);setExpanded(null);
    fetchStructuredConcepts(kaId).then((result)=>{if(!cancelled)setStructured(result);})
      .catch((error)=>{if(!cancelled)onError?.(error.message);});
    return()=>{cancelled=true;};
  },[kaId,onError]);

  const placement=placementByKa[kaId];
  const startUnit=placement?Number(placement.unit.id.split("::")[1]):1;

  const units=useMemo(()=>{
    if(!structured)return [];
    return structured.units.map((unit)=>({
      number:Number(unit.number),name:unit.name,
      concepts:unit.concepts.map((concept)=>({...concept,status:statusOf(concept,mastery,threshold)})),
    }));
  },[structured,mastery,threshold]);

  const flat=useMemo(()=>units.flatMap((unit)=>unit.concepts.map((concept)=>({...concept,unitNumber:unit.number}))),[units]);
  const current=useMemo(()=>flat.find((c)=>c.status.state==="in-progress")||flat.find((c)=>c.status.state==="ready")||null,[flat]);
  const currentUnitNumber=current?.unitNumber??startUnit;
  const activeUnit=expanded??currentUnitNumber;

  const totalConcepts=(conceptsByKa[kaId]||[]).length||flat.length;
  const masteredCount=flat.filter((c)=>c.status.state==="mastered").length;
  const progressPct=totalConcepts?masteredCount/totalConcepts:0;

  const diagramUnit=units.find((unit)=>unit.number===activeUnit);
  const diagramConcept=diagramUnit?.concepts.find((c)=>c.id===current?.id)||diagramUnit?.concepts.find((c)=>c.status.state==="ready")||diagramUnit?.concepts[0]||null;

  return <div className="s6-course-page">
    <nav className="s6-course-switcher" aria-label="Choose a course">
      {KAS.map((ka)=><button key={ka} className={ka===kaId?"active":""} onClick={()=>onSelectKa(ka)}>{KA_DISPLAY[ka]}</button>)}
    </nav>

    <header className="s3-card s6-course-header">
      <div>
        <h1>{KA_DISPLAY[kaId]}</h1>
        <p>{totalConcepts} concepts · {masteredCount} mastered{placement?` · started at unit ${startUnit} after your pretest`:""}</p>
        <div className="s3-progress-bar"><div className="s3-progress-fill" style={{width:`${progressPct*100}%`}}/></div>
      </div>
      <div className="s6-course-header-actions">
        <div className="s6-view-toggle"><button className={viewMode==="path"?"active":""} onClick={()=>setViewMode("path")}>Path</button><button className={viewMode==="map"?"active":""} onClick={()=>setViewMode("map")}>Concept map</button></div>
        {current&&<button className="s4-primary" onClick={()=>onOpenConcept(kaId,current)}>Continue: {current.name}</button>}
      </div>
    </header>

    {viewMode==="map"?<section className="s3-card s6-map-stub"><strong>Concept map</strong><p>A visual map of this course is planned for a later phase. Use Path for now.</p></section>:
    <div className="s6-course-layout">
      <section className="s6-course-path">
        {units.map((unit)=>{
          const skipped=unit.number<startUnit;
          const isActive=unit.number===activeUnit;
          const unitMastered=unit.concepts.length>0&&unit.concepts.every((c)=>c.status.state==="mastered");
          return <div className={`s3-card s6-unit${isActive?" active":""}`} key={unit.number}>
            <button className="s6-unit-head" onClick={()=>setExpanded(isActive?null:unit.number)}>
              <span className="s6-unit-number">{unit.number}</span>
              <span className="s6-unit-title"><strong>{unit.name}</strong>{!isActive&&<small>{unit.concepts.slice(0,3).map((c)=>c.name).join(" · ")}{unit.concepts.length>3?" …":""}</small>}</span>
              {skipped&&<em className="s6-unit-badge skip">Skipped by your pretest</em>}
              {!skipped&&isActive&&<em className="s6-unit-badge here">You are here</em>}
              {!skipped&&unitMastered&&!isActive&&<em className="s6-unit-badge mastered">Mastered</em>}
              <span className="s6-unit-toggle">{isActive?"Collapse":skipped?"Open":"Expand"}</span>
            </button>
            {isActive&&<div className="s6-unit-body">
              {unit.concepts.map((concept)=>{
                const meta=STATUS_META[concept.status.state];
                return <div className="s6-concept-row" key={concept.id}>
                  <span className={`s6-status-dot ${meta.dot}`} title={meta.label}/>
                  <div className="s6-concept-text"><strong>{concept.name}</strong><small>{subtitle(concept.status,concept)}</small></div>
                  <button className={concept.status.state==="ready"?"s4-primary":"s4-ghost"} onClick={()=>onOpenConcept(kaId,concept)}>{actionLabel(concept.status)}</button>
                </div>;
              })}
              <button className="s6-unit-test-inline" onClick={()=>onOpenMode(kaId,"test",unit.concepts)}>Unit {unit.number} test →</button>
            </div>}
          </div>;
        })}
        {!units.length&&<p className="s4-muted">Loading this course's path…</p>}
      </section>

      <aside className="s6-course-side">
        <section className="s3-card s6-connects">
          <h2>How this unit connects</h2><p>Prerequisites from the SWEBOK graph</p>
          {diagramConcept?<div className="s6-connect-chain">
            {diagramConcept.predecessors?.slice(0,1).map((p)=><div className="s6-connect-node done" key={p.id}>{p.name}</div>)}
            {diagramConcept.predecessors?.length>0&&<div className="s6-connect-arrow"/>}
            <div className="s6-connect-node current">{diagramConcept.name}</div>
            {diagramConcept.successors?.length>0&&<div className="s6-connect-arrow"/>}
            {diagramConcept.successors?.slice(0,1).map((s)=><div className="s6-connect-node next" key={s.id}>{s.name}</div>)}
          </div>:<p className="s4-muted">No concept selected yet.</p>}
        </section>

        {diagramUnit&&<section className="s3-card s6-unit-test-card">
          <h2>Unit {diagramUnit.number} test</h2>
          <p>{Math.min(ITEM_COUNT,diagramUnit.concepts.length)} questions. Updates your mastery for this unit.</p>
          <button className="s4-primary" onClick={()=>onOpenMode(kaId,"test",diagramUnit.concepts)}>Take the test</button>
        </section>}

        <section className="s3-card s6-legend">
          <div><span className="s6-status-dot mastered"/>Mastered</div>
          <div><span className="s6-status-dot ready"/>Ready — prerequisites met</div>
          <div><span className="s6-status-dot progress"/>In progress</div>
          <div><span className="s6-status-dot blocked"/>Needs a prerequisite (still open)</div>
        </section>
      </aside>
    </div>}
  </div>;
}
