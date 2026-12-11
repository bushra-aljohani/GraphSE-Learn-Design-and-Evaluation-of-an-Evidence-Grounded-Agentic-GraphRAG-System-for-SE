import React, { useEffect, useState } from "react";
import { fetchEvalMetrics } from "./api.js";
import { BarChart } from "../shared/charts.jsx";

const AGENT_ORDER = ["retrieval", "assessment", "tutor"];

function metricValue(rows, agent, metricName) {
  const row = rows.find((r) => r.agent === agent && r.metric_name === metricName);
  return row ? row.metric_value : null;
}

// PHASE 5d - scorecard row: one headline number per agent, so the tab reads
// at a glance instead of requiring a scroll through 3 raw tables first.
// The detailed tables below are unchanged.
function Scorecards({ rows }) {
  const ndcg = metricValue(rows, "retrieval", "ndcg@10");
  const accuracy = metricValue(rows, "assessment", "accuracy");
  const correctness = metricValue(rows, "tutor", "judge_correctness_mean");
  const groundedness = metricValue(rows, "tutor", "judge_groundedness_mean");

  const pct = (v) => (v == null ? "n/a" : `${Math.round(v * 100)}%`);
  const outOf5 = (v) => (v == null ? "n/a" : v.toFixed(2));

  return (
    <div className="eval-scorecards">
      <div className="eval-scorecard">
        <div className="metric-label">Retrieval · nDCG@10</div>
        <div className="metric-value">{pct(ndcg)}</div>
      </div>
      <div className="eval-scorecard">
        <div className="metric-label">Assessment · accuracy</div>
        <div className="metric-value">{pct(accuracy)}</div>
      </div>
      <div className="eval-scorecard">
        <div className="metric-label">Tutor · correctness</div>
        <div className="metric-value">{outOf5(correctness)} <span className="muted">/5</span></div>
      </div>
      <div className="eval-scorecard">
        <div className="metric-label">Tutor · groundedness</div>
        <div className="metric-value">{outOf5(groundedness)} <span className="muted">/5</span></div>
      </div>
    </div>
  );
}

const TUTOR_JUDGE_CRITERIA = ["correctness", "groundedness", "clarity", "pedagogy"];

function TutorJudgeBar({ rows }) {
  const items = TUTOR_JUDGE_CRITERIA
    .map((k) => ({ label: k, value: metricValue(rows, "tutor", `judge_${k}_mean`) }))
    .filter((i) => i.value != null);
  if (items.length === 0) return null;
  return (
    <div className="eval-agent-bar">
      <div className="section-label">Tutor judge scores (of 5)</div>
      <BarChart items={items} formatValue={(v) => v.toFixed(2)} />
    </div>
  );
}

export default function EvalMetricsTab() {
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);

  function refresh() {
    fetchEvalMetrics().then((d) => setRows(d.rows)).catch((e) => setError(e.message));
  }
  useEffect(refresh, []);

  if (error) return <div className="error-banner">Error: {error}</div>;
  if (!rows) return <div className="empty-note">Loading…</div>;

  if (rows.length === 0) {
    return (
      <div className="empty-note">
        No eval results yet - run <code>python eval/run_agent_eval.py</code> (Phase 4b).
      </div>
    );
  }

  const byAgent = {};
  rows.forEach((r) => { (byAgent[r.agent] ||= []).push(r); });
  const agents = [...AGENT_ORDER.filter((a) => byAgent[a]), ...Object.keys(byAgent).filter((a) => !AGENT_ORDER.includes(a))];
  const runId = rows[0]?.run_id;

  return (
    <div className="eval-tab">
      <p className="subtitle">
        Latest eval run per agent (Phase 4b). Run: <code>{runId}</code>{" "}
        <button className="ghost" onClick={refresh}>Refresh</button>
      </p>

      <Scorecards rows={rows} />
      <TutorJudgeBar rows={rows} />
      {agents.map((agent) => (
        <div key={agent} className="eval-agent-block">
          <h3>{agent}</h3>
          <div className="table-scroll">
            <table className="fixed-table">
              <colgroup>
                <col style={{ width: "22%" }} /><col style={{ width: "12%" }} /><col style={{ width: "8%" }} />
                <col style={{ width: "18%" }} /><col style={{ width: "40%" }} />
              </colgroup>
              <thead>
                <tr><th>metric</th><th>value</th><th>n</th><th>dataset</th><th>notes</th></tr>
              </thead>
              <tbody>
                {byAgent[agent].map((r) => (
                  <tr key={r.id}>
                    <td>{r.metric_name}</td>
                    <td>{r.metric_value != null ? r.metric_value : "n/a"}</td>
                    <td>{r.n}</td>
                    <td className="muted">{r.dataset}</td>
                    <td className="muted">{r.notes}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
    </div>
  );
}
