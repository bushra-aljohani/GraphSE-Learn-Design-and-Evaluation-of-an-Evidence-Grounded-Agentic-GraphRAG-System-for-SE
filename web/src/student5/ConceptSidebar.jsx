import React, { useMemo, useState } from "react";

export default function ConceptSidebar({ concepts, mastery, threshold, activeId, onSelect, title="Concepts" }) {
  const [query, setQuery] = useState(""); const [filter, setFilter] = useState("remaining"); const [open, setOpen] = useState(false);
  const rows = useMemo(() => concepts.map((c) => { const p=mastery[c.id]; return {...c,p,status:p == null?"unseen":p>=threshold?"mastered":"learning"}; }).filter((c) => (!query || c.name.toLowerCase().includes(query.toLowerCase())) && (filter === "all" || filter === "remaining" ? c.status !== "mastered" : c.status === filter)), [concepts,mastery,threshold,query,filter]);
  return <><button className="s5h-sidebar-toggle" onClick={() => setOpen(!open)}>☰ {title}</button><aside className={`s5h-sidebar ${open?"open":""}`} aria-label={title}>
    <div className="s5h-sidebar-head"><div><span className="s5h-eyebrow">Study map</span><h2>{title}</h2></div><button onClick={() => setOpen(false)} aria-label="Close concept menu">×</button></div>
    <input className="s5h-search" value={query} onChange={(e)=>setQuery(e.target.value)} placeholder="Search concepts…" />
    <div className="s5h-filter-row">{[["remaining","Not mastered"],["unseen","Not started"],["learning","In progress"],["mastered","Mastered"],["all","All"]].map(([f,label])=><button key={f} className={filter===f?"active":""} onClick={()=>setFilter(f)}>{label}</button>)}</div>
    <p className="s4-muted">{rows.length} concepts</p><div className="s5h-concept-list">{rows.map((c)=><button key={c.id} className={`s5h-concept-row ${c.status} ${c.id===activeId?"active":""}`} onClick={()=>{onSelect?.(c);setOpen(false);}}><span className="s5h-status-dot"/><span>{c.name}</span>{c.p!=null&&<small>{Math.round(c.p*100)}%</small>}</button>)}</div>
  </aside></>;
}
