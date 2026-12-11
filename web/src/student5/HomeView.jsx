import React, { useEffect, useMemo, useState } from "react";
import { fetchPreview, flashcardsDue } from "./api.js";
import { KAS, KA_DISPLAY, KA_ICON } from "../student3/App.jsx";
import StatsView from "./StatsView.jsx";
import { LineChart } from "../shared/charts.jsx";
import HistoryView from "./HistoryView.jsx";

// PHASE 5f - the one shared Home: a topic picker, and for the chosen topic,
// three entry cards into the dedicated Learn/Flashcards/Test surfaces (see
// App.jsx). This is the only screen with persistent app chrome (brand,
// theme switch, student id) - the three study surfaces are each meant to
// fill the screen with their own minimal header instead.
function bucketize(concepts, mastery, threshold) {
  let mastered = 0, learning = 0;
  concepts.forEach((c) => {
    const p = mastery[c.id];
    if (p == null) return;
    if (p >= threshold) mastered++; else learning++;
  });
  return { mastered, learning, total: concepts.length };
}

export default function HomeView({
  studentId, theme, setTheme, threshold, conceptsByKa, studentDump, selectedKa, onSelectKa, onOpenMode, onOpenConcept, onError, tab, onTabChange, selectedTestRunId, onSwitchStudent,
}) {
  const mastery = studentDump?.mastery || {};
  const [preview, setPreview] = useState(null);
  const lastInteraction = [...(studentDump?.interactions || [])].sort((a, b) => b.ts.localeCompare(a.ts) || b.id - a.id)[0];
  const resumeKa = KAS.find((ka) => (conceptsByKa[ka] || []).some((c) => c.id === lastInteraction?.concept_id)) || KAS[0];
  useEffect(() => {
    let cancelled = false;
    setPreview(null);
    fetchPreview(studentId, resumeKa).then((d) => { if (!cancelled) setPreview(d); }).catch((e) => { if (!cancelled) onError?.(e.message); });
    return () => { cancelled = true; };
  }, [studentId, resumeKa, studentDump, onError]);
  const chart = useMemo(() => {
    const ids = new Set(Object.values(conceptsByKa).flat().map((c) => c.id));
    const latest = {};
    const points = [], labels = [];
    [...(studentDump?.mastery_log || [])].sort((a, b) => a.ts.localeCompare(b.ts) || a.id - b.id).forEach((r) => {
      if (!ids.has(r.concept_id)) return;
      latest[r.concept_id] = r.p_after;
      points.push(Object.values(latest).reduce((a, b) => a + b, 0) / Object.keys(latest).length);
      labels.push(new Date(r.ts).toLocaleDateString());
    });
    return { series: points.length ? [{ name: "Average recorded mastery", points }] : [], labels: labels.map((v, i) => i === 0 || i === labels.length - 1 ? v : "") };
  }, [studentDump, conceptsByKa]);

  const overall = useMemo(() => {
    let mastered = 0, learning = 0, total = 0;
    KAS.forEach((ka) => {
      const b = bucketize(conceptsByKa[ka] || [], mastery, threshold);
      mastered += b.mastered; learning += b.learning; total += b.total;
    });
    return { mastered, learning, total, toGo: Math.max(0, total - mastered - learning) };
  }, [conceptsByKa, mastery, threshold]);

  return (
    <div className="s5-home">
      <header className="s4-topbar">
        <h1 className="s4-brand" onClick={() => { onTabChange("home"); onSelectKa(null); }}>GraphSE-Learn</h1>
        <nav className="s5-nav" aria-label="Student navigation">
          {["home", "history", "stats"].map((name) => <button key={name} aria-current={tab === name ? "page" : undefined} onClick={() => onTabChange(name)}>{name[0].toUpperCase() + name.slice(1)}</button>)}
        </nav>
        <div className="s4-topbar-right">
          <button className="s5h-student-switch" onClick={onSwitchStudent} title="Use another student ID"><span>{studentId}</span><small>Switch student</small></button>
          <div className="s4-theme-switch">
            <button className={theme === "light" ? "active" : ""} onClick={() => setTheme("light")}>Light</button>
            <button className={theme === "dark" ? "active" : ""} onClick={() => setTheme("dark")}>Dark</button>
          </div>
        </div>
      </header>

      <div className="s5-home-wrap">
        {tab === "stats" ? <><h2>Your progress</h2><StatsView conceptsByKa={conceptsByKa} studentDump={studentDump} threshold={threshold} onOpenConcept={onOpenConcept} selectedTestRunId={selectedTestRunId} /></> : tab === "history" ? <HistoryView studentId={studentId} conceptsByKa={conceptsByKa} onOpenConcept={onOpenConcept} /> : selectedKa == null ? (
          <>
            <div className="s3-card s3-welcome">
              <div className="s3-welcome-text"><h2>Welcome back</h2><p className="s3-muted">Your software engineering learning journey</p></div>
              <div className="s3-stat-chips">
                <div className="s3-stat-chip mastered">{overall.mastered}<span>mastered</span></div>
                <div className="s3-stat-chip learning">{overall.learning}<span>learning</span></div>
                <div className="s3-stat-chip unseen">{overall.toGo}<span>to go</span></div>
              </div>
            </div>
            <div className="s3-card s3-continue">
              <div className="s3-continue-text"><div className="s3-continue-label">Continue where you left off</div><div className="s3-continue-concept">{preview?.name || (preview ? "All caught up for now" : "Finding your next concept…")}</div><div className="s3-continue-sub">{KA_DISPLAY[resumeKa]}</div></div>
              {preview?.concept_id && <button className="s3-continue-btn" onClick={() => onOpenMode(resumeKa, "learn")}>Continue →</button>}
            </div>
            <TopicGrid conceptsByKa={conceptsByKa} mastery={mastery} threshold={threshold} overall={overall} onSelectKa={onSelectKa} />
            <div className="s3-card"><h3>Mastery over time</h3><LineChart series={chart.series} xLabels={chart.labels} yMax={1} formatY={(v) => `${Math.round(v * 100)}%`} /><p className="s4-muted">Average across concepts with recorded answers at each point.</p></div>
          </>
        ) : (
          <TopicDetail
            studentId={studentId}
            kaId={selectedKa}
            concepts={conceptsByKa[selectedKa] || []}
            mastery={mastery}
            threshold={threshold}
            onBack={() => onSelectKa(null)}
            onOpenMode={onOpenMode}
            onError={onError}
          />
        )}
      </div>
    </div>
  );
}

function TopicGrid({ conceptsByKa, mastery, threshold, overall, onSelectKa }) {
  const pct = overall.total ? overall.mastered / overall.total : 0;
  return (
    <>
      <div className="s5-summary-line">
        <span>You've mastered <strong>{overall.mastered}</strong> of <strong>{overall.total}</strong> concepts across the pilot</span>
        <div className="s3-progress-bar small"><div className="s3-progress-fill" style={{ width: `${pct * 100}%` }} /></div>
      </div>
      <div className="s5-section-label">Your topics</div>
      <div className="s3-topics">
        {KAS.map((ka) => {
          const b = bucketize(conceptsByKa[ka] || [], mastery, threshold);
          const p = b.total ? b.mastered / b.total : 0;
          return (
            <button key={ka} className="s3-topic-card" onClick={() => onSelectKa(ka)}>
              <div className="s3-topic-icon">{KA_ICON[ka]}</div>
              <div className="s3-topic-name">{KA_DISPLAY[ka]}</div>
              <div className="s3-muted">{b.total} concepts · {b.mastered} mastered</div>
              <div className="s3-progress-bar small"><div className="s3-progress-fill" style={{ width: `${p * 100}%` }} /></div>
            </button>
          );
        })}
      </div>
    </>
  );
}

function TopicDetail({ studentId, kaId, concepts, mastery, threshold, onBack, onOpenMode, onError }) {
  const [preview, setPreview] = useState(null);
  const [due, setDue] = useState(null);

  useEffect(() => {
    setPreview(null);
    setDue(null);
    fetchPreview(studentId, kaId).then(setPreview).catch((e) => onError?.(e.message));
    flashcardsDue(studentId, kaId).then(setDue).catch((e) => onError?.(e.message));
  }, [studentId, kaId, onError]);

  const b = bucketize(concepts, mastery, threshold);
  const pct = b.total ? b.mastered / b.total : 0;
  const dueCount = due?.count ?? null;

  return (
    <>
      <button className="s5-back-link" onClick={onBack}>&larr; All topics</button>

      <div className="s5-topic-summary">
        <div className="s5-topic-summary-text">
          <h2>{KA_DISPLAY[kaId]}</h2>
          <p className="s4-muted">{b.total} concepts &middot; {b.mastered} mastered{dueCount != null ? ` · ${dueCount} due for review` : ""}</p>
          <div className="s3-progress-bar"><div className="s3-progress-fill" style={{ width: `${pct * 100}%` }} /></div>
        </div>
        <div className="s5-mastered-badge">
          <div className="s5-mastered-pct">{Math.round(pct * 100)}%</div>
          <div className="s5-mastered-label">mastered</div>
        </div>
      </div>

      <div className="s5-section-label">Choose how you want to study</div>
      <div className="s5-mode-grid">
        <button className="s5-mode-card recommended" onClick={() => onOpenMode(kaId, "learn")}>
          <span className="s5-mode-ribbon">Recommended</span>
          <div className="s5-mode-icon">&#128172;</div>
          <div className="s5-mode-title">Learn</div>
          <p className="s5-mode-desc">Chat with the tutor. It teaches one concept at a time, adapts to what you know, and answers your questions.</p>
          <div className="s5-mode-cta">
            {preview?.concept_id ? <>Continue: {preview.name} &rarr;</> : preview ? "All caught up &rarr;" : "Loading…"}
          </div>
        </button>

        <button className="s5-mode-card" onClick={() => onOpenMode(kaId, "flashcards")}>
          <div className="s5-mode-icon">&#127183;</div>
          <div className="s5-mode-title">Flashcards</div>
          <p className="s5-mode-desc">Flip through concepts, rate your recall. Cards you find hard come back sooner.</p>
          <div className="s5-mode-cta good">{dueCount != null ? `${dueCount} card${dueCount === 1 ? "" : "s"} due →` : "Loading…"}</div>
        </button>

        <button className="s5-mode-card" onClick={() => onOpenMode(kaId, "test")}>
          <div className="s5-mode-icon">&#128203;</div>
          <div className="s5-mode-title">Test</div>
          <p className="s5-mode-desc">Check how much stuck with a graded quiz. Separate questions from the lessons.</p>
          <div className="s5-mode-cta danger">Take a 10-question test &rarr;</div>
        </button>
      </div>
      <p className="s5-mode-footnote">Each mode opens its own screen &middot; your progress is shared across all three</p>
    </>
  );
}
