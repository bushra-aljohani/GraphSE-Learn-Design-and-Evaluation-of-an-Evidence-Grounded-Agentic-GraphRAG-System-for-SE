import React from "react";

export default function EntryScreen({ studyCode, setStudyCode, onSubmit, busy, error, theme, setTheme }) {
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
        <p>Enter the study code you were given to sign in - the same code works every time you come back, including for a later session.</p>
        <label htmlFor="study-code">Study code</label>
        <input id="study-code" autoComplete="one-time-code" value={studyCode} onChange={(e) => setStudyCode(e.target.value)} placeholder="e.g. WKPS-P887-NPBD-F89Q" disabled={busy} />
        <button className="s4-primary s5h-entry-primary" disabled={busy || !studyCode.trim()}>{busy ? "Signing you in…" : "Sign in"}</button>
        <p className="s5h-privacy">Your study code identifies you only as a pseudonym. Do not enter your real name anywhere in this app.</p>
        {error && <div className="s4-error" role="alert">{error}</div>}
      </form>
    </section>
  </main>;
}

function ThemeSwitch({ theme, setTheme }) { return <div className="s4-theme-switch"><button type="button" className={theme === "light" ? "active" : ""} onClick={() => setTheme("light")}>Light</button><button type="button" className={theme === "dark" ? "active" : ""} onClick={() => setTheme("dark")}>Dark</button></div>; }
