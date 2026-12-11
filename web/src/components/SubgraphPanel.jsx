import React, { useMemo, useRef, useEffect, useState } from "react";
import ForceGraph2D from "react-force-graph-2d";

const MASTERY_COLOR = {
  unseen: "#9aa0a6", // grey — every node right now (Phase 4 BKT hook, not wired yet)
  learning: "#f5a623",
  mastered: "#3fb950",
};

const PANEL_HEIGHT = 480;
const STRUCTURAL_TYPES = new Set(["CO_LOCATED", "SEQUENCE_PRECEDES"]);

export default function SubgraphPanel({ subgraph, selectedNodeId, onSelectNode }) {
  const fgRef = useRef();
  const containerRef = useRef();
  const [width, setWidth] = useState(0);

  // ForceGraph2D defaults to window.innerWidth when no width is given, which
  // overflows this panel's actual box (squeezing the citations column) and
  // desyncs its pointer/zoom coordinate math from what's on screen. Measure
  // the real container width instead and keep it in sync on resize.
  useEffect(() => {
    if (!containerRef.current) return;
    const el = containerRef.current;
    const observer = new ResizeObserver((entries) => {
      setWidth(entries[0].contentRect.width);
    });
    observer.observe(el);
    setWidth(el.getBoundingClientRect().width);
    return () => observer.disconnect();
  }, []);

  const graphData = useMemo(() => {
    const nodes = subgraph.nodes.map((n) => ({ ...n }));
    const links = subgraph.edges.map((e) => ({
      source: e.src,
      target: e.dst,
      type: e.type,
      provenance: e.provenance,
    }));
    return { nodes, links };
  }, [subgraph]);

  useEffect(() => {
    if (!fgRef.current) return;
    // Default repulsion is too weak for ~30 nodes — they clump into one ball
    // with edges too short to show a dash pattern. Spread them out.
    fgRef.current.d3Force("charge").strength(-160);
    fgRef.current.d3Force("link").distance(70);
    fgRef.current.d3ReheatSimulation();
  }, [graphData]);

  useEffect(() => {
    if (selectedNodeId && fgRef.current) {
      const node = graphData.nodes.find((n) => n.id === selectedNodeId);
      if (node && node.x !== undefined) {
        fgRef.current.centerAt(node.x, node.y, 400);
      }
    }
  }, [selectedNodeId, graphData]);

  if (!subgraph.nodes.length) {
    return <div className="subgraph-empty">No subgraph — no concepts matched this query.</div>;
  }

  return (
    <div className="subgraph-panel">
      <div className="legend">
        <span><i className="legend-line solid" /> text-supported (RELATED_TO / IMPROVES)</span>
        <span><i className="legend-line dashed" /> structural (CO_LOCATED / SEQUENCE_PRECEDES)</span>
        <span><i className="legend-dot" style={{ background: MASTERY_COLOR.unseen }} /> unseen</span>
        <span><i className="legend-dot" style={{ background: MASTERY_COLOR.learning }} /> learning</span>
        <span><i className="legend-dot" style={{ background: MASTERY_COLOR.mastered }} /> mastered (enter a student id above)</span>
      </div>
      <div ref={containerRef} className="subgraph-canvas-wrap">
        {width > 0 && (
          <ForceGraph2D
            ref={fgRef}
            graphData={graphData}
            width={width}
            height={PANEL_HEIGHT}
            nodeId="id"
            nodeLabel={(n) => `${n.label} (${n.type.join(", ")})${n.page ? ` · p.${n.page}` : ""}`}
            nodeColor={(n) => (n.id === selectedNodeId ? "#4f8ef7" : MASTERY_COLOR[n.mastery] || MASTERY_COLOR.unseen)}
            nodeRelSize={5}
            linkColor={(l) => (STRUCTURAL_TYPES.has(l.type) ? "#c8cdd4" : "#5b6472")}
            linkLineDash={(l) => (STRUCTURAL_TYPES.has(l.type) ? [4, 3] : null)}
            linkWidth={(l) => (STRUCTURAL_TYPES.has(l.type) ? 1.4 : 2)}
            linkDirectionalArrowLength={0}
            onNodeClick={(n) => onSelectNode(n.id)}
            cooldownTicks={100}
            onEngineStop={() => fgRef.current && fgRef.current.zoomToFit(400, 40)}
          />
        )}
      </div>
    </div>
  );
}
