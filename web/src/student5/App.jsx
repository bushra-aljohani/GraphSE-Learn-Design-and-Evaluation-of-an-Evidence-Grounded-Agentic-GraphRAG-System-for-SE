import React, { useCallback, useEffect, useState } from "react";
import { createStudent, fetchCapabilities, fetchConcepts, fetchEntryAssessmentStatus, fetchHealth, fetchStudent, startSession } from "./api.js";
import { useTheme } from "../shared/useTheme.js";
import { KAS, KA_DISPLAY, KA_ICON } from "../student3/App.jsx";
import HomeView from "./HomeView.jsx";
import LearnView from "./LearnView.jsx";
import FlashcardsView from "./FlashcardsView.jsx";
import TestView from "./TestView.jsx";
import EntryScreen from "./EntryScreen.jsx";
import ConceptSidebar from "./ConceptSidebar.jsx";
import PretestView from "./PretestView.jsx";

export { KAS, KA_DISPLAY, KA_ICON };

// PHASE 5f - student5 splits the three study modes into DEDICATED
// full-screen surfaces (view: "learn" | "flashcards" | "test"), each with
// its own layout, instead of student4's single ChatView with a mode toggle
// stacked inside it. What's shared across all three - by design, not by
// accident - lives here in App: one student id/login, one selectedKa, one
// theme (useTheme sets a DOCUMENT-level attribute, so it applies no matter
// which view is mounted), and one backend. Home is the only view with app
// chrome (brand/theme/student id) - Learn/Flashcards/Test are each meant to
// fill the screen, with their own minimal "back to topic" control instead
// (see the mockups this phase was built from).
//
// "Explain this" (Flashcards/Test -> a scoped Learn detour) is rendered as
// an OVERLAY on top of whichever view opened it, rather than a `view`
// switch - that's what lets FlashcardsView/TestView keep their own
// progress (which card/item you were on) untouched while you're away,
// with zero state-lifting: they're simply never unmounted.
export default function App() {
  const [theme, setTheme] = useTheme("graphse-learn-student5-theme");
  const [studentId, setStudentId] = useState("");
  const [activeStudentId, setActiveStudentId] = useState(null);
  const [view, setView] = useState("home"); // home | learn | flashcards | test
  const [homeTab, setHomeTab] = useState("home");
  const [selectedKa, setSelectedKa] = useState(null); // null = topic grid, else topic detail
  const [error, setError] = useState(null);
  const [entering, setEntering] = useState(false);
  const [manualConcept, setManualConcept] = useState(null);
  const [selectedTestRunId, setSelectedTestRunId] = useState(null);

  const [threshold, setThreshold] = useState(0.95);
  const [conceptsByKa, setConceptsByKa] = useState({});
  const [studentDump, setStudentDump] = useState(null);

  // A real pre/post/delayed assessment has no student-facing "start" button
  // yet (there's no study protocol/IRB to gate it behind - see
  // PROJECT_STATUS.md). ?assessment=graded is the entry point for exercising
  // the graded-test guardrail (see TestView.jsx) until that protocol exists.
  const [assessmentMode] = useState(() => {
    try { return new URLSearchParams(window.location.search).get("assessment") === "graded" ? "graded" : "practice"; }
    catch { return "practice"; }
  });

  const [explainOverlay, setExplainOverlay] = useState(null); // null | { conceptId, conceptName, returnTo }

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

  async function handleEnter(e) {
    e.preventDefault();
    const sid = studentId.trim();
    if (!sid) return;
    setError(null);
    setEntering(true);
    try {
      const capabilities = await fetchCapabilities();
      if (capabilities.api_version !== "5h") throw new Error("Student v5 needs backend API 5h. Restart the FastAPI backend, then try again.");
      if (!capabilities.engine_ready) throw new Error("The learning engine is not ready. Check the backend terminal and Neo4j connection.");
      await createStudent(sid);
      await startSession(sid).catch(() => {}); // best-effort, see student4's identical comment
      const entryAssessment = await fetchEntryAssessmentStatus(sid);
      setActiveStudentId(sid);
      setView(entryAssessment.required ? "pretest" : "home");
    } catch (err) {
      setError(err.message);
    } finally {
      setEntering(false);
    }
  }

  function randomId() {
    setStudentId("student-" + Math.random().toString(16).slice(2, 10));
  }

  function switchStudent() {
    setActiveStudentId(null);
    setStudentId("");
    setStudentDump(null);
    setSelectedKa(null);
    setSelectedTestRunId(null);
    setHomeTab("home");
    setView("home");
  }

  function openMode(kaId, mode) {
    setManualConcept(null);
    setSelectedKa(kaId);
    setView(mode);
  }

  function openConcept(kaId, concept) {
    setManualConcept(concept);
    setSelectedKa(kaId);
    setView("learn");
  }

  function backToHome(tab = "home") {
    const destination = typeof tab === "string" ? tab : "home";
    refreshAll(activeStudentId);
    setHomeTab(destination);
    setView("home");
  }

  const refreshProgress = useCallback(() => refreshAll(activeStudentId), [activeStudentId, refreshAll]);

  function openExplain(conceptId, conceptName) {
    setExplainOverlay({ conceptId, conceptName, returnTo: view });
  }

  if (!activeStudentId) {
    return <EntryScreen studentId={studentId} setStudentId={setStudentId} onSubmit={handleEnter} onGenerate={randomId} busy={entering} error={error} theme={theme} setTheme={setTheme} />;
  }

  return (
    <div className="s5-app">
      {error && <div className="s5h-global-error" role="alert"><span>{error}</span><button onClick={()=>setError(null)} aria-label="Dismiss error">&times;</button></div>}

      {view === "home" && (
        <HomeView
          studentId={activeStudentId}
          theme={theme}
          setTheme={setTheme}
          threshold={threshold}
          conceptsByKa={conceptsByKa}
          studentDump={studentDump}
          tab={homeTab}
          onTabChange={setHomeTab}
          selectedKa={selectedKa}
          onSelectKa={setSelectedKa}
          onOpenMode={openMode}
          onOpenConcept={openConcept}
          onError={setError}
          selectedTestRunId={selectedTestRunId}
          onSwitchStudent={switchStudent}
        />
      )}
      {view === "pretest" && <PretestView studentId={activeStudentId} onComplete={()=>backToHome("home")} onError={setError} />}
      {view === "learn" && (
        <div className="s5h-study-layout"><ConceptSidebar title={`${KA_DISPLAY[selectedKa]} concepts`} concepts={conceptsByKa[selectedKa]||[]} mastery={studentDump?.mastery||{}} threshold={threshold} activeId={manualConcept?.id} onSelect={(concept)=>setManualConcept(concept)} /><LearnView threshold={threshold}
          key={`${selectedKa}-${manualConcept?.id||"recommended"}`}
          studentId={activeStudentId}
          kaId={selectedKa}
          initialConcept={manualConcept}
          onBackToHome={backToHome}
          onDone={backToHome}
          onError={setError}
          onProgressChange={refreshProgress}
          onNavigate={backToHome}
        /></div>
      )}
      {view === "flashcards" && (
        <FlashcardsView
          studentId={activeStudentId}
          kaId={selectedKa}
          concepts={conceptsByKa[selectedKa] || []}
          mastery={studentDump?.mastery || {}}
          threshold={threshold}
          onBackToHome={backToHome}
          onError={setError}
          onProgressChange={refreshProgress}
          onNavigate={backToHome}
        />
      )}
      {view === "test" && (
        <TestView
          studentId={activeStudentId}
          kaId={selectedKa}
          testType={assessmentMode}
          onBackToHome={backToHome}
          onExplain={openExplain}
          onError={setError}
          onProgressChange={refreshProgress}
          onNavigate={backToHome}
          onViewProgress={(runId)=>{setSelectedTestRunId(runId);backToHome("stats");}}
        />
      )}

      {explainOverlay && (
        <div className="s5-explain-overlay">
          <LearnView threshold={threshold}
            studentId={activeStudentId}
            kaId={selectedKa}
            scopedConcept={{ id: explainOverlay.conceptId, name: explainOverlay.conceptName }}
            backLabel={explainOverlay.returnTo === "flashcards" ? "Back to card" : "Back to test"}
            onBackToHome={() => setExplainOverlay(null)}
            onError={setError}
          />
        </div>
      )}
    </div>
  );
}
