import React from "react";

const LINE_COLORS = ["#4f8ef7", "#f5a623", "#3fb950", "#e5534b", "#8ab4f8", "#c792ea", "#7ee787"];

// Small, dependency-free SVG line chart: one polyline per concept, X = the
// concept's own attempt index (not wall-clock time - students attempt
// concepts at very different rates, so a shared time axis would squash
// everything into the most recent burst), Y = mastery 0-100%.
export function MasteryLineChart({ series, height = 200 }) {
  const width = 480;
  const padding = { top: 10, right: 12, bottom: 22, left: 32 };
  const innerW = width - padding.left - padding.right;
  const innerH = height - padding.top - padding.bottom;

  const maxPoints = Math.max(1, ...series.map((s) => s.points.length));
  const x = (i) => padding.left + (maxPoints === 1 ? 0 : (i / (maxPoints - 1)) * innerW);
  const y = (p) => padding.top + innerH - p * innerH;

  if (series.length === 0) {
    return <div className="chart-empty">No attempts yet — your first lesson will start this chart.</div>;
  }

  return (
    <svg viewBox={`0 0 ${width} ${height}`} className="chart-svg" role="img" aria-label="Mastery over time per concept">
      {[0, 0.25, 0.5, 0.75, 1].map((f) => (
        <line key={f} x1={padding.left} x2={width - padding.right} y1={y(f)} y2={y(f)} className="chart-gridline" />
      ))}
      {[0, 0.5, 1].map((f) => (
        <text key={f} x={padding.left - 6} y={y(f) + 3} className="chart-axis-label" textAnchor="end">
          {Math.round(f * 100)}%
        </text>
      ))}
      {series.map((s, si) => {
        const color = LINE_COLORS[si % LINE_COLORS.length];
        const d = s.points.map((p, i) => `${i === 0 ? "M" : "L"}${x(i)},${y(p)}`).join(" ");
        return (
          <g key={s.name}>
            <path d={d} fill="none" stroke={color} strokeWidth="2" />
            {s.points.map((p, i) => (
              <circle key={i} cx={x(i)} cy={y(p)} r="2.5" fill={color} />
            ))}
          </g>
        );
      })}
    </svg>
  );
}

export function ChartLegend({ series }) {
  return (
    <div className="chart-legend">
      {series.map((s, i) => (
        <span key={s.name} className="chart-legend-item">
          <i className="chart-legend-swatch" style={{ background: LINE_COLORS[i % LINE_COLORS.length] }} />
          {s.name}
        </span>
      ))}
    </div>
  );
}

// Circular progress ring showing what fraction of a KA's concepts are
// mastered. Plain SVG stroke-dasharray trick, no library.
export function ProgressRing({ fraction, label, size = 96 }) {
  const stroke = 10;
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const offset = c * (1 - Math.max(0, Math.min(1, fraction)));
  return (
    <div className="progress-ring-wrap">
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`}>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--chart-track)" strokeWidth={stroke} />
        <circle
          cx={size / 2} cy={size / 2} r={r} fill="none" stroke="#3fb950" strokeWidth={stroke}
          strokeDasharray={c} strokeDashoffset={offset} strokeLinecap="round"
          transform={`rotate(-90 ${size / 2} ${size / 2})`}
        />
        <text x="50%" y="50%" textAnchor="middle" dominantBaseline="central" className="progress-ring-text">
          {Math.round(fraction * 100)}%
        </text>
      </svg>
      <div className="progress-ring-label muted">{label}</div>
    </div>
  );
}

// Simple attempted-vs-correct grouped bar.
export function AttemptedVsCorrectBar({ attempted, correct, height = 90 }) {
  const width = 160;
  const max = Math.max(attempted, 1);
  const barW = 44;
  const attemptedH = (attempted / max) * (height - 24);
  const correctH = (correct / max) * (height - 24);
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Attempted vs correct">
      <rect x="20" y={height - 20 - attemptedH} width={barW} height={attemptedH} fill="var(--chart-track)" />
      <text x={20 + barW / 2} y={height - 6} textAnchor="middle" className="chart-axis-label">attempted</text>
      <text x={20 + barW / 2} y={height - 24 - attemptedH} textAnchor="middle" className="chart-bar-value">{attempted}</text>

      <rect x={96} y={height - 20 - correctH} width={barW} height={correctH} fill="#3fb950" />
      <text x={96 + barW / 2} y={height - 6} textAnchor="middle" className="chart-axis-label">correct</text>
      <text x={96 + barW / 2} y={height - 24 - correctH} textAnchor="middle" className="chart-bar-value">{correct}</text>
    </svg>
  );
}
