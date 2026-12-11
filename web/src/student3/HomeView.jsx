import React, { useEffect, useMemo, useState } from "react";
import { fetchPreview } from "./api.js";
import { LineChart } from "../shared/charts.jsx";
import { KAS, KA_DISPLAY, KA_ICON } from "./App.jsx";

function bucketize(concepts, mastery, threshold) {
  let mastered = 0, learning = 0;
  concepts.forEach((c) => {
    const p = mastery[c.id];
    if (p == null) return;
    if (p >= threshold) mastered++; else learning++;
  });
  return { mastered, learning, total: concepts.length };
}

export default function HomeView({ studentId, threshold, conceptsByKa, studentDump, selectedKa, onSelectKa, onContinue, onError }) {
  const [preview, setPreview] = useState(null);
  const [previewLoading, setPreviewLoading] = useState(false);

  useEffect(() => {
    setPreviewLoading(true);
    fetchPreview(studentId, selectedKa)
      .then(setPreview)
      .catch((e) => onError?.(e.message))
      .finally(() => setPreviewLoading(false));
  }, [studentId, selectedKa, onError]);

  const mastery = studentDump?.mastery || {};

  const overall = useMemo(() => {
    let mastered = 0, learning = 0, total = 0;
    KAS.forEach((ka) => {
      const b = bucketize(conceptsByKa[ka] || [], mastery, threshold);
      mastered += b.mastered; learning += b.learning; total += b.total;
    });
    return { mastered, learning, total, toGo: Math.max(0, total - mastered - learning) };
  }, [conceptsByKa, mastery, threshold]);

  const overallSeries = useMemo(() => {
    const rows = [...(studentDump?.mastery_log || [])].sort((a, b) => new Date(a.ts) - new Date(b.ts));
    return rows.length ? [{ name: "mastery", points: rows.map((r) => r.p_after) }] : [];
  }, [studentDump]);

  const progressPct = overall.total ? overall.mastered / overall.total : 0;

  return (
    <div className="s3-home">
      <div className="s3-card s3-welcome">
        <div className="s3-welcome-text">
          <h2>Welcome back 👋</h2>
          <p className="s3-muted">You've mastered <strong>{overall.mastered}</strong> of <strong>{overall.total}</strong> concepts across the pilot</p>
          <div className="s3-progress-bar"><div className="s3-progress-fill" style={{ width: `${progressPct * 100}%` }} /></div>
        </div>
        <div className="s3-stat-chips">
          <div className="s3-stat-chip mastered">{overall.mastered}<span>mastered</span></div>
          <div className="s3-stat-chip learning">{overall.learning}<span>learning</span></div>
          <div className="s3-stat-chip unseen">{overall.toGo}<span>to go</span></div>
        </div>
      </div>

      <div className="s3-card s3-continue">
        {previewLoading ? (
          <div className="s3-continue-loading">Finding your next concept…</div>
        ) : preview?.concept_id ? (
          <>
            <div className="s3-continue-text">
              <div className="s3-continue-label">Pick up where you left off</div>
              <div className="s3-continue-concept">{preview.name}</div>
              <div className="s3-continue-sub">Recommended next · {KA_DISPLAY[selectedKa]}</div>
            </div>
            <button className="s3-continue-btn" onClick={onContinue}>Continue →</button>
          </>
        ) : (
          <div className="s3-continue-text">
            <div className="s3-continue-label">{KA_DISPLAY[selectedKa]}</div>
            <div className="s3-continue-concept">All caught up for now</div>
            <div className="s3-continue-sub">{preview?.reason || "Nothing left to review right now."}</div>
          </div>
        )}
      </div>

      <div className="s3-section-label">Or choose a topic</div>
      <div className="s3-topics">
        {KAS.map((ka) => {
          const b = bucketize(conceptsByKa[ka] || [], mastery, threshold);
          const pct = b.total ? b.mastered / b.total : 0;
          return (
            <button
              key={ka}
              className={"s3-topic-card" + (ka === selectedKa ? " selected" : "")}
              onClick={() => onSelectKa(ka)}
            >
              <div className="s3-topic-icon">{KA_ICON[ka]}</div>
              <div className="s3-topic-name">{KA_DISPLAY[ka]}</div>
              <div className="s3-muted">{b.total} concepts · {b.mastered} mastered</div>
              <div className="s3-progress-bar small"><div className="s3-progress-fill" style={{ width: `${pct * 100}%` }} /></div>
            </button>
          );
        })}
      </div>

      <div className="s3-card">
        <div className="s3-section-label">Mastery over time</div>
        <LineChart series={overallSeries} yMax={1} formatY={(v) => `${Math.round(v * 100)}%`} />
      </div>
    </div>
  );
}
