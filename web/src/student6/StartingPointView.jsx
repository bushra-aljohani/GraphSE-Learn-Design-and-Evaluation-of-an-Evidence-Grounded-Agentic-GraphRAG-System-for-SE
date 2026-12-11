import React,{useMemo} from "react";
import {buildPretestPlacement} from "./pretestPlacement.js";

function CourseResult({course}){
  const note=course.band.key==="skip"
    ?"Fundamentals skipped · you can still open them"
    :course.band.key==="review"
      ?"Review the fundamentals before moving ahead"
      :course.band.key==="insufficient"
        ?"Not enough questions for a confident skip"
        :"Start from the beginning";
  return <article className="s5h-placement-course">
    <div className="s5h-placement-course-name"><strong>{course.name}</strong></div>
    <div className="s5h-placement-score">
      <strong>{course.correct} / {course.total}</strong>
      <div className="s3-progress-bar small"><div className="s3-progress-fill" style={{width:`${course.score*100}%`}}/></div>
      {/* Course score only: the pre-test never shows per-question marks, answers or explanations. */}
    </div>
    <div className="s5h-placement-unit"><strong>{course.unit.id.split("::")[1]}. {course.unit.title}</strong><span>{note}</span></div>
    <span className={`s5h-placement-label ${course.band.key}`}>{course.band.label}</span>
  </article>;
}

export default function StartingPointView({result,theme,setTheme,onHome,onStart,returnToProgress=false}){
  const placement=useMemo(()=>buildPretestPlacement(result),[result]);
  const recommended=placement.recommended;
  const reason=recommended.total
    ? `Your lowest result was ${recommended.correct}/${recommended.total} in ${recommended.name}, so this is the best place to begin.`
    : `This course had no pretest questions, so beginning with its fundamentals gives you a safe starting point.`;
  return <div className="s5h-starting-page">
    <header className="s5h-focused-header">
      {returnToProgress?<button className="s5-back-link" onClick={onHome}>&larr; Back to Assessments &amp; tests</button>:<strong>GraphSE-Learn</strong>}
      <div className="s5h-focused-meta">
        <span>{returnToProgress?"Entry pretest result":"Step 2 of 2 · Entry pretest"}</span>
        <div className="s4-theme-switch" aria-label="Theme">
          <button className={theme==="light"?"active":""} onClick={()=>setTheme("light")}>Light</button>
          <button className={theme==="dark"?"active":""} onClick={()=>setTheme("dark")}>Dark</button>
        </div>
      </div>
    </header>
    <main className="s5h-starting-shell">
      <span className="s5h-eyebrow">Pretest complete</span>
      <h1>Here’s where you start</h1>
      <p>This isn’t a grade. Your answers set a starting point in each course, so you can begin where support will help most.</p>

      <section className="s5h-recommended-start">
        <div><span>Recommended first step</span><h2>{recommended.name} · {recommended.unit.title}</h2><p>{reason}</p></div>
        <button onClick={()=>onStart(recommended)}>Start learning →</button>
      </section>

      <section className="s3-card s5h-placement-table" aria-label="Pretest placement by course">
        <header><span>Course</span><span>Pretest</span><span>You’ll start at</span><span/></header>
        {placement.courses.map((course)=><CourseResult course={course} key={course.kaId}/>)}
      </section>

      <div className="s5h-starting-notes">
        <article className="s3-card"><strong>Your answers are locked</strong><p>They’re saved as your starting measurement and cannot be changed.</p></article>
        <article className="s3-card"><strong>The path adapts</strong><p>Every Learn chat and Test updates your mastery and next recommendation.</p></article>
        <article className="s3-card"><strong>Your choice, always</strong><p>Recommendations guide you; every course and concept stays open.</p></article>
      </div>
      <div className="s5h-starting-actions">
        <button className="s4-primary" onClick={()=>onStart(recommended)}>Start with {recommended.unit.title}</button>
        <button className="s4-ghost" onClick={onHome}>{returnToProgress?"Back to Assessments & tests":"Go to my home"}</button>
      </div>
    </main>
  </div>;
}
