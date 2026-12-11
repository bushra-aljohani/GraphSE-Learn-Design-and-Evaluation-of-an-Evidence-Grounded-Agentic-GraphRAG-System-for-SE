import React, { useEffect, useState } from "react";
import { fetchAgentActivity } from "./api.js";
import { activityStepLabel } from "./activityLabels.js";

// ref_id is "student_id::concept_id" for tutoring calls - swap the concept
// id half for its display name so this reads like the rest of the admin
// dashboard (no raw CONCEPT::Technique::0624 strings).
function friendlyRefId(refId, conceptNameById) {
  if (!refId || !refId.includes("::")) return refId;
  const [who, conceptId] = refId.split("::").length === 2 ? refId.split("::") : [refId, null];
  if (!conceptId) return refId;
  return `${who} · ${conceptNameById[conceptId] || conceptId}`;
}

function ActivityRow({ row, conceptNameById }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <tr className="expandable-row" onClick={() => setOpen((v) => !v)}>
        <td className="muted">{row.timestamp}</td>
        <td>{activityStepLabel(row.step)}</td>
        <td>{row.latency_ms ? `${Math.round(row.latency_ms)} ms` : "—"}</td>
        <td>{row.cost_usd ? `$${Number(row.cost_usd).toFixed(5)}` : "—"}</td>
        <td className={row.error ? "cell-error" : ""}>{row.error || "ok"}</td>
        <td className="expand-caret">{open ? "▾" : "▸"}</td>
      </tr>
      {open && (
        <tr className="expand-detail-row">
          <td colSpan={6}>
            <div className="expand-detail"><strong>model:</strong> {row.model}</div>
            <div className="expand-detail"><strong>internal step:</strong> {row.step}</div>
            <div className="expand-detail"><strong>ref:</strong> {friendlyRefId(row.ref_id, conceptNameById)}</div>
            {row.notes && <div className="expand-detail"><strong>notes:</strong> {row.notes}</div>}
          </td>
        </tr>
      )}
    </>
  );
}

export default function AgentActivityTab({ conceptNameById = {} }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  function refresh() {
    fetchAgentActivity(100).then(setData).catch((e) => setError(e.message));
  }
  useEffect(refresh, []);

  if (error) return <div className="error-banner">Error: {error}</div>;
  if (!data) return <div className="empty-note">Loading…</div>;

  const { recent, summary } = data;

  return (
    <div className="activity-tab">
      <p className="subtitle">Model-backed tutoring and assessment calls. Click a row for its model, internal step, and reference details.</p>
      <div className="summary-cards">
        <div className="summary-card">
          <div className="metric-label">Calls</div>
          <div className="metric-value">{summary.n_calls}</div>
        </div>
        <div className="summary-card">
          <div className="metric-label">Errors</div>
          <div className="metric-value">{summary.n_errors}</div>
        </div>
        <div className="summary-card">
          <div className="metric-label">Total cost</div>
          <div className="metric-value">${summary.total_cost_usd.toFixed(4)}</div>
        </div>
        <div className="summary-card">
          <div className="metric-label">Avg latency</div>
          <div className="metric-value">{summary.avg_latency_ms != null ? `${Math.round(summary.avg_latency_ms)} ms` : "n/a"}</div>
        </div>
        <button className="ghost" onClick={refresh}>Refresh</button>
      </div>

      <div className="table-scroll">
        <table className="fixed-table">
          <colgroup>
            <col style={{ width: "24%" }} /><col style={{ width: "24%" }} /><col style={{ width: "14%" }} />
            <col style={{ width: "14%" }} /><col style={{ width: "16%" }} /><col style={{ width: "8%" }} />
          </colgroup>
          <thead>
            <tr><th>Time</th><th>Workflow step</th><th>Latency</th><th>Cost</th><th>Status</th><th /></tr>
          </thead>
          <tbody>
            {recent.map((r, i) => (
              <ActivityRow key={i} row={r} conceptNameById={conceptNameById} />
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
