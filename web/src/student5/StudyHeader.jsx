import React from "react";
import { KA_DISPLAY } from "../student3/App.jsx";

export default function StudyHeader({ kaId, mode, detail, onBack, onNavigate }) {
  return <header className="s5h-study-header">
    <button className="s5-back-link" onClick={() => onBack("home")}>&larr; {KA_DISPLAY[kaId]}</button>
    <div className="s5h-study-location"><strong>{mode}</strong>{detail && <span>{detail}</span>}</div>
    <nav aria-label="Study navigation">
      <button onClick={() => onNavigate("home")}>Topic</button>
      <button onClick={() => onNavigate("history")}>History</button>
      <button onClick={() => onNavigate("stats")}>Stats</button>
    </nav>
  </header>;
}
