import React, { useEffect, useState } from "react";
import { fetchOverview } from "./api.js";
import { LineChart, HorizontalBars } from "../shared/charts.jsx";
import { activityStepLabel } from "./activityLabels.js";

export default function OverviewTab() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  function refresh() {
    fetchOverview().then(setData).catch((e) => setError(e.message));
  }
  useEffect(refresh, []);

  if (error) return <div className="error-banner">Error: {error}</div>;
  if (!data) return <div className="empty-note">Loading…</div>;

  const costSeries = [{ name: "cost ($)", points: data.cost_over_time.map((d) => d.cost) }];
  const costLabels = data.cost_over_time.map((d) => d.date.slice(5)); // MM-DD

  return (
    <div className="overview-tab">
      <p className="subtitle">
        Project-wide numbers from the student store + <code>data/cost_ledger.csv</code>.
        <button className="ghost" onClick={refresh}>Refresh</button>
      </p>

      <div className="overview-cards">
        <div className="overview-card">
          <div className="metric-label">Students</div>
          <div className="metric-value">{data.n_students}</div>
        </div>
        <div className="overview-card">
          <div className="metric-label">Avg cost / turn</div>
          <div className="metric-value">{data.avg_cost_per_turn_usd != null ? `$${data.avg_cost_per_turn_usd}` : "n/a"}</div>
        </div>
        <div className="overview-card">
          <div className="metric-label">Total spend (project)</div>
          <div className="metric-value">${data.total_cost_usd}</div>
        </div>
        <div className="overview-card">
          <div className="metric-label">Avg agent latency</div>
          <div className="metric-value">{data.avg_latency_ms != null ? `${Math.round(data.avg_latency_ms)} ms` : "n/a"}</div>
        </div>
      </div>

      <div className="overview-charts">
        <div className="overview-chart-card">
          <div className="section-label">Cost over time (all categories)</div>
          <LineChart series={costSeries} xLabels={costLabels} formatY={(v) => `$${v.toFixed(2)}`} />
        </div>
        <div className="overview-chart-card">
          <div className="section-label">Avg cost per agent step (Tutoring)</div>
          <HorizontalBars
            items={data.per_agent_step.map((s) => ({ label: activityStepLabel(s.step), value: s.avg_cost_usd || 0 }))}
            formatValue={(v) => `$${v.toFixed(4)}`}
          />
        </div>
        <div className="overview-chart-card">
          <div className="section-label">Students by progress (concepts mastered)</div>
          <HorizontalBars
            items={data.students_by_progress.map((s) => ({ label: s.student_id, value: s.mastered }))}
            formatValue={(v) => `${v} mastered`}
          />
        </div>
      </div>
    </div>
  );
}
