import React, { useEffect, useState } from "react";
import { fetchRecoveryName, saveRecoveryName } from "./api.js";

// Optional recovery name (ECD deployment step 2b; only rendered when COLLECT_NAMES is on).
// Used only so an admin can find the account and issue a new code; leaving it empty is fine.
export default function RecoveryNameField({ compact = false }) {
  const [name, setName] = useState("");
  const [saved, setSaved] = useState(null); // null = loading, otherwise the stored value
  const [status, setStatus] = useState(null);
  useEffect(() => {
    let cancelled = false;
    fetchRecoveryName().then((r) => { if (!cancelled) { setName(r.name || ""); setSaved(r.name || ""); } })
      .catch(() => { if (!cancelled) setSaved(""); });
    return () => { cancelled = true; };
  }, []);

  async function save(e) {
    e.preventDefault();
    setStatus("saving");
    try {
      const r = await saveRecoveryName(name);
      setSaved(name.trim());
      setStatus(r.has_name ? "Saved." : "Removed.");
    } catch (err) { setStatus(err.message); }
  }

  return <form onSubmit={save} className={compact ? "s6-recovery s6-recovery-compact" : "s6-recovery"}>
    <label htmlFor="recovery-name">Name (optional; only used to recover your account)</label>
    <div className="s6-recovery-row">
      <input id="recovery-name" maxLength={80} value={name} autoComplete="off" disabled={saved === null}
        onChange={(e) => { setName(e.target.value); setStatus(null); }} placeholder="Leave empty if you prefer" />
      <button type="submit" className="s4-ghost" disabled={saved === null || status === "saving" || name.trim() === saved}>
        {status === "saving" ? "Saving…" : "Save"}</button>
    </div>
    {status && status !== "saving" && <small role="status">{status}</small>}
  </form>;
}
