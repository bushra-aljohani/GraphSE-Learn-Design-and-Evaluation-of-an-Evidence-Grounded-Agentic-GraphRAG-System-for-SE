import React, { useMemo, useState } from "react";

// relevanceOrder is stage3_selection.selected_node_ids — already ranked by
// (hop distance from the matched seed, then edge degree) on the backend.
export default function CitationsPanel({ citations, relevanceOrder, selectedNodeId, onSelectNode }) {
  const [sortMode, setSortMode] = useState("alpha");

  const sorted = useMemo(() => {
    if (sortMode === "relevance") {
      const rank = {};
      relevanceOrder.forEach((id, i) => { rank[id] = i; });
      return [...citations].sort(
        (a, b) => (rank[a.node_id] ?? 999) - (rank[b.node_id] ?? 999) || a.page - b.page
      );
    }
    return [...citations].sort(
      (a, b) => a.concept.localeCompare(b.concept) || a.page - b.page
    );
  }, [citations, relevanceOrder, sortMode]);

  if (!citations.length) {
    return <div className="citations-empty">No citations — no concepts matched this query.</div>;
  }

  return (
    <div className="citations-panel">
      <div className="citations-header">
        <h3>Grounded in</h3>
        <div className="sort-toggle">
          <button
            className={sortMode === "alpha" ? "active" : ""}
            onClick={() => setSortMode("alpha")}
          >
            A–Z
          </button>
          <button
            className={sortMode === "relevance" ? "active" : ""}
            onClick={() => setSortMode("relevance")}
          >
            Relevance
          </button>
        </div>
      </div>
      <ul>
        {sorted.map((c, i) => (
          <li
            key={i}
            className={"citation" + (c.node_id === selectedNodeId ? " active" : "")}
            onClick={() => onSelectNode(c.node_id)}
          >
            <div className="citation-ref">{c.source_ref}</div>
            <blockquote>&ldquo;{c.source_text_span}&rdquo;</blockquote>
          </li>
        ))}
      </ul>
    </div>
  );
}
