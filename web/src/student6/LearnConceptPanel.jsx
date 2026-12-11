import React,{useEffect,useMemo,useRef,useState} from "react";
import {statusOf,STATUS_META} from "./conceptStatus.js";

export default function LearnConceptPanel({units,activeId,mastery,threshold,onSelect}){
  const [open,setOpen]=useState(false);
  const [query,setQuery]=useState("");
  const searchRef=useRef(null);

  const activeUnitNumber=useMemo(()=>{
    const unit=units.find((u)=>u.concepts.some((c)=>c.id===activeId));
    return unit?Number(unit.number):Number(units[0]?.number)||1;
  },[units,activeId]);
  const [focusedUnit,setFocusedUnit]=useState(activeUnitNumber);
  useEffect(()=>{setFocusedUnit(activeUnitNumber);},[activeUnitNumber]);

  useEffect(()=>{
    function onKeyDown(event){
      if(event.key!=="/")return;
      const target=event.target;
      const typing=target&&(target.tagName==="INPUT"||target.tagName==="TEXTAREA"||target.isContentEditable);
      if(typing)return;
      event.preventDefault();setOpen(true);setTimeout(()=>searchRef.current?.focus(),0);
    }
    document.addEventListener("keydown",onKeyDown);
    return()=>document.removeEventListener("keydown",onKeyDown);
  },[]);

  const allConcepts=useMemo(()=>units.flatMap((u)=>u.concepts.map((c)=>({...c,unitNumber:Number(u.number),unitName:u.name}))),[units]);
  const active=allConcepts.find((c)=>c.id===activeId)||null;
  const shownUnit=units.find((u)=>Number(u.number)===focusedUnit)||units[0];
  const searchResults=useMemo(()=>query?allConcepts.filter((c)=>c.name.toLowerCase().includes(query.toLowerCase())).slice(0,25):[],[allConcepts,query]);

  function pick(concept){onSelect?.(concept);setQuery("");setOpen(false);}

  return <><button className="s5h-sidebar-toggle" onClick={()=>setOpen(!open)}>&#9776; This unit</button><aside className={`s5h-sidebar s6-learn-panel ${open?"open":""}`} aria-label="Concepts">
    <div className="s5h-sidebar-head"><div><span className="s5h-eyebrow">This unit</span><h2>{shownUnit?`${shownUnit.number}. ${shownUnit.name}`:"Loading…"}</h2></div><button onClick={()=>setOpen(false)} aria-label="Close concept menu">&times;</button></div>

    {active&&(active.predecessors?.length>0||active.successors?.length>0)&&<div className="s6-neighbor-chips">
      {active.predecessors?.slice(0,2).map((p)=><span className="s6-chip builds-on" key={p.id}><small>Builds on</small>{p.name}</span>)}
      {active.successors?.slice(0,2).map((s)=><span className="s6-chip leads-to" key={s.id}><small>Leads to</small>{s.name}</span>)}
    </div>}

    <div className="s5h-concept-list">
      {(shownUnit?.concepts||[]).map((concept)=>{
        const status=statusOf(concept,mastery,threshold),meta=STATUS_META[status.state];
        return <button key={concept.id} className={`s5h-concept-row ${concept.id===activeId?"active":""}`} onClick={()=>pick(concept)}>
          <span className={`s6-status-dot ${meta.dot}`}/><span>{concept.name}</span>{status.value!=null&&<small>{Math.round(status.value*100)}%</small>}
        </button>;
      })}
    </div>

    {units.length>1&&<div className="s6-other-units"><span className="s5h-eyebrow">Other units</span>
      {units.filter((u)=>Number(u.number)!==focusedUnit).map((u)=><button key={u.number} onClick={()=>setFocusedUnit(Number(u.number))}>{u.number} · {u.name}</button>)}
    </div>}

    <div className="s6-panel-search">
      <input ref={searchRef} value={query} onChange={(event)=>setQuery(event.target.value)} placeholder={`Search all ${allConcepts.length} concepts`}/><kbd>/</kbd>
      {searchResults.length>0&&<div className="s6-search-results">{searchResults.map((concept)=><button key={concept.id} onClick={()=>pick(concept)}>{concept.name}<small>{concept.unitNumber}. {concept.unitName}</small></button>)}</div>}
    </div>
  </aside></>;
}
