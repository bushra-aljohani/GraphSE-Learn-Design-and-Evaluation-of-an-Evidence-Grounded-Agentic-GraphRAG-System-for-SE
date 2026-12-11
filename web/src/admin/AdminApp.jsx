import React, { useEffect, useMemo, useState } from "react";
import ReviewTab from "./ReviewTab.jsx";
import StudentsTab from "./StudentsTab.jsx";
import AgentActivityTab from "./AgentActivityTab.jsx";
import EvalMetricsTab from "./EvalMetricsTab.jsx";
import OverviewTab from "./OverviewTab.jsx";
import AssessmentItemsTab from "./AssessmentItemsTab.jsx";
import AssetEvalTab from "./AssetEvalTab.jsx";
import ClassAccessTab from "./ClassAccessTab.jsx";
import {
  fetchAgentActivity,
  fetchAdminAuthConfig,
  fetchAssessmentItems,
  fetchAssetEvalStatus,
  fetchConcepts,
  fetchMetrics,
  fetchQueueSummary,
  fetchStudents,
} from "./api.js";
import { useTheme } from "../shared/useTheme.js";

const NAV_GROUPS = [
  { label: "Monitor", items: [
    { key: "overview", label: "Overview" },
    { key: "activity", label: "Agent activity", badge: "error" },
    { key: "students", label: "Students", count: "students" },
    { key: "class-access", label: "Class access (QR)" },
  ]},
  { label: "Validation studies", items: [
    { key: "review", label: "1 · Graph relations", count: "graph" },
    { key: "assessment-items", label: "2 · Pretest items", count: "pretest" },
    { key: "asset-eval", label: "3 · Tutor assets", count: "assets" },
  ]},
  { label: "Results", items: [
    { key: "metrics", label: "Eval metrics", count: "eval" },
  ]},
];

const KAS = ["KA03", "KA04", "KA05"];

export default function AdminApp({adminEmail,onSignOut}) {
  const [tab, setTab] = useState("overview");
  const [threshold, setThreshold] = useState(0.95);
  const [theme, setTheme] = useTheme("graphse-learn-admin-theme");
  const [conceptsByKa, setConceptsByKa] = useState({});
  const [cohort, setCohort] = useState("learners");
  const [navCounts, setNavCounts] = useState({});

  useEffect(() => {
    fetchAdminAuthConfig().then((config) => setThreshold(config.mastery_threshold)).catch(() => {});
    Promise.all(KAS.map((ka) => fetchConcepts(ka)))
      .then((results) => setConceptsByKa(Object.fromEntries(KAS.map((ka, index) => [ka, results[index]]))))
      .catch(() => {});
  }, []);

  useEffect(() => {
    let active = true;
    async function loadNavigationCounts() {
      const [students, activity, queues, review, assessment, assets] = await Promise.allSettled([
        fetchStudents(), fetchAgentActivity(100), fetchQueueSummary(), fetchMetrics(),
        fetchAssessmentItems(), fetchAssetEvalStatus(),
      ]);
      if (!active) return;
      const studentRows = students.status === "fulfilled" ? students.value : [];
      const activitySummary = activity.status === "fulfilled" ? activity.value.summary : null;
      const queueSummary = queues.status === "fulfilled" ? queues.value : null;
      const reviewMetrics = review.status === "fulfilled" ? review.value : null;
      const assessmentSummary = assessment.status === "fulfilled" ? assessment.value.summary : null;
      const assetSummary = assets.status === "fulfilled" ? assets.value : null;
      const relationTotal = queueSummary ? (queueSummary.verify?.total || 0) + (queueSummary.judge?.total || 0) : null;
      setNavCounts({
        students: studentRows.length,
        graph: relationTotal == null ? null : `${reviewMetrics?.n_items_reviewed_by_both ?? 0}/${relationTotal}`,
        pretest: assessmentSummary ? `${assessmentSummary.reviewed_by_both}/${assessmentSummary.total}` : null,
        assets: assetSummary ? `${assetSummary.judged_assets}/${assetSummary.assets}` : null,
        eval: "4b",
        errorRate: activitySummary?.n_calls ? `${(100 * activitySummary.n_errors / activitySummary.n_calls).toFixed(1)}% err` : null,
      });
    }
    loadNavigationCounts();
    const timer = window.setInterval(loadNavigationCounts, 30000);
    return () => { active = false; window.clearInterval(timer); };
  }, []);

  const conceptNameById = useMemo(() => {
    const names = {};
    Object.values(conceptsByKa).forEach((list) => list.forEach((concept) => { names[concept.id] = concept.name; }));
    return names;
  }, [conceptsByKa]);

  return (
    <div className="admin-shell">
      <aside className="admin-sidebar">
        <div className="admin-brand">
          <span className="admin-brand-mark">G</span>
          <div><strong>GraphSE-Learn</strong><small>Admin · phase5_demo store</small></div>
        </div>

        <nav className="admin-navigation" aria-label="Admin sections">
          {NAV_GROUPS.map((group) => <section className="admin-nav-group" key={group.label}>
            <h2>{group.label}</h2>
            {group.items.map((item) => {
              const value = item.badge === "error" ? navCounts.errorRate : item.count ? navCounts[item.count] : null;
              return <button key={item.key} className={item.key === tab ? "admin-nav-item active" : "admin-nav-item"} onClick={() => setTab(item.key)}>
                <span>{item.label}</span>
                {value != null && <small className={item.badge === "error" ? "admin-nav-count error" : "admin-nav-count"}>{value}</small>}
              </button>;
            })}
          </section>)}
        </nav>

        <div className="admin-sidebar-footer">
          <div className="admin-signed-in"><span>Signed in</span><strong title={adminEmail}>{adminEmail}</strong><button className="ghost" onClick={onSignOut}>Sign out</button></div>
          <div className="admin-footer-control"><span>Theme</span><div className="theme-switch">
            <button className={theme === "light" ? "active" : ""} onClick={() => setTheme("light")}>Light</button>
            <button className={theme === "dark" ? "active" : ""} onClick={() => setTheme("dark")}>Dark</button>
          </div></div>
          <div className="admin-footer-control"><span>Cohort</span><div className="admin-cohort-switch" title="Filtering is added in Phase 2">
            <button className={cohort === "learners" ? "active" : ""} onClick={() => setCohort("learners")}>Learners</button>
            <button className={cohort === "all" ? "active" : ""} onClick={() => setCohort("all")}>All</button>
          </div></div>
          <p>Account tagging and cohort filtering are configured in Phase 2.</p>
        </div>
      </aside>

      <main className="admin-content">
        <div className="admin-tab-body">
          {tab === "overview" && <OverviewTab />}
          {tab === "students" && <StudentsTab threshold={threshold} conceptNameById={conceptNameById} />}
          {tab === "activity" && <AgentActivityTab conceptNameById={conceptNameById} />}
          {tab === "metrics" && <EvalMetricsTab />}
          {tab === "review" && <ReviewTab />}
          {tab === "assessment-items" && <AssessmentItemsTab />}
          {tab === "asset-eval" && <AssetEvalTab />}
          {tab === "class-access" && <ClassAccessTab />}
        </div>
      </main>
    </div>
  );
}
