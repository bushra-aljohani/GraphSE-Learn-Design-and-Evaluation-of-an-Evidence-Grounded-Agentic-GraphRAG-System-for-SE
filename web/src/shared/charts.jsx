import React from "react";

const COLORS = ["#4f6ef7", "#f5a623", "#3fb950", "#e5534b", "#8ab4f8", "#c792ea", "#7ee787"];

// Dependency-free SVG line chart. series: [{name, points: number[]}] all on
// a shared 0..yMax scale (auto-computed from the data if yMax isn't given).
// xLabels (optional): one label per point index, drawn along the bottom -
// used for real dates (cost-over-time); omitted for mastery-over-time,
// where X is just "this concept's Nth attempt" (see student3/HomeView.jsx).
export function LineChart({ series, xLabels, yMax, height = 180, formatY = (v) => `${Math.round(v)}`, area = false }) {
  const width = 480;
  const padding = { top: 10, right: 12, bottom: xLabels ? 28 : 20, left: 40 };
  const innerW = width - padding.left - padding.right;
  const innerH = height - padding.top - padding.bottom;

  const maxPoints = Math.max(1, ...series.map((s) => s.points.length));
  const maxVal = yMax ?? Math.max(1e-9, ...series.flatMap((s) => s.points));

  const x = (i) => padding.left + (maxPoints === 1 ? 0 : (i / (maxPoints - 1)) * innerW);
  const y = (v) => padding.top + innerH - (v / maxVal) * innerH;

  if (series.length === 0 || maxPoints === 0) {
    return <div className="chart-empty">Not enough data yet.</div>;
  }

  return (
    <svg viewBox={`0 0 ${width} ${height}`} className="chart-svg" role="img">
      {[0, 0.5, 1].map((f) => (
        <line key={f} x1={padding.left} x2={width - padding.right} y1={y(f * maxVal)} y2={y(f * maxVal)} className="chart-gridline" />
      ))}
      {[0, 0.5, 1].map((f) => (
        <text key={f} x={padding.left - 6} y={y(f * maxVal) + 3} className="chart-axis-label" textAnchor="end">
          {formatY(f * maxVal)}
        </text>
      ))}
      {xLabels && xLabels.map((label, i) => (
        <text key={i} x={x(i)} y={height - 4} className="chart-axis-label" textAnchor="middle">{label}</text>
      ))}
      {series.map((s, si) => {
        const color = COLORS[si % COLORS.length];
        const d = s.points.map((p, i) => `${i === 0 ? "M" : "L"}${x(i)},${y(p)}`).join(" ");
        const areaD = area && s.points.length>1 ? `${d} L${x(s.points.length-1)},${y(0)} L${x(0)},${y(0)} Z` : null;
        return (
          <g key={s.name}>
            {areaD && <path d={areaD} fill={color} opacity="0.12" stroke="none" />}
            <path d={d} fill="none" stroke={color} strokeWidth="2" />
            {s.points.map((p, i) => <circle key={i} cx={x(i)} cy={y(p)} r="2.5" fill={color} />)}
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
          <i className="chart-legend-swatch" style={{ background: COLORS[i % COLORS.length] }} />
          {s.name}
        </span>
      ))}
    </div>
  );
}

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
          cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--success)" strokeWidth={stroke}
          strokeDasharray={c} strokeDashoffset={offset} strokeLinecap="round"
          transform={`rotate(-90 ${size / 2} ${size / 2})`}
        />
        <text x="50%" y="50%" textAnchor="middle" dominantBaseline="central" className="progress-ring-text">
          {Math.round(fraction * 100)}%
        </text>
      </svg>
      {label && <div className="progress-ring-label muted">{label}</div>}
    </div>
  );
}

// Horizontal bar list - reads well for a handful of labeled items (students
// by progress, per-topic progress) without the label-rotation problems a
// vertical bar chart has.
export function HorizontalBars({ items, formatValue = (v) => `${v}`, barColor = "var(--accent)" }) {
  const max = Math.max(1, ...items.map((i) => i.value));
  return (
    <div className="hbar-list">
      {items.map((item) => (
        <div key={item.label} className="hbar-row">
          <span className="hbar-label" title={item.label}>{item.label}</span>
          <div className="hbar-track">
            <div className="hbar-fill" style={{ width: `${(item.value / max) * 100}%`, background: item.color || barColor }} />
          </div>
          <span className="hbar-value muted">{formatValue(item.value, item)}</span>
        </div>
      ))}
      {items.length === 0 && <div className="chart-empty">No data yet.</div>}
    </div>
  );
}

// Small vertical bar chart for a handful of categories (per-agent-step avg
// cost/latency) - simpler than trying to dual-axis cost+latency together.
export function BarChart({ items, formatValue = (v) => `${v}`, height = 140 }) {
  const width = 320;
  const barW = Math.min(56, (width - 20) / Math.max(1, items.length) - 12);
  const max = Math.max(1e-9, ...items.map((i) => i.value ?? 0));
  return (
    <svg viewBox={`0 0 ${width} ${height}`} className="chart-svg" role="img">
      {items.map((item, i) => {
        const h = ((item.value ?? 0) / max) * (height - 34);
        const cx = 16 + i * ((width - 20) / items.length) + barW / 2;
        return (
          <g key={item.label}>
            <rect x={cx - barW / 2} y={height - 20 - h} width={barW} height={h} fill="var(--accent)" rx="3" />
            <text x={cx} y={height - 24 - h} textAnchor="middle" className="chart-bar-value">{formatValue(item.value)}</text>
            <text x={cx} y={height - 6} textAnchor="middle" className="chart-axis-label">{item.label}</text>
          </g>
        );
      })}
      {items.length === 0 && <text x={width / 2} y={height / 2} textAnchor="middle" className="chart-axis-label">no data yet</text>}
    </svg>
  );
}
