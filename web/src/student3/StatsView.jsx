import React, { useMemo } from "react";
import { LineChart, ChartLegend, HorizontalBars } from "../shared/charts.jsx";
import { KAS, KA_DISPLAY } from "./App.jsx";

export default function StatsView({ conceptsByKa, studentDump, threshold }) {
  const mastery = studentDump?.mastery || {};
  const interactions = studentDump?.interactions || [];

  const nameById = useMemo(() => {
    const m = {};
    Object.values(conceptsByKa).forEach((list) => list.forEach((c) => { m[c.id] = c.name; }));
    return m;
  }, [conceptsByKa]);

  const totals = useMemo(() => {
    let total = 0, mastered = 0;
    KAS.forEach((ka) => {
      (conceptsByKa[ka] || []).forEach((c) => {
        total += 1;
        if ((mastery[c.id] ?? 0) >= threshold) mastered += 1;
      });
    });
    return { total, mastered, remaining: total - mastered };
  }, [conceptsByKa, mastery, threshold]);

  const series = useMemo(() => {
    const byConcept = {};
    [...(studentDump?.mastery_log || [])]
      .sort((a, b) => new Date(a.ts) - new Date(b.ts))
      .forEach((row) => { (byConcept[row.concept_id] ||= []).push(row.p_after); });
    return Object.entries(byConcept)
      .map(([id, points]) => ({ name: nameById[id] || "concept", points }))
      .slice(0, 7); // keep the legend readable
  }, [studentDump, nameById]);

  const perTopic = KAS.map((ka) => {
    const concepts = conceptsByKa[ka] || [];
    const masteredCount = concepts.filter((c) => (mastery[c.id] ?? 0) >= threshold).length;
    return { label: KA_DISPLAY[ka], value: masteredCount, color: "var(--accent)" };
  });

  const attempted = interactions.length;
  const correct = interactions.filter((i) => i.correct).length;

  return (
    <div className="s3-stats">
      <div className="s3-card s3-stats-summary">
        <div className="s3-stat-chips">
          <div className="s3-stat-chip mastered">{totals.mastered}<span>learned</span></div>
          <div className="s3-stat-chip unseen">{totals.remaining}<span>remaining</span></div>
          <div className="s3-stat-chip learning">{attempted}<span>attempted</span></div>
          <div className="s3-stat-chip mastered">{correct}<span>correct</span></div>
        </div>
      </div>

      <div className="s3-card">
        <div className="s3-section-label">Mastery over time (top concepts)</div>
        <LineChart series={series} yMax={1} formatY={(v) => `${Math.round(v * 100)}%`} />
        <ChartLegend series={series} />
      </div>

      <div className="s3-card">
        <div className="s3-section-label">Progress by topic</div>
        <HorizontalBars items={perTopic} formatValue={(v) => `${v} mastered`} />
      </div>
    </div>
  );
}
