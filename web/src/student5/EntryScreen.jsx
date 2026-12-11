import React from "react";

export default function EntryScreen({ studentId, setStudentId, onSubmit, onGenerate, busy, error, theme, setTheme }) {
  return <main className="s5h-entry">
    <header className="s5h-entry-nav"><div className="s5h-logo"><span>G</span> GraphSE-Learn</div><ThemeSwitch theme={theme} setTheme={setTheme} /></header>
    <section className="s5h-entry-main">
      <div className="s5h-entry-copy">
        <span className="s5h-eyebrow">Software engineering, connected</span>
        <h1>Learn concepts through the relationships that make them meaningful.</h1>
        <p>Explore SWEBOK-grounded lessons, practice with adaptive questions, and see your understanding grow concept by concept.</p>
        <div className="s5h-entry-features"><span>◈ Source-grounded lessons</span><span>◎ Adaptive learning path</span><span>↗ Progress you can revisit</span></div>
      </div>
      <form className="s5h-entry-card" onSubmit={onSubmit}>
        <div className="s5h-entry-card-icon">→</div><h2>Continue your learning</h2>
        <p>Use your anonymous study ID to return to your progress.</p>
        <label htmlFor="student-id">Student ID</label>
        <input id="student-id" autoComplete="username" value={studentId} onChange={(e) => setStudentId(e.target.value)} placeholder="e.g. student-a84f19" disabled={busy} />
        <button className="s4-primary s5h-entry-primary" disabled={busy || !studentId.trim()}>{busy ? "Opening your workspace…" : "Continue learning"}</button>
        <button type="button" className="s5h-text-button" onClick={onGenerate} disabled={busy}>Create an anonymous ID</button>
        <p className="s5h-privacy">Your ID is a pseudonym. Do not enter your real name.</p>
        {error && <div className="s4-error" role="alert">{error}</div>}
      </form>
    </section>
  </main>;
}

function ThemeSwitch({ theme, setTheme }) { return <div className="s4-theme-switch"><button type="button" className={theme === "light" ? "active" : ""} onClick={() => setTheme("light")}>Light</button><button type="button" className={theme === "dark" ? "active" : ""} onClick={() => setTheme("dark")}>Dark</button></div>; }
