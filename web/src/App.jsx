import React, { useState } from "react";
import SearchBar from "./components/SearchBar.jsx";
import StageStrip from "./components/StageStrip.jsx";
import SubgraphPanel from "./components/SubgraphPanel.jsx";
import CitationsPanel from "./components/CitationsPanel.jsx";
import NodeDetail from "./components/NodeDetail.jsx";
import { fetchTrace } from "./api.js";

export default function App() {
  const [trace, setTrace] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [selectedNodeId, setSelectedNodeId] = useState(null);
  const [studentId, setStudentId] = useState("");

  async function handleTrace(query) {
    setLoading(true);
    setError(null);
    setSelectedNodeId(null);
    try {
      const data = await fetchTrace(query, studentId);
      setTrace(data);
    } catch (err) {
      setError(err.message);
      setTrace(null);
    } finally {
      setLoading(false);
    }
  }

  const noMatch = trace && trace.subgraph.nodes.length === 0;

  return (
    <div className="app">
      <header>
        <h1>GraphSE-Learn — Query Trace</h1>
        <p className="subtitle">query → matched concepts → subgraph → evidence → citations</p>
      </header>

      <SearchBar onTrace={handleTrace} loading={loading} studentId={studentId} onStudentIdChange={setStudentId} />

      {error && <div className="error-banner">Error: {error}</div>}

      {trace && (
        <>
          <StageStrip stages={trace.stages} />

          {noMatch ? (
            <div className="no-match-banner">
              No concepts matched "{trace.query}" in the pilot graph (KA03 Design, KA04
              Construction, KA05 Testing only). Nothing was fabricated — try a term from
              those knowledge areas, e.g. "coupling", "test oracle", "unit testing".
            </div>
          ) : (
            <div className="main-panels">
              <div className="graph-column">
                <SubgraphPanel
                  subgraph={trace.subgraph}
                  selectedNodeId={selectedNodeId}
                  onSelectNode={setSelectedNodeId}
                />
                <NodeDetail
                  selectedNodeId={selectedNodeId}
                  evidence={trace.stages.stage4_evidence.evidence || []}
                  subgraphNodes={trace.subgraph.nodes}
                />
              </div>
              <CitationsPanel
                citations={trace.citations}
                relevanceOrder={trace.stages.stage3_selection.selected_node_ids}
                selectedNodeId={selectedNodeId}
                onSelectNode={setSelectedNodeId}
              />
            </div>
          )}
        </>
      )}
    </div>
  );
}
