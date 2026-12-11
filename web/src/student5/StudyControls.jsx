import React from "react";

export function CompletedTurn({ name, children }) {
  return <details className="s5-history-row">
    <summary><span aria-hidden="true">✓</span> {name}<span className="s5-history-hint">View turn</span></summary>
    {children}
  </details>;
}

export function McqOptions({ options, selectedOption, disabled, onSelect }) {
  if (!Array.isArray(options) || options.length < 2) return <div className="s5h-inline-error" role="alert"><strong>This question uses an older format.</strong><span>Restart the backend, then retry this question. Your progress has not been changed.</span></div>;
  return <div className="s5-options" role="group" aria-label="Answer options">
    {options.map((option, i) => <button key={option.id} className="s5-option" aria-pressed={selectedOption === option.id} disabled={disabled} onClick={() => onSelect(option.id)}><strong>{String.fromCharCode(65 + i)}.</strong><span>{option.text}</span></button>)}
  </div>;
}

export function TestExplainAction({ graded, onExplain }) {
  return <div className="s5-explain-row">
    <button className="s4-ghost s5-explain-btn" disabled={graded} onClick={onExplain}>Explain this →</button>
    {graded && <span className="s5-explain-disabled-note">Not available during a graded assessment</span>}
  </div>;
}
