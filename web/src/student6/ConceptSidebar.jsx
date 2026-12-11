import React,{useEffect,useMemo,useRef,useState} from "react";

export default function ConceptSidebar({concepts,mastery,threshold,activeId,onSelect,title="Concepts",openRequest=0}){
  const [query,setQuery]=useState(""),[filter,setFilter]=useState("remaining"),[open,setOpen]=useState(false);
  const searchRef=useRef(null);
  useEffect(()=>{if(!openRequest)return;setOpen(true);setFilter("all");setTimeout(()=>searchRef.current?.focus(),0);},[openRequest]);
  const rows=useMemo(()=>concepts.map(concept=>{const p=mastery[concept.id];return {...concept,p,status:p==null?"unseen":p>=threshold?"mastered":"learning"};}).filter(concept=>(!query||concept.name.toLowerCase().includes(query.toLowerCase()))&&(filter==="all"||(filter==="remaining"?concept.status!=="mastered":concept.status===filter))),[concepts,mastery,threshold,query,filter]);
  return <><button className="s5h-sidebar-toggle" onClick={()=>setOpen(!open)}>&#9776; {title}</button><aside className={`s5h-sidebar ${open?"open":""}`} aria-label={title}>
    <div className="s5h-sidebar-head"><div><span className="s5h-eyebrow">Study map</span><h2>{title}</h2></div><button onClick={()=>setOpen(false)} aria-label="Close concept menu">&times;</button></div>
    <input ref={searchRef} className="s5h-search" value={query} onChange={event=>setQuery(event.target.value)} placeholder="Search concepts..."/>
    <div className="s5h-filter-row">{[["remaining","Not mastered"],["unseen","Not started"],["learning","In progress"],["mastered","Mastered"],["all","All"]].map(([value,label])=><button key={value} className={filter===value?"active":""} onClick={()=>setFilter(value)}>{label}</button>)}</div>
    <p className="s4-muted">{rows.length} concepts</p><div className="s5h-concept-list">{rows.map(concept=><button key={concept.id} className={`s5h-concept-row ${concept.status} ${concept.id===activeId?"active":""}`} onClick={()=>{onSelect?.(concept);setOpen(false);}}><span className="s5h-status-dot"/><span>{concept.name}</span>{concept.p!=null&&<small>{Math.round(concept.p*100)}%</small>}</button>)}</div>
  </aside></>;
}
