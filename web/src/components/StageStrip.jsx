import React, { useState } from "react";

const STAGE_DEFS = [
  { key: "stage1_entity_linking", label: "1. Entity Linking", short: "query → matched concepts" },
  { key: "stage2_traversal", label: "2. Traversal", short: "1–2 hop graph expansion" },
  { key: "stage3_selection", label: "3. Selection", short: "rank + trim + mastery gate" },
  { key: "stage4_evidence", label: "4. Evidence", short: "source chunk + verbatim span" },
  { key: "stage5_citations", label: "5. Citations", short: "SWEBOK page + span" },
];

function Stage1Body({ data }) {
  if (!data.matched_concepts.length) {
    return <p className="empty-note">No concepts matched (score ≥ {data.min_score}). Nothing fabricated — try a different term.</p>;
  }
  return (
    <table>
      <thead>
        <tr><th>Concept</th><th>Type</th><th>Cosine score</th></tr>
      </thead>
      <tbody>
        {data.matched_concepts.map((m) => (
          <tr key={m.id}>
            <td>{m.name}</td>
            <td>{m.labels.join(", ")}</td>
            <td>{m.score}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Stage2Body({ data }) {
  if (data.note) return <p className="empty-note">{data.note}</p>;
  const textSupported = data.edges.filter((e) => e.provenance === "text-supported").length;
  const structural = data.edges.filter((e) => e.provenance === "structural").length;
  return (
    <div>
      <p>{data.edges.length} edges within {data.max_hops} hops ({textSupported} text-supported, {structural} structural).</p>
      <ul className="edge-sample">
        {data.edges.slice(0, 12).map((e, i) => (
          <li key={i}>
            <code>{e.from}</code> —<b>{e.type}</b>({e.provenance})→ <code>{e.to}</code>
          </li>
        ))}
        {data.edges.length > 12 && <li>… {data.edges.length - 12} more (see subgraph panel)</li>}
      </ul>
    </div>
  );
}

function Stage3Body({ data, nodeNames }) {
  if (data.note) return <p className="empty-note">{data.note}</p>;
  return (
    <div>
      <p>
        Ranked by <code>{data.ranking}</code>, trimmed to {data.selected_node_ids.length} nodes
        (dropped {data.trimmed_count}). Mastery gate: every node is <code>"unseen"</code> — the
        real per-student mastery model wires in at Phase 4 (BKT); this hook exists so the
        contract doesn't change when it does.
      </p>
    </div>
  );
}

function Stage4Body({ data }) {
  if (data.note) return <p className="empty-note">{data.note}</p>;
  return (
    <ul className="evidence-list">
      {data.evidence.map((e) => (
        <li key={e.node_id}>
          <b>{e.name}</b>
          {e.spans.length === 0 && <span className="empty-note"> — no provenance span</span>}
          {e.spans.slice(0, 1).map((s, i) => (
            <blockquote key={i}>"{s.source_text_span}" <span className="muted">(p.{s.page}, {s.support_status})</span></blockquote>
          ))}
        </li>
      ))}
    </ul>
  );
}

function Stage5Body({ data }) {
  if (data.note) return <p className="empty-note">{data.note}</p>;
  return <p>{data.citations.length} citations — see "Grounded in" panel below.</p>;
}

const BODIES = {
  stage1_entity_linking: Stage1Body,
  stage2_traversal: Stage2Body,
  stage3_selection: Stage3Body,
  stage4_evidence: Stage4Body,
  stage5_citations: Stage5Body,
};

export default function StageStrip({ stages }) {
  const [expanded, setExpanded] = useState("stage1_entity_linking");

  return (
    <div className="stage-strip">
      <div className="stage-tabs">
        {STAGE_DEFS.map((s) => (
          <button
            key={s.key}
            className={"stage-tab" + (expanded === s.key ? " active" : "")}
            onClick={() => setExpanded(expanded === s.key ? null : s.key)}
          >
            <div className="stage-tab-label">{s.label}</div>
            <div className="stage-tab-short">{s.short}</div>
          </button>
        ))}
      </div>
      {expanded && stages[expanded] && (
        <div className="stage-body">
          {(() => {
            const Body = BODIES[expanded];
            return <Body data={stages[expanded]} />;
          })()}
        </div>
      )}
    </div>
  );
}
