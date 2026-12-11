import React, { useEffect, useState } from "react";

// PHASE 5e - thin inline "thinking" indicator. The backend runs each phase
// as ONE HTTP call (POST /tutor/start covers retrieve+tutor+question-gen;
// POST /tutor/answer covers grade+bkt+pick-next) - there's no SSE/streaming
// to report real step boundaries mid-call, so this cycles through the
// labels that call is actually doing while it's in flight, same honest
// approximation v1's full ACTIVITY_STEPS panel already uses (see
// web/src/student/StudentApp.jsx) - just rendered as one collapsing line
// here instead of a whole side panel. The full stepped panel stays in the
// v1/debug view only, per the phase spec.
export function useCyclingLabel(labels, running, intervalMs = 550) {
  const [label, setLabel] = useState(labels[0] || "");
  useEffect(() => {
    if (!running || labels.length === 0) return;
    let i = 0;
    setLabel(labels[0]);
    const id = setInterval(() => {
      i = Math.min(i + 1, labels.length - 1);
      setLabel(labels[i]);
    }, intervalMs);
    return () => clearInterval(id);
  }, [running, labels, intervalMs]);
  return label;
}

export default function ThinkingIndicator({ labels, running }) {
  const label = useCyclingLabel(labels, running);
  if (!running) return null;
  return (
    <div className="s4-thinking">
      <span className="s4-thinking-dot" />
      <span className="s4-thinking-dot" />
      <span className="s4-thinking-dot" />
      {label}…
    </div>
  );
}
