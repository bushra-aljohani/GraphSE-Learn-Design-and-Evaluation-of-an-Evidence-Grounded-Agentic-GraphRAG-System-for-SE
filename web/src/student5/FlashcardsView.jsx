import React, { useEffect, useMemo, useState } from "react";
import { fetchConceptHistory, fetchExplain, fetchFollowup, flashcardsDue, flashcardsReview, saveStudyEvent } from "./api.js";
import { KA_DISPLAY } from "../student3/App.jsx";
import ThinkingIndicator from "../student4/ThinkingIndicator.jsx";
import ConceptSidebar from "./ConceptSidebar.jsx";
import StudyHeader from "./StudyHeader.jsx";

const RATINGS = ["again", "hard", "good", "easy"];

export default function FlashcardsView({ studentId, kaId, concepts, mastery, threshold, onBackToHome, onError, onProgressChange, onNavigate }) {
  const [due, setDue] = useState(null), [position, setPosition] = useState(0), [selected, setSelected] = useState(null);
  const [card, setCard] = useState(null), [loading, setLoading] = useState(false), [flipped, setFlipped] = useState(false), [rating, setRating] = useState(null);
  const [viewed, setViewed] = useState(() => new Set()), [reviewed, setReviewed] = useState(() => new Set());
  const [helpOpen, setHelpOpen] = useState(false), [helpHistory, setHelpHistory] = useState([]), [helpQuestion, setHelpQuestion] = useState(""), [helpBusy, setHelpBusy] = useState(false);

  useEffect(() => { setDue(null); setPosition(0); setSelected(null); setViewed(new Set()); setReviewed(new Set()); flashcardsDue(studentId, kaId).then(r=>setDue(r.concepts||[])).catch(e=>onError?.(e.message)); }, [studentId,kaId,onError]);
  const current = selected || (due && due[position]) || null;
  const dueIds = useMemo(() => new Set((due||[]).map(c=>c.id)), [due]);

  useEffect(() => {
    if(!current){setCard(null);return;} let cancelled=false; setLoading(true);setCard(null);setFlipped(false);setHelpOpen(false);setHelpHistory([]);setHelpQuestion("");
    fetchExplain({student_id:studentId,ka_id:kaId,concept_id:current.id,concept_name:current.name}).then(d=>{if(cancelled)return;setCard(d);setViewed(old=>new Set(old).add(d.concept_id));saveStudyEvent({student_id:studentId,mode:"flashcards",event_type:"presented",concept_id:d.concept_id,payload:{concept_name:d.concept_name,lesson:d.lesson,citations:d.citations}}).catch(()=>{});}).catch(e=>onError?.(e.message)).finally(()=>{if(!cancelled)setLoading(false);});
    return()=>{cancelled=true;};
  },[current?.id,studentId,kaId,onError]);

  function flip(next=!flipped){if(!card)return;setFlipped(next);saveStudyEvent({student_id:studentId,mode:"flashcards",event_type:next?"flipped":"flip_returned",concept_id:card.concept_id,payload:{concept_name:card.concept_name}}).catch(()=>{});}
  function rate(key){if(!current)return;setRating(key);flashcardsReview({student_id:studentId,concept_id:current.id,rating:key}).then(result=>{setReviewed(old=>new Set(old).add(current.id));saveStudyEvent({student_id:studentId,mode:"flashcards",event_type:"rating_submitted",concept_id:current.id,payload:{rating:key,due_at:result.due_at}}).catch(()=>{});onProgressChange?.();setRating(null);if(selected){if(due?.[position]?.id===selected.id)setPosition(n=>n+1);setSelected(null);}else setPosition(n=>n+1);}).catch(e=>{onError?.(e.message);setRating(null);});}
  function openHelp(e){e.stopPropagation();setHelpOpen(true);saveStudyEvent({student_id:studentId,mode:"flashcards",event_type:"explanation_opened",concept_id:current.id,payload:{concept_name:current.name}}).catch(()=>{});fetchConceptHistory(studentId,current.id,"flashcards").then(r=>setHelpHistory(r.events||[])).catch(()=>setHelpHistory([]));}
  function closeHelp(){setHelpOpen(false);saveStudyEvent({student_id:studentId,mode:"flashcards",event_type:"explanation_closed",concept_id:current.id,payload:{concept_name:current.name}}).catch(()=>{});}
  function askHelp(){const question=helpQuestion.trim();if(!question||!card)return;setHelpBusy(true);fetchFollowup({student_id:studentId,concept_id:card.concept_id,concept_name:card.concept_name,citations:card.citations,question}).then(r=>{const event={event_id:crypto.randomUUID(),student_id:studentId,mode:"flashcards",event_type:"displayed",concept_id:card.concept_id,payload:{kind:"flashcard_followup",question,answer:r.answer,in_scope:r.in_scope,citations_used:r.citations_used}};setHelpHistory(h=>[...h,event]);saveStudyEvent(event).catch(()=>{});setHelpQuestion("");}).catch(e=>onError?.(e.message)).finally(()=>setHelpBusy(false));}

  const detail=`${viewed.size} viewed · ${reviewed.size} rated · ${Math.max(0,(due?.length||0)-[...reviewed].filter(id=>dueIds.has(id)).length)} due`;
  return <div className="s5h-study-layout"><ConceptSidebar title={`${KA_DISPLAY[kaId]} flashcards`} concepts={concepts} mastery={mastery} threshold={threshold} activeId={current?.id} onSelect={setSelected}/><main className="s5-flash-wrap">
    <StudyHeader kaId={kaId} mode="Flashcards" detail={detail} onBack={onBackToHome} onNavigate={onNavigate||onBackToHome}/>
    <div className="s5-flash-stage">{due==null&&<ThinkingIndicator labels={["Finding due cards"]} running/>}{due&&due.length===0&&!selected&&<div className="s4-block s4-done-block s5-flash-done"><h2>All caught up</h2><p className="s4-muted">Choose any concept from the list to review it again.</p></div>}{due&&due.length>0&&!current&&<div className="s4-block s4-done-block s5-flash-done"><h2>Deck cleared!</h2><p className="s4-muted">You rated all due cards. Choose any concept for extra review.</p></div>}{loading&&<ThinkingIndicator labels={["Retrieving","Writing card"]} running/>}
    {card&&<section className={`s4-flashcard s5-flash-card ${flipped?"flipped":""}`} aria-label={`Flashcard for ${card.concept_name}`}><div className="s4-flashcard-inner">
      <div className="s4-flashcard-face s4-flashcard-front" role="button" tabIndex="0" onClick={()=>flip(true)} onKeyDown={e=>{if(e.key==="Enter"||e.key===" ")flip(true);}}><div className="s4-flashcard-label">Concept</div><div className="s4-question-text">{card.concept_name}</div><button className="s4-primary" onClick={e=>{e.stopPropagation();flip(true);}}>Flip card</button></div>
      <div className="s4-flashcard-face s4-flashcard-back" role="button" tabIndex="0" onClick={()=>flip(false)} onKeyDown={e=>{if(e.key==="Enter"||e.key===" ")flip(false);}}><div className="s5h-card-scroll"><div className="s4-flashcard-label">Explanation</div><p className="s4-lesson-text">{card.lesson.explanation}</p>{card.citations?.[0]&&<div className="s4-citation-chip">SWEBOK v4 · {KA_DISPLAY[kaId]} · p.{card.citations[0].page}</div>}</div><div className="s5h-card-actions" onClick={e=>e.stopPropagation()}><div><button className="s4-ghost" onClick={()=>flip(false)}>Back to concept</button> <button className="s4-ghost s5-explain-btn" onClick={openHelp}>Explore this card &rarr;</button></div><div className="s5-rate-row">{RATINGS.map(key=><button key={key} className={`s5-rate-btn s5-rate-${key}`} disabled={rating!=null} onClick={()=>rate(key)}>{rating===key?"…":key[0].toUpperCase()+key.slice(1)}</button>)}</div></div></div>
    </div></section>}</div>
    {helpOpen&&card&&<aside className="s5h-card-help" aria-label="Flashcard explanation"><header><div><span className="s5h-eyebrow">Flashcard help</span><h2>{card.concept_name}</h2></div><button onClick={closeHelp} aria-label="Close explanation">×</button></header><div className="s5h-card-help-scroll"><h3>Explanation</h3><p>{card.lesson.explanation}</p>{card.lesson.example&&<div className="s4-example-box">{card.lesson.example}</div>}<h3>This card's history</h3>{helpHistory.length===0?<p className="s4-muted">No earlier help activity for this card.</p>:helpHistory.map((e,i)=><div className="s5h-help-history" key={e.event_id||i}><small>{e.ts?new Date(e.ts).toLocaleString():"This visit"}</small><strong>{e.payload?.question||e.event_type.replaceAll("_"," ")}</strong>{e.payload?.answer&&<p>{e.payload.answer}</p>}</div>)}</div><div className="s5h-card-help-compose"><label htmlFor="card-help">Ask about this card</label><textarea id="card-help" value={helpQuestion} onChange={e=>setHelpQuestion(e.target.value)}/><button className="s4-primary" disabled={helpBusy||!helpQuestion.trim()} onClick={askHelp}>{helpBusy?"Asking…":"Ask tutor"}</button></div></aside>}
  </main></div>;
}
