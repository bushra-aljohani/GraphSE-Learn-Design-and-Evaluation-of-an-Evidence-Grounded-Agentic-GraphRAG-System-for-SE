import React,{useEffect,useState} from "react";
import {fetchAssetEvalQueue,fetchAssetEvalStatus,submitAssetReview} from "./api.js";

const criteria=["correctness","groundedness","pedagogy"];
export default function AssetEvalTab(){
  const [stage,setStage]=useState("calibration"),[items,setItems]=useState([]),[status,setStatus]=useState({}),[index,setIndex]=useState(0);
  const [scores,setScores]=useState({correctness:3,groundedness:3,pedagogy:3}),[note,setNote]=useState(""),[error,setError]=useState("");
  const load=()=>Promise.all([fetchAssetEvalQueue(stage),fetchAssetEvalStatus()]).then(([q,s])=>{setItems(q.items);setStatus(s);setIndex(0);}).catch(e=>setError(e.message));
  useEffect(()=>{load();},[stage]);const item=items[index];
  const submit=async decision=>{try{await submitAssetReview({asset_id:item.asset_id,reviewer_id:"reviewer_1",review_stage:stage,...scores,decision,note});setNote("");if(index+1<items.length)setIndex(index+1);else load();}catch(e){setError(e.message)}};
  return <section className="asset-eval-tab">
    <header><h2>Generated Tutor Asset Review</h2><p>Evaluate generated code, diagrams, and examples. These are teaching illustrations, not quoted SWEBOK content.</p></header>
    <div className="asset-eval-stats"><b>{status.assets||0} assets</b><span>{status.judged_assets||0} judged</span><span>{status.calibration_human||0} calibration ratings</span><span>{status.validation_human||0} validation ratings</span></div>
    <div className="asset-eval-controls"><button className={stage==="calibration"?"active":""} onClick={()=>setStage("calibration")}>Calibration gold</button><button className={stage==="validation"?"active":""} onClick={()=>setStage("validation")}>Stratified validation</button><button disabled={index===0} onClick={()=>setIndex(i=>Math.max(0,i-1))}>← Previous</button><button disabled={!items.length||index===items.length-1} onClick={()=>setIndex(i=>Math.min(items.length-1,i+1))}>Next →</button><span>{items.length?`${index+1} of ${items.length}`:"Queue empty"}</span></div>
    {error&&<p className="error">{error}</p>}{item&&<div className="asset-eval-grid">
      <article><small>{item.asset_type} · {item.concept_name}</small><h3>{item.asset_id}</h3><pre dir="ltr"><code>{item.content}</code></pre><h4>Cited SWEBOK evidence</h4>{item.source_citations.length?item.source_citations.map((c,i)=><blockquote key={i}>p.{c.page}: {c.source_text_span}</blockquote>):<p>No citation supplied.</p>}</article>
      <aside>{stage==="validation"&&item.judge_summary&&<div><h3>Judge result</h3>{criteria.map(c=><p key={c}><b>{c}:</b> {item.judge_summary[c].toFixed(2)}/5</p>)}</div>}<h3>Human rating</h3>{stage==="calibration"&&<p><small>Judge scores are hidden during gold-set rating to prevent anchoring.</small></p>}{criteria.map(c=><label key={c}>{c}<select value={scores[c]} onChange={e=>setScores({...scores,[c]:Number(e.target.value)})}>{[1,2,3,4,5].map(n=><option key={n}>{n}</option>)}</select></label>)}<textarea value={note} onChange={e=>setNote(e.target.value)} placeholder="Review note"/><div><button onClick={()=>submit("accept")}>Accept</button><button onClick={()=>submit("adjust")}>Adjust</button></div></aside>
    </div>}
  </section>;
}
