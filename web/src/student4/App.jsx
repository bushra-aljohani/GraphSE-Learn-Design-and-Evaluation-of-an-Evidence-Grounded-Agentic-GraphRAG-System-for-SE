import React, { useCallback, useEffect, useRef, useState } from "react";
import { createStudent, fetchConcepts, fetchHealth, fetchStudent, startSession } from "./api.js";
import { useTheme } from "../shared/useTheme.js";
import { KAS, KA_DISPLAY, KA_ICON } from "../student3/App.jsx";
import HomeView from "../student3/HomeView.jsx";
import StatsView from "../student3/StatsView.jsx";
import ChatView from "./ChatView.jsx";

export { KAS, KA_DISPLAY, KA_ICON };

// PHASE 5e - student4 reuses student3's Home/Stats views as-is (this phase
// is about session tracking, flashcard mode, full-page chat layout, and
// the thin thinking indicator - not a new Home/Stats redesign). Only the
// tutor experience itself (student3's LessonView) is replaced, with
// ChatView: a full-page running transcript instead of a single boxed card
// that gets replaced each concept - see ChatView.jsx's docstring for why
// that's still ZPD-guided underneath, not free-roam.
export default function App() {
  const [theme, setTheme] = useTheme("graphse-learn-student4-theme");
  const [studentId, setStudentId] = useState("");
  const [activeStudentId, setActiveStudentId] = useState(null);
  const [view, setView] = useState("home"); // home | chat | stats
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
      // PHASE 5e - entering the app is a login/re-entry: always start a
      // fresh session (this doesn't affect mastery/BKT, purely tags
      // whatever the student does next as a new sitting for research).
      await startSession(sid).catch(() => {}); // best-effort - don't block entry on this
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
      <div className="s4-app s4-app-entry">
        <header className="s4-topbar">
          <h1>GraphSE-Learn</h1>
          <ThemeSwitch theme={theme} setTheme={setTheme} />
        </header>
        <form className="s4-entry" onSubmit={handleEnter}>
          <input value={studentId} onChange={(e) => setStudentId(e.target.value)} placeholder="enter a student id (any pseudonym)" />
          <button type="button" className="s4-ghost" onClick={randomId}>Generate id</button>
          <button type="submit" className="s4-primary">Start learning</button>
        </form>
        {error && <div className="s4-error">{error}</div>}
      </div>
    );
  }

  return (
    <div className="s4-app">
      <header className="s4-topbar">
        <h1 className="s4-brand" onClick={() => setView("home")}>GraphSE-Learn</h1>
        <nav className="s4-nav">
          <button className={view === "home" ? "s4-navlink active" : "s4-navlink"} onClick={() => setView("home")}>Home</button>
          <button className={view === "stats" ? "s4-navlink active" : "s4-navlink"} onClick={() => setView("stats")}>Stats</button>
        </nav>
        <div className="s4-topbar-right">
          <span className="s4-muted">{activeStudentId}</span>
          <ThemeSwitch theme={theme} setTheme={setTheme} />
        </div>
      </header>

      {error && <div className="s4-error">{error}</div>}

      <div className={"s4-view-wrap" + (view === "chat" ? " s4-view-wrap-full" : "")}>
        {view === "home" && (
          <HomeView
            studentId={activeStudentId}
            threshold={threshold}
            conceptsByKa={conceptsByKa}
            studentDump={studentDump}
            selectedKa={selectedKa}
            onSelectKa={setSelectedKa}
            onContinue={() => setView("chat")}
            onError={setError}
          />
        )}
        {view === "chat" && (
          <ChatView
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
    </div>
  );
}

function ThemeSwitch({ theme, setTheme }) {
  return (
    <div className="s4-theme-switch">
      <button className={theme === "light" ? "active" : ""} onClick={() => setTheme("light")}>Light</button>
      <button className={theme === "dark" ? "active" : ""} onClick={() => setTheme("dark")}>Dark</button>
    </div>
  );
}
