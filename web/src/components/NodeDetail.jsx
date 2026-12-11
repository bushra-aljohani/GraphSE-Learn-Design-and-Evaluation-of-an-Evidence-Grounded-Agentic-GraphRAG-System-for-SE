import React from "react";

export default function NodeDetail({ selectedNodeId, evidence, subgraphNodes }) {
  if (!selectedNodeId) {
    return <div className="node-detail empty-note">Click a node in the graph (or a citation below) to see its definition and SWEBOK page.</div>;
  }

  const node = subgraphNodes.find((n) => n.id === selectedNodeId);
  const ev = evidence.find((e) => e.node_id === selectedNodeId);

  if (!node) return null;

  return (
    <div className="node-detail">
      <h4>{node.label} <span className="muted">({node.type.join(", ")})</span></h4>
      {ev && ev.spans.length > 0 ? (
        ev.spans.map((s, i) => (
          <blockquote key={i}>
            "{s.source_text_span}"
            <div className="muted">page {s.page} · {s.support_status} · confidence {s.confidence}</div>
          </blockquote>
        ))
      ) : (
        <p className="empty-note">No provenance span for this node.</p>
      )}
    </div>
  );
}
