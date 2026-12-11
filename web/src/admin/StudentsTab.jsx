import React, { useEffect, useState } from "react";
import { fetchStudentDetail, fetchStudents, fetchStudentSessions, issueStudyCode, reviewMisconception, setParticipantLabel } from "./api.js";

function masteryBucket(value, threshold) { if(value==null)return "unseen"; return value>=threshold?"mastered":"learning"; }

function InteractionRow({ row, conceptName }) {
  const [open,setOpen]=useState(false);
  return <><tr className="expandable-row" onClick={()=>setOpen((value)=>!value)}><td className="muted">{row.ts}</td><td>{conceptName}</td><td>{row.mode==="test"?"Test":"Learn"}</td><td>{row.correct?"Correct":"Review"}</td><td className="expand-caret">{open?"\u2212":"+"}</td></tr>{open&&<tr className="expand-detail-row"><td colSpan={5}><div className="expand-detail"><strong>Q:</strong> {row.question}</div><div className="expand-detail"><strong>A:</strong> {row.answer}</div><div className="expand-detail"><strong>Feedback:</strong> {row.feedback||"Not saved for this older attempt"}</div></td></tr>}</>;
}

function averageMasteryDelta(session){const ids=new Set([...Object.keys(session.mastery_at_start||{}),...Object.keys(session.mastery_at_end||{})]);if(!ids.size)return null;let sum=0;ids.forEach((id)=>{sum+=(session.mastery_at_end[id]??0)-(session.mastery_at_start[id]??0);});return sum/ids.size;}

function SessionsSection({ studentId }) {
  const [sessions,setSessions]=useState(null),[error,setError]=useState(null);
  useEffect(()=>{setSessions(null);setError(null);fetchStudentSessions(studentId).then((data)=>setSessions(data.sessions)).catch((requestError)=>setError(requestError.message));},[studentId]);
  if(error)return <div className="error-banner">Error: {error}</div>;
  if(!sessions)return <div className="empty-note">Loading...</div>;
  if(!sessions.length)return <div className="empty-note">No sessions yet.</div>;
  return <div className="table-scroll"><table className="fixed-table"><thead><tr><th>Started</th><th>Duration</th><th>Status</th><th>Concepts</th><th>Follow-ups</th><th>Avg mastery change</th></tr></thead><tbody>{sessions.map((session)=>{const delta=averageMasteryDelta(session);return <tr key={session.session_id}><td className="muted">{session.started_at}</td><td>{session.duration_minutes} min</td><td>{session.ended_at?"Closed":"Open"}</td><td>{session.concepts_covered.length}</td><td>{session.followups_count}</td><td className={delta==null?"muted":delta>=0?"cell-positive":"cell-error"}>{delta==null?"—":`${delta>=0?"+":""}${Math.round(delta*100)}%`}</td></tr>;})}</tbody></table></div>;
}

// Labels from the stored kind (25 October 2026: the post-test was shown as "Entry pretest").
export function assessmentLabel(assessment) {
  if (assessment.development_mock) return "Development mock pretest";
  return assessment.kind === "exit_posttest" ? "Post-test" : "Entry pretest";
}
export function runLabel(run) {
  return run.test_type === "practice" ? "Progress check" : `${run.test_type} test`;
}

function AssessmentSection({ detail }) {
  const baselines=detail.assessment_completions||[],runs=detail.test_runs||[];
  if(!baselines.length&&!runs.length)return <div className="empty-note">No assessment records.</div>;
  return <div className="admin-assessment-list">
    {baselines.map((assessment)=><details key={assessment.instance_id}><summary><span><strong>{assessmentLabel(assessment)}</strong><small>{assessment.completed_at} &middot; form {assessment.form_id||assessment.form_version}</small></span><b>{assessment.correct}/{assessment.total} ({Math.round(assessment.score*100)}%)</b></summary>{(assessment.responses||[]).map((response)=><p key={response.item_id}><strong>{response.concept_name}:</strong> {response.correct?"Correct":"Incorrect"} &middot; {response.answer_text||"Skipped"}</p>)}</details>)}
    {runs.map((run)=><details key={run.run_id}><summary><span><strong>{run.legacy?"Historical test":run.ka_id} &middot; {runLabel(run)}{run.retake_of?" · Retake":""}</strong><small>{run.started_at} &middot; {run.status.replaceAll("_"," ")}{run.legacy?" · reconstructed from saved answers":""}</small></span><b>{run.status==="completed"?`${run.correct}/${run.total} (${Math.round(run.score*100)}%)`:"No final score"}</b></summary>{run.failure_reason&&<p><strong>Preparation failure:</strong> {run.failure_reason}</p>}{(run.responses||[]).map((response)=><p key={response.attempt_id}><strong>{response.concept_name}:</strong> {response.grading_label} &middot; {response.selected_answer||"Skipped"}{Number.isFinite(response.p_before)&&Number.isFinite(response.p_after)?` · mastery ${Math.round(response.p_before*100)}% → ${Math.round(response.p_after*100)}%`:""}</p>)}</details>)}
  </div>;
}

function MisconceptionSection({items=[],onReviewed}){
  if(!items.length)return <div className="empty-note">No misconception signals recorded.</div>;
  const review=async(item,verdict)=>{await reviewMisconception(item.record_id,{reviewer_id:"reviewer_1",verdict,note:""});onReviewed?.();};
  return <div className="admin-assessment-list">{items.map(item=><details key={item.record_id}><summary><span><strong>{item.concept_name||item.concept_id}</strong><small>{item.label.replaceAll("_"," ")} · {item.method} · observed {item.observations||1} time(s)</small></span><b className={item.resolution_state==="resolved"?"cell-positive":"cell-error"}>{item.resolution_state}</b></summary><p><strong>Confidence:</strong> {Math.round((item.confidence||0)*100)}%</p><p><strong>Human review:</strong> {item.human_review_status}</p><p><strong>Evidence:</strong> {JSON.stringify(item.latest_evidence||item.evidence)}</p>{item.resolution_evidence&&<p><strong>Resolution evidence:</strong> {JSON.stringify(item.resolution_evidence)}</p>}{item.human_review_status==="unreviewed"&&<p><button onClick={()=>review(item,"confirm")}>Confirm signal</button> <button onClick={()=>review(item,"dismiss")}>Dismiss signal</button></p>}</details>)}</div>;
}

function SatisfactionSection({items=[]}){
  const payloadOf=(item)=>{if(item.payload&&typeof item.payload==="object")return item.payload;try{return JSON.parse(item.payload||"{}");}catch{return {};}};
  const responses=items.filter(item=>item.event_type==="satisfaction_submitted").map(item=>({...item,payload:payloadOf(item)})).sort((left,right)=>{
    const leftOrder=left.payload.recorded_at_ns||Date.parse(left.ts)||0,rightOrder=right.payload.recorded_at_ns||Date.parse(right.ts)||0;
    return rightOrder-leftOrder;
  });
  if(!responses.length)return <div className="empty-note">No session satisfaction responses yet.</div>;
  const latestBySession=[];const seen=new Set();
  for(const response of responses){const key=response.session_id||response.event_id;if(seen.has(key))continue;seen.add(key);latestBySession.push(response);}
  const counts={bad:0,fine:0,good:0};latestBySession.forEach(row=>{const rating=row.payload?.rating;if(rating in counts)counts[rating]+=1;});
  return <><div className="satisfaction-summary" aria-label="Latest satisfaction by session"><span className="bad"><b>{counts.bad}</b> Bad</span><span className="fine"><b>{counts.fine}</b> Fine</span><span className="good"><b>{counts.good}</b> Good</span></div><div className="table-scroll"><table className="fixed-table"><thead><tr><th>Timestamp</th><th>Session</th><th>Latest answer</th><th>Turns</th></tr></thead><tbody>{latestBySession.map(row=><tr key={row.event_id}><td className="muted">{row.ts}</td><td>{row.session_id||"—"}</td><td><strong>{row.payload?.rating||"—"}</strong></td><td>{row.payload?.turn_count??"—"}</td></tr>)}</tbody></table></div><div className="muted satisfaction-note">{responses.length} response{responses.length===1?"":"s"} saved across {latestBySession.length} session{latestBySession.length===1?"":"s"}. Changed answers remain in the research event history.</div></>;
}

function StudentDetail({ studentId, threshold, conceptNameById }) {
  const [detail,setDetail]=useState(null),[error,setError]=useState(null),[revision,setRevision]=useState(0);
  useEffect(()=>{setDetail(null);setError(null);fetchStudentDetail(studentId).then(setDetail).catch((requestError)=>setError(requestError.message));},[studentId,revision]);
  if(error)return <div className="error-banner">Error: {error}</div>;
  if(!detail)return <div className="empty-note">Loading...</div>;
  const masteryEntries=Object.entries(detail.mastery||{}).sort((left,right)=>right[1]-left[1]);
  const nameOf=(id)=>conceptNameById[id]||id;
  return <div className="student-detail"><h3>{studentId}</h3><div className="student-detail-meta muted">{detail.students[0]?.consent_status} &middot; {detail.students[0]?.study_arm} &middot; created {detail.students[0]?.created_at}</div>
    <div className="student-detail-section"><div className="section-label">Mastery ({masteryEntries.length} concepts with graded evidence)</div><div className="mastery-bars">{masteryEntries.map(([conceptId,value])=><div key={conceptId} className="mastery-bar-row"><span className="mastery-bar-label" title={conceptId}>{nameOf(conceptId)}</span><div className="mastery-bar-track"><div className={`mastery-bar-fill ${masteryBucket(value,threshold)}`} style={{width:`${Math.round(value*100)}%`}}/></div><span className="mastery-bar-pct muted">{Math.round(value*100)}%</span></div>)}</div></div>
    <div className="student-detail-section"><div className="section-label">Assessments and test runs</div><AssessmentSection detail={detail}/></div>
    <div className="student-detail-section"><div className="section-label">Learning-session satisfaction</div><SatisfactionSection items={detail.study_events||[]}/></div>
    <div className="student-detail-section"><div className="section-label">Misconception signals ({(detail.misconceptions||[]).filter(item=>item.resolution_state==="open").length} open)</div><MisconceptionSection items={detail.misconceptions||[]} onReviewed={()=>setRevision(value=>value+1)}/></div>
    <div className="student-detail-section"><div className="section-label">Sessions</div><SessionsSection studentId={studentId}/></div>
    <div className="student-detail-section"><div className="section-label">Individual graded attempts ({detail.interactions.length})</div><div className="table-scroll"><table className="fixed-table"><thead><tr><th>Timestamp</th><th>Concept</th><th>Source</th><th>Result</th><th/></tr></thead><tbody>{detail.interactions.slice().reverse().map((row)=><InteractionRow key={row.id} row={row} conceptName={nameOf(row.concept_id)}/>)}</tbody></table></div></div>
  </div>;
}

export default function StudentsTab({ threshold, conceptNameById }) {
  const [students,setStudents]=useState([]),[selected,setSelected]=useState(null),[error,setError]=useState(null);
  const [requestedId,setRequestedId]=useState(""),[issued,setIssued]=useState(null),[issuing,setIssuing]=useState(false);
  const [label,setLabel]=useState(""),[savingLabel,setSavingLabel]=useState(false);
  const refresh=()=>fetchStudents().then(setStudents).catch((requestError)=>setError(requestError.message));
  useEffect(()=>{refresh();},[]);
  useEffect(()=>{setLabel(students.find((student)=>student.student_id===selected)?.study_label||"");},[selected,students]);
  async function provision(){
    setIssuing(true);setError(null);setIssued(null);
    try{const result=await issueStudyCode({student_id:requestedId.trim()||null});setIssued(result);setRequestedId("");await refresh();}
    catch(requestError){setError(requestError.message);}finally{setIssuing(false);}
  }
  async function saveLabel(){
    if(!selected||!label.trim())return;
    setSavingLabel(true);setError(null);
    try{await setParticipantLabel(selected,label.trim());await refresh();}
    catch(requestError){setError(requestError.message);}finally{setSavingLabel(false);}
  }
  return <div className="students-tab">
    <p className="subtitle">Provision pseudonymous participants, then inspect their assessments, sessions and graded evidence.</p>
    <section className="study-code-panel">
      <div><strong>Issue a study code</strong><p>Leave the ID blank to create a new pseudonym. Enter an existing pseudonym only to replace a lost code; this revokes its current sessions.</p></div>
      <div className="study-code-controls"><input value={requestedId} onChange={(event)=>setRequestedId(event.target.value)} placeholder="New participant, or existing pseudonym" autoComplete="off"/><button onClick={provision} disabled={issuing}>{issuing?"Issuing…":requestedId.trim()?"Reissue code":"Create participant"}</button></div>
      {issued&&<div className="issued-code" role="status"><div><small>{issued.reissued?"Replacement code":"New participant code"} · {issued.student_id}</small><strong>{issued.study_code}</strong><span>Copy and deliver privately. It cannot be retrieved again.</span></div><button onClick={()=>navigator.clipboard?.writeText(issued.study_code)}>Copy</button><button className="ghost" onClick={()=>setIssued(null)}>Dismiss</button></div>}
    </section>
    {error&&<div className="error-banner">Error: {error}</div>}<div className="students-main"><div className="students-list">{!students.length&&<div className="empty-note">No students yet.</div>}{students.map((student)=><div key={student.student_id} className={`student-row${student.student_id===selected?" active":""}`} onClick={()=>setSelected(student.student_id)}><div><strong>{student.study_label||"Unlabelled"}</strong> &middot; {student.student_id}</div><div className="muted">{student.study_arm} &middot; {student.created_at}</div></div>)}</div><div className="students-detail-column">{selected?<><section className="study-code-panel"><div><strong>Admin-only study label</strong><p>Use a roster code such as S01. Keep real names in the separate restricted roster.</p></div><div className="study-code-controls"><input value={label} maxLength={80} onChange={(event)=>setLabel(event.target.value)} placeholder="S01" autoComplete="off"/><button onClick={saveLabel} disabled={savingLabel||!label.trim()}>{savingLabel?"Saving…":"Save label"}</button></div></section><StudentDetail studentId={selected} threshold={threshold} conceptNameById={conceptNameById}/></>:<div className="empty-note">Select a student.</div>}</div></div>
  </div>;
}
