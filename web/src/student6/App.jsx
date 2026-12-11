import React, { useCallback, useEffect, useMemo, useState } from "react";
import { fetchCapabilities, fetchConcepts, fetchEntryAssessmentStatus, fetchHealth, fetchAuthFeatures, fetchPosttestStatus, fetchStudent, joinClassSession, loginWithStudyCode, logoutStudent, startSession, startV6LearningSession, whoAmI } from "./api.js";
import { useTheme } from "../shared/useTheme.js";
import { KAS, KA_DISPLAY, KA_ICON } from "../student3/App.jsx";
import HomeView from "./HomeView.jsx";
import LearnView from "./LearnView.jsx";
import ConversationLearnView from "./ConversationLearnView.jsx";
import TestView from "./TestView.jsx";
import EntryScreen from "./EntryScreen.jsx";
import JoinCodeScreen from "./JoinCodeScreen.jsx";
import PretestView from "./PretestView.jsx";
import StartingPointView from "./StartingPointView.jsx";

export { KAS, KA_DISPLAY, KA_ICON };

// Student v6 keeps Learn and Test as dedicated full-screen surfaces, each with
// its own layout, instead of student4's single ChatView with a mode toggle
// stacked inside it. What's shared across all three - by design, not by
// accident - lives here in App: one student id/login, one selectedKa, one
// theme (useTheme sets a DOCUMENT-level attribute, so it applies no matter
// which view is mounted), and one backend. Home is the only view with app
// chrome (brand/theme/student id) - Learn/Test are each meant to
// fill the screen, with their own minimal "back to topic" control instead
// (see the mockups this phase was built from).
//
// "Explain this" (Test -> a scoped Learn detour) is rendered as
// an OVERLAY on top of the test view, rather than a `view`
// switch - that's what lets TestView keep its own
// progress (which card/item you were on) untouched while you're away,
// with zero state-lifting: they're simply never unmounted.
// A scan must issue exactly one code and the page must show it: the join request is made once per
// page load and its result is reused (see the load effect in App).
let pendingJoin = null;
function joinOnce(s) {
  if (!pendingJoin || pendingJoin.s !== s) pendingJoin = { s, promise: joinClassSession(s) };
  return pendingJoin.promise;
}

export default function App() {
  const [theme, setTheme] = useTheme("graphse-learn-student6-theme");
  const [studyCode, setStudyCode] = useState("");
  const [activeStudentId, setActiveStudentId] = useState(null);
  const [view, setView] = useState("home"); // home | pretest | starting-point | learn | test | session-assessment
  const [homeTab, setHomeTab] = useState("home");
  const [selectedKa, setSelectedKa] = useState(null); // null = topic grid, else topic detail
  const [error, setError] = useState(null);
  const [entering, setEntering] = useState(false);
  const [manualConcept, setManualConcept] = useState(null);
  const [selectedTestRunId, setSelectedTestRunId] = useState(null);
  const [unitTestConcepts, setUnitTestConcepts] = useState(null); // Course page "Unit test" scoping - see openMode
  const [sessionId,setSessionId]=useState(null);
  const [sessionSummary,setSessionSummary]=useState(null);
  const [entryAssessmentResult,setEntryAssessmentResult]=useState(null);
  const [entryResultReturnToProgress,setEntryResultReturnToProgress]=useState(false);
  const sessionAssessmentConcepts=useMemo(()=>sessionSummary?.assessment_blueprint?.concepts.map((concept)=>({id:concept.concept_id,name:concept.concept_name}))||[],[sessionSummary]);

  const [threshold, setThreshold] = useState(0.95);
  // Class QR access (step 2): a code issued by a scan, a notice, and the remembered-device check.
  const [joinedCode, setJoinedCode] = useState(null);
  const [notice, setNotice] = useState(null);
  const [restoring, setRestoring] = useState(true);
  const [collectNames, setCollectNames] = useState(false); // optional recovery name (step 2b)
  const [posttestAvailable, setPosttestAvailable] = useState(false); // admin-opened post-test (step 5)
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
    fetchAuthFeatures().then((f) => setCollectNames(Boolean(f.collect_names))).catch(() => {});
  }, []);

  const refreshAll = useCallback((sid) => {
    Promise.all(KAS.map((ka) => fetchConcepts(ka))).then((results) => {
      setConceptsByKa(Object.fromEntries(KAS.map((ka, i) => [ka, results[i]])));
    }).catch((e) => setError(e.message));
    fetchStudent(sid).then(setStudentDump).catch(() => setStudentDump(null));
    fetchPosttestStatus(sid).then((s) => setPosttestAvailable(Boolean(s.available))).catch(() => setPosttestAvailable(false));
  }, []);

  useEffect(() => {
    if (activeStudentId) refreshAll(activeStudentId);
  }, [activeStudentId, refreshAll]);

  useEffect(() => {
    if(view!=="starting-point"||!entryResultReturnToProgress)return undefined;
    const returnToAssessmentResults=()=>backToHome("progress-assessments");
    window.addEventListener("popstate",returnToAssessmentResults);
    return()=>window.removeEventListener("popstate",returnToAssessmentResults);
  },[view,entryResultReturnToProgress]);

  async function handleEnter(e) {
    e.preventDefault();
    const code = studyCode.trim();
    if (!code) return;
    setError(null);
    setEntering(true);
    try {
      const capabilities = await fetchCapabilities();
      if (capabilities.api_version !== "6a") throw new Error("Student v6 needs backend API 6a. Restart the FastAPI backend, then try again.");
      if (!capabilities.engine_ready) throw new Error("The learning engine is not ready. Check the backend terminal and Neo4j connection.");
      const { student_id: sid } = await loginWithStudyCode(code);
      await finishSignIn(sid);
    } catch (err) {
      setError(err.status === 401 ? "That study code wasn't recognized. Double-check it and try again."
        : err.status === 429 ? "Too many attempts - please wait a few minutes and try again."
        : err.message);
    } finally {
      setEntering(false);
    }
  }

  async function finishSignIn(sid) {
    const entryAssessment = await fetchEntryAssessmentStatus(sid);
    setActiveStudentId(sid);
    setView(entryAssessment.required ? "pretest" : "home");
  }

  // On load: a class QR link (?s=...) issues one code per device; otherwise a remembered device
  // (valid session cookie) signs straight in through "who am I".
  useEffect(() => {
    let cancelled = false;
    (async () => {
      const s = new URLSearchParams(window.location.search).get("s");
      try {
        if (s) {
          // One join request per page load, shared by every run of this effect (React StrictMode
          // runs effects twice in development); ?s= is removed only once the result is shown.
          const joined = await joinOnce(s);
          if (cancelled) return;
          window.history.replaceState(window.history.state, "", window.location.pathname);
          if (joined.already_signed_in) {
            setNotice("You already have a code on this device, so you are signed in to your existing account.");
            await finishSignIn(joined.student_id);
          } else {
            setJoinedCode({ code: joined.study_code, studentId: joined.student_id, cohort: joined.cohort_label });
          }
        } else {
          const me = await whoAmI();
          if (!cancelled) await finishSignIn(me.student_id);
        }
      } catch (err) {
        if (!cancelled && s) setError(`${err.message} If you already have a code, enter it below.`);
      } finally {
        if (!cancelled) setRestoring(false);
      }
    })();
    return () => { cancelled = true; };
  }, []);

  async function switchStudent() {
    try { await logoutStudent(); } catch { /* best-effort - clearing local state below regardless */ }
    setActiveStudentId(null);
    setStudyCode("");
    setStudentDump(null);
    setSelectedKa(null);
    setSelectedTestRunId(null);
    setUnitTestConcepts(null);
    setSessionId(null);
    setSessionSummary(null);
    setEntryAssessmentResult(null);
    setEntryResultReturnToProgress(false);
    setHomeTab("home");
    setView("home");
  }

  async function ensureLearningSession({forceNew=false}={}) {
    if(sessionId&&!forceNew&&!sessionSummary)return sessionId;
    const platformSession=await startSession(activeStudentId);
    const learningSession=await startV6LearningSession(activeStudentId,platformSession.session_id);
    setSessionId(learningSession.session_id);
    setSessionSummary(null);
    return learningSession.session_id;
  }

  async function openMode(kaId, mode, unitConcepts=null) {
    setManualConcept(null);
    setSelectedKa(kaId);
    setUnitTestConcepts(mode==="test"?unitConcepts:null);
    if(mode==="learn"){
      try{
        await ensureLearningSession({forceNew:Boolean(sessionSummary)});
      }catch(requestError){setError(requestError.message);return;}
    }
    setView(mode);
  }

  async function openConcept(kaId, concept) {
    try{await ensureLearningSession({forceNew:Boolean(sessionSummary)});}
    catch(requestError){setError(requestError.message);return;}
    setManualConcept(concept);
    setSelectedKa(kaId);
    setView("learn");
  }

  function backToHome(tab = "home") {
    const destination = typeof tab === "string" ? tab : "home";
    refreshAll(activeStudentId);
    setHomeTab(destination);
    if(destination === "home") setSelectedKa(null);
    setUnitTestConcepts(null);
    setView("home");
  }

  async function viewEntryPretest(){
    try{
      const status=await fetchEntryAssessmentStatus(activeStudentId);
      if(!status.completed||!status.result)throw new Error("No completed entry pretest is available for this account.");
      const currentState=window.history.state&&typeof window.history.state==="object"?window.history.state:{};
      window.history.pushState({...currentState,graphseView:"entry-pretest-result"},"");
      setEntryAssessmentResult(status.result);
      setEntryResultReturnToProgress(true);
      setView("starting-point");
    }catch(requestError){setError(requestError.message);}
  }

  function closeEntryPretestResult(){
    if(entryResultReturnToProgress&&window.history.state?.graphseView==="entry-pretest-result"){
      window.history.back();
      return;
    }
    backToHome(entryResultReturnToProgress?"progress-assessments":"home");
  }

  const refreshProgress = useCallback(() => refreshAll(activeStudentId), [activeStudentId, refreshAll]);

  function openExplain(conceptId, conceptName) {
    setExplainOverlay({ conceptId, conceptName, returnTo: view });
  }

  if (joinedCode) {
    return <JoinCodeScreen code={joinedCode.code} cohort={joinedCode.cohort} theme={theme} collectNames={collectNames}
      onContinue={async () => { const sid = joinedCode.studentId; setJoinedCode(null); try { await finishSignIn(sid); } catch (err) { setError(err.message); } }} />;
  }

  if (!activeStudentId) {
    if (restoring) return <main className="s5h-entry"><p className="s5h-privacy" style={{ padding: "2rem" }}>Loading…</p></main>;
    return <EntryScreen studyCode={studyCode} setStudyCode={setStudyCode} onSubmit={handleEnter} busy={entering} error={error} theme={theme} setTheme={setTheme} />;
  }

  return (
    <div className="s5-app">
      {error && <div className="s5h-global-error" role="alert"><span>{error}</span><button onClick={()=>setError(null)} aria-label="Dismiss error">&times;</button></div>}
      {notice && <div className="s5h-global-error s6-notice" role="status"><span>{notice}</span><button onClick={()=>setNotice(null)} aria-label="Dismiss">&times;</button></div>}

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
          collectNames={collectNames}
          posttestAvailable={posttestAvailable}
          onOpenPosttest={()=>setView("posttest")}
          onViewPretest={viewEntryPretest}
        />
      )}
      {view === "pretest" && <PretestView
        studentId={activeStudentId}
        onSubmitted={(result)=>{setEntryAssessmentResult(result);setEntryResultReturnToProgress(false);setView("starting-point");}}
        onAlreadyCompleted={()=>backToHome("home")}
        onError={setError}
      />}
      {view === "posttest" && <PretestView
        kind="exit_posttest"
        studentId={activeStudentId}
        onSubmitted={()=>{setPosttestAvailable(false);backToHome("home");}}
        onAlreadyCompleted={()=>backToHome("home")}
        onError={setError}
      />}
      {view === "starting-point" && <StartingPointView
        result={entryAssessmentResult}
        theme={theme}
        setTheme={setTheme}
        returnToProgress={entryResultReturnToProgress}
        onHome={closeEntryPretestResult}
        onStart={(course)=>openConcept(course.kaId,{id:course.unit.concept_id,name:course.unit.concept_name})}
      />}
      {view === "learn" && (
        <ConversationLearnView
          key={`${selectedKa}-${manualConcept?.id||"recommended"}`}
          studentId={activeStudentId}
          sessionId={sessionId}
          kaId={selectedKa}
          initialConcept={manualConcept}
          mastery={studentDump?.mastery||{}}
          threshold={threshold}
          onSelectConcept={(concept)=>setManualConcept(concept)}
          onBackToHome={backToHome}
          onError={setError}
          onFinishSession={(summary)=>{setSessionSummary(summary);setView("session-assessment");}}
          onQuizConcept={(concept)=>openMode(selectedKa,"test",[concept])}
        />
      )}
      {view === "session-assessment" && sessionSummary && (
        <TestView
          studentId={activeStudentId}
          kaId={selectedKa}
          testType="practice"
          conceptsOverride={sessionAssessmentConcepts}
          sourceLearningSessionId={sessionId}
          sessionAssessment
          onBackToHome={()=>backToHome("home")}
          onExplain={openExplain}
          onError={setError}
          onProgressChange={refreshProgress}
          onNavigate={backToHome}
          onViewProgress={(runId)=>{setSelectedTestRunId(runId);backToHome("progress");}}
        />
      )}
      {view === "test" && (
        <TestView
          studentId={activeStudentId}
          kaId={selectedKa}
          testType={assessmentMode}
          conceptsOverride={unitTestConcepts}
          onBackToHome={backToHome}
          onExplain={openExplain}
          onError={setError}
          onProgressChange={refreshProgress}
          onNavigate={backToHome}
          onViewProgress={(runId)=>{setSelectedTestRunId(runId);backToHome("progress");}}
        />
      )}

      {explainOverlay && (
        <div className="s5-explain-overlay">
          <LearnView threshold={threshold}
            studentId={activeStudentId}
            kaId={selectedKa}
            scopedConcept={{ id: explainOverlay.conceptId, name: explainOverlay.conceptName }}
            backLabel="Back to test"
            onBackToHome={() => setExplainOverlay(null)}
            onError={setError}
          />
        </div>
      )}
    </div>
  );
}
