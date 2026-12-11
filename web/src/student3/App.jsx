import React, { useCallback, useEffect, useRef, useState } from "react";
import { createStudent, fetchConcepts, fetchHealth, fetchStudent } from "./api.js";
import { useTheme } from "../shared/useTheme.js";
import HomeView from "./HomeView.jsx";
import LessonView from "./LessonView.jsx";
import StatsView from "./StatsView.jsx";

export const KAS = ["KA03", "KA04", "KA05"];
export const KA_DISPLAY = { KA03: "Software Design", KA04: "Software Construction", KA05: "Software Testing" };
export const KA_ICON = { KA03: "▦", KA04: "🔧", KA05: "🐛" };

export default function App() {
  const [theme, setTheme] = useTheme("graphse-learn-student3-theme");
  const [studentId, setStudentId] = useState("");
  const [activeStudentId, setActiveStudentId] = useState(null);
  const [view, setView] = useState("home"); // home | lesson | stats
  const [selectedKa, setSelectedKa] = useState("KA05");
  const [error, setError] = useState(null);

  const [threshold, setThreshold] = useState(0.6);
  const [conceptsByKa, setConceptsByKa] = useState({});
  const [studentDump, setStudentDump] = useState(null);

  useEffect(() => {
    fetchHealth().then((h) => setThreshold(h.mastery_threshold)).catch(() => {});
  }, []);

  const refreshAll = useCallback((sid) => {
    Promise.all(KAS.map((ka) => fetchConcepts(ka))).then((results) => {
      setConceptsByKa(Object.fromEntries(KAS.map((ka, i) => [ka, results[i]])));
    }).catch((e) => setError(e.message));
    fetchStudent(sid).then(setStudentDump).catch(() => setStudentDump(null));
  }, []);

  useEffect(() => {
    if (activeStudentId) refreshAll(activeStudentId);
  }, [activeStudentId, refreshAll]);

  // Pick up where they left off: default the selected topic to the KA of
  // the student's most recent interaction, if any - runs once real data
  // for BOTH studentDump and conceptsByKa has arrived, then never again
  // (so it doesn't fight with the student manually picking a topic card).
  const autoSelectedRef = useRef(false);
  useEffect(() => {
    if (autoSelectedRef.current) return;
    if (!studentDump || Object.keys(conceptsByKa).length === 0) return;
    const last = studentDump.interactions?.[studentDump.interactions.length - 1];
    if (last) {
      for (const [ka, concepts] of Object.entries(conceptsByKa)) {
        if (concepts.some((c) => c.id === last.concept_id)) { setSelectedKa(ka); break; }
      }
    }
    autoSelectedRef.current = true;
  }, [studentDump, conceptsByKa]);

  async function handleEnter(e) {
    e.preventDefault();
    const sid = studentId.trim();
    if (!sid) return;
    setError(null);
    try {
      await createStudent(sid);
      setActiveStudentId(sid);
      setView("home");
    } catch (err) {
      setError(err.message);
    }
  }

  function randomId() {
    setStudentId("student-" + Math.random().toString(16).slice(2, 10));
  }

  if (!activeStudentId) {
    return (
      <div className="s3-app">
        <header className="s3-topbar">
          <h1>GraphSE-Learn</h1>
          <ThemeSwitch theme={theme} setTheme={setTheme} />
        </header>
        <form className="s3-entry" onSubmit={handleEnter}>
          <input value={studentId} onChange={(e) => setStudentId(e.target.value)} placeholder="enter a student id (any pseudonym)" />
          <button type="button" className="s3-ghost" onClick={randomId}>Generate id</button>
          <button type="submit" className="s3-primary">Start learning</button>
        </form>
        {error && <div className="s3-error">{error}</div>}
      </div>
    );
  }

  return (
    <div className="s3-app">
      <header className="s3-topbar">
        <h1 className="s3-brand" onClick={() => setView("home")}>GraphSE-Learn</h1>
        <nav className="s3-nav">
          <button className={view === "home" ? "s3-navlink active" : "s3-navlink"} onClick={() => setView("home")}>Home</button>
          <button className={view === "stats" ? "s3-navlink active" : "s3-navlink"} onClick={() => setView("stats")}>Stats</button>
        </nav>
        <div className="s3-topbar-right">
          <span className="s3-muted">{activeStudentId}</span>
          <ThemeSwitch theme={theme} setTheme={setTheme} />
        </div>
      </header>

      {error && <div className="s3-error">{error}</div>}

      {view === "home" && (
        <HomeView
          studentId={activeStudentId}
          threshold={threshold}
          conceptsByKa={conceptsByKa}
          studentDump={studentDump}
          selectedKa={selectedKa}
          onSelectKa={setSelectedKa}
          onContinue={() => setView("lesson")}
          onError={setError}
        />
      )}
      {view === "lesson" && (
        <LessonView
          studentId={activeStudentId}
          kaId={selectedKa}
          onDone={() => { refreshAll(activeStudentId); setView("home"); }}
          onError={setError}
        />
      )}
      {view === "stats" && (
        <StatsView
          conceptsByKa={conceptsByKa}
          studentDump={studentDump}
          threshold={threshold}
        />
      )}
    </div>
  );
}

function ThemeSwitch({ theme, setTheme }) {
  return (
    <div className="s3-theme-switch">
      <button className={theme === "light" ? "active" : ""} onClick={() => setTheme("light")}>Light</button>
      <button className={theme === "dark" ? "active" : ""} onClick={() => setTheme("dark")}>Dark</button>
    </div>
  );
}
