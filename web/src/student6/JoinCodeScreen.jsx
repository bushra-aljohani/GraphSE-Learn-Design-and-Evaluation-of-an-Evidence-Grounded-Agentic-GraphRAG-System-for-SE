import React, { useState } from "react";
import RecoveryNameField from "./RecoveryNameField.jsx";

// Class QR access (ECD deployment step 2): shown once, right after a scan issued this device a
// personal study code. The code is the identity. An optional recovery name is offered only when
// the server's COLLECT_NAMES flag is on (step 2b); it is stored separately, admin-only.
export default function JoinCodeScreen({ code, cohort, onContinue, collectNames = false }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try { await navigator.clipboard.writeText(code); setCopied(true); } catch { setCopied(false); }
  }
  return <main className="s5h-entry">
    <header className="s5h-entry-nav"><div className="s5h-logo"><span>G</span> GraphSE-Learn</div></header>
    <section className="s5h-entry-main">
      <div className="s5h-entry-card s6-join-card" role="region" aria-label="Your personal study code">
        <span className="s5h-eyebrow">{cohort ? `Class: ${cohort}` : "Your study code"}</span>
        <h2>Save or screenshot this code</h2>
        <p>This is your personal study code. This device will remember you, but you need the code to sign in on
          another device or if you clear your browser.</p>
        <div className="s6-join-code" aria-live="polite">{code}</div>
        <button type="button" className="s4-ghost" onClick={copy}>{copied ? "Copied" : "Copy code"}</button>
        {collectNames && <RecoveryNameField />}
        <p className="s5h-privacy">{collectNames
          ? "The code identifies you as a pseudonym. The optional name is stored separately and used only to recover your account. Do not share your code."
          : "The code identifies you only as a pseudonym. Do not enter your real name anywhere in this app. Do not share your code."}</p>
        <button type="button" className="s4-primary s5h-entry-primary" onClick={onContinue}>I have saved my code - continue</button>
      </div>
    </section>
  </main>;
}
