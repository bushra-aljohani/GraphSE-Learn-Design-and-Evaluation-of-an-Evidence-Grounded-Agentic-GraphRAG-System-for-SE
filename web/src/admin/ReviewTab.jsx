import React, { useCallback, useEffect, useState } from "react";
import { fetchBatch, fetchMetrics, fetchNext, fetchQueueSummary, submitVerdict } from "./api.js";

const REVIEWERS = ["reviewer_1", "reviewer_2"];

function ConceptBlock({ label, concept }) {
  if (!concept) return null;
  return (
    <div className="concept-block">
      <div className="concept-label">{label}</div>
      <div className="concept-name">{concept.name}</div>
      <div className="concept-breadcrumb muted">{concept.breadcrumb || "(no breadcrumb on file)"}</div>
      {concept.definition?.span && (
        <blockquote className="concept-def">
          &ldquo;{concept.definition.span}&rdquo;
          <div className="muted">p.{concept.definition.page}</div>
        </blockquote>
      )}
    </div>
  );
}
function SuggestionBadge({ suggestion }) {
  if (!suggestion) return <span className="suggestion-badge none">No AI suggestion on file</span>;
  return (
    <div className={"suggestion-badge " + suggestion.verdict}>
      <div className="suggestion-header">
        AI suggestion (not a decision): <strong>{suggestion.verdict}</strong> &middot; confidence {suggestion.confidence.toFixed(2)}
      </div>
      <div className="suggestion-rationale">{suggestion.rationale}</div>
    </div>
  );
}

function VerdictButtons({ onDecide, disabled }) {
  const [editing, setEditing] = useState(false);
  const [note, setNote] = useState("");

  if (editing) {
    return (
      <div className="verdict-edit">
        <textarea
          placeholder="Correction note (what is wrong or what this should say)"
          value={note}
          onChange={(event) => setNote(event.target.value)}
        />
        <div className="verdict-buttons">
          <button disabled={disabled} onClick={() => onDecide("edit", note)}>Submit edit note</button>
          <button className="ghost" onClick={() => setEditing(false)}>Cancel</button>
        </div>
      </div>
    );
  }

  return (
    <div className="verdict-buttons">
      <button className="accept" disabled={disabled} onClick={() => onDecide("accept", "")}>Accept</button>
      <button className="reject" disabled={disabled} onClick={() => onDecide("reject", "")}>Reject</button>
      <button className="ghost" disabled={disabled} onClick={() => setEditing(true)}>Edit + note</button>
    </div>
  );
}

function ReviewCard({ item, onDecide, busy }) {
  return (
    <div className="review-card">
      <div className="review-card-header">
        <span className="type-badge">{item.type}</span>
        <span className="muted">{item.item_id} &middot; centrality {item.centrality} &middot; depth {item.section_depth}</span>
      </div>
      <div className="concept-pair">
        <ConceptBlock label="FROM" concept={item.from} />
        <div className="relation-arrow">&rarr; {item.type} &rarr;</div>
        <ConceptBlock label="TO" concept={item.to} />
      </div>

      {item.tier === "verify" ? (
        <div className="claim-block">
          <div className="claim-label">Claim to verify (source text, p.{item.page})</div>
          <blockquote>&ldquo;{item.source_text_span}&rdquo;</blockquote>
        </div>
      ) : (
        <div className="claim-block">
          <div className="claim-label">Proposing model rationale (no direct source span exists)</div>
          <blockquote>{item.rationale}</blockquote>
        </div>
      )}

      <SuggestionBadge suggestion={item.llm_suggestion} />
      <VerdictButtons disabled={busy} onDecide={(verdict, note) => onDecide(item.item_id, verdict, note)} />
    </div>
  );
}

function BatchGroup({ items, onDecide, busy }) {
  if (!items.length) return null;
  return (
    <div className="batch-group">
      <div className="batch-group-header">
        Related group: {items.length} relationships from <strong>{items[0].from.name}</strong> ({items[0].type})
      </div>
      <p className="muted">Review each relationship separately. No decision is applied automatically.</p>
      {items.map((item) => (
        <div key={item.item_id} className="batch-item">
          <div className="batch-item-summary">
            {item.from.name} &rarr; {item.to.name}
            <SuggestionBadge suggestion={item.llm_suggestion} />
          </div>
          <VerdictButtons disabled={busy} onDecide={(verdict, note) => onDecide(item.item_id, verdict, note)} />
        </div>
      ))}
    </div>
  );
}

function MetricsPanel({ metrics, onRefresh }) {
  if (!metrics) return null;
  return (
    <div className="metrics-panel">
      <div className="metrics-header">
        <h3>Agreement metrics</h3>
        <button className="ghost" onClick={onRefresh}>Refresh</button>
      </div>
      <div className="metrics-grid">
        <div>
          <div className="metric-label">Cohen's kappa (both reviewers, overall)</div>
          <div className="metric-value">{metrics.cohens_kappa_overall ?? "n/a (need at least 2 shared items)"}</div>
        </div>
        <div>
          <div className="metric-label">Kappa &mdash; evidence queue</div>
          <div className="metric-value">{metrics.cohens_kappa_by_tier?.verify ?? "n/a"}</div>
        </div>
        <div>
          <div className="metric-label">Kappa &mdash; claim queue</div>
          <div className="metric-value">{metrics.cohens_kappa_by_tier?.judge ?? "n/a"}</div>
        </div>
        <div>
          <div className="metric-label">LLM suggestion versus human verdict</div>
          <div className="metric-value">
            {metrics.llm_agreement_rate != null ? (metrics.llm_agreement_rate * 100).toFixed(1) + "%" : "n/a"} (n={metrics.llm_agreement_n})
          </div>
        </div>
      </div>
    </div>
  );
}
export default function ReviewTab() {
  const [reviewerId, setReviewerId] = useState(REVIEWERS[0]);
  const [tier, setTier] = useState("verify");
  const [mode, setMode] = useState("single");
  const [queueSummary, setQueueSummary] = useState(null);
  const [currentItem, setCurrentItem] = useState(null);
  const [batchItems, setBatchItems] = useState([]);
  const [metrics, setMetrics] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [loadWarning, setLoadWarning] = useState(null);

  const refreshSummary = useCallback(() => {
    fetchQueueSummary().then(setQueueSummary).catch((e) => setError(e.message));
  }, []);
  const refreshMetrics = useCallback(() => {
    fetchMetrics().then(setMetrics).catch((e) => setError(e.message));
  }, []);

  const loadNext = useCallback(() => {
    setError(null);
    if (mode === "single") {
      fetchNext(tier, reviewerId).then((d) => setCurrentItem(d.item)).catch((e) => setError(e.message));
    } else {
      fetchBatch(tier, reviewerId).then((d) => setBatchItems(d.items)).catch((e) => setError(e.message));
    }
  }, [tier, reviewerId, mode]);

  useEffect(() => { refreshSummary(); refreshMetrics(); }, [refreshSummary, refreshMetrics]);
  useEffect(() => { loadNext(); }, [loadNext]);

  async function handleDecide(itemId, verdict, note) {
    setBusy(true);
    setError(null);
    setLoadWarning(null);
    try {
      const res = await submitVerdict({ reviewerId, itemId, verdict, note });
      if (res.load_error) setLoadWarning(`Verdict recorded, but nothing was loaded into Neo4j: ${res.load_error}`);
      refreshSummary();
      refreshMetrics();
      loadNext();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  const tierSummary = queueSummary?.[tier];
  const verifySummary = queueSummary?.verify;
  const judgeSummary = queueSummary?.judge;
  const totalItems = (verifySummary?.total || 0) + (judgeSummary?.total || 0);
  const reviewerRemaining =
    (verifySummary?.remaining_by_reviewer?.[reviewerId] || 0) +
    (judgeSummary?.remaining_by_reviewer?.[reviewerId] || 0);
  const reviewedByBoth = metrics?.n_items_reviewed_by_both ?? "—";
  const kappa = metrics?.cohens_kappa_overall;
  const llmAgreement = metrics?.llm_agreement_rate;
  const queueTitle = tier === "verify" ? "Verify source support" : "Judge proposed claims";
  const queueHelp = tier === "verify"
    ? "Check whether the cited source text supports the relationship shown below."
    : "Decide whether this proposed graph relationship is valid when no direct source span exists.";

  return (
    <div className="review-tab">
      <div className="review-page-heading">
        <div>
          <h2>Graph Relationship Review</h2>
          <p className="subtitle">The LLM suggests a label. Human reviewers make every final decision independently.</p>
        </div>
        <button className="ghost" onClick={() => { refreshSummary(); refreshMetrics(); loadNext(); }}>Refresh</button>
      </div>

      <div className="review-scope-note">
        <strong>This is the graph-validation study.</strong>
        <span>
          It is separate from the entry pretest in Assessment Items. There are {totalItems} unique
          graph relationships, and each reviewer independently reviews every relationship:
          {totalItems * REVIEWERS.length} decisions for a complete two-reviewer dataset.
        </span>
      </div>

      <div className="assessment-summary review-summary">
        <div><b>{totalItems}</b><span>Unique graph relationships</span></div>
        <div><b>{reviewerRemaining}</b><span>Still to review by {reviewerId}</span></div>
        <div><b>{reviewedByBoth}</b><span>Reviewed by both</span></div>
        <div><b>{kappa == null ? "—" : Number(kappa).toFixed(2)}</b><span>Cohen's kappa</span></div>
        <div><b>{llmAgreement == null ? "—" : (llmAgreement * 100).toFixed(1) + "%"}</b><span>LLM–human agreement</span></div>
      </div>

      {error && <div className="error-banner">Error: {error}</div>}
      {loadWarning && <div className="error-banner load-warning">{loadWarning}</div>}

      <div className="review-workspace">
        <aside className="review-queue-panel">
          <section>
            <div className="review-panel-label">Reviewer</div>
            <div className="review-segmented-control">
              {REVIEWERS.map((reviewer) => (
                <button
                  key={reviewer}
                  className={reviewer === reviewerId ? "active" : ""}
                  onClick={() => setReviewerId(reviewer)}
                >
                  {reviewer.replace("_", " ")}
                </button>
              ))}
            </div>
          </section>

          <section>
            <div className="review-panel-label">Review queue</div>
            {[
              ["verify", "Verify source spans", "Direct evidence is available", verifySummary],
              ["judge", "Judge proposed claims", "No direct evidence span", judgeSummary],
            ].map(([value, title, description, summary]) => {
              const remaining = summary?.remaining_by_reviewer?.[reviewerId] || 0;
              return (
                <button
                  key={value}
                  className={"review-queue-choice " + (tier === value ? "active" : "")}
                  onClick={() => setTier(value)}
                >
                  <strong>{title}</strong>
                  <span>{description}</span>
                  <small>{remaining} remaining of {summary?.total || 0}</small>
                </button>
              );
            })}
          </section>

          <section>
            <div className="review-panel-label">Display</div>
            <div className="review-segmented-control">
              <button className={mode === "single" ? "active" : ""} onClick={() => setMode("single")}>One item</button>
              <button className={mode === "batch" ? "active" : ""} onClick={() => setMode("batch")}>Related group</button>
            </div>
            <p className="review-display-help">
              One item shows complete evidence for one decision. Related group shows similar
              relationships together, but every relationship still requires its own decision.
            </p>
          </section>

          <details className="review-metrics-details">
            <summary>Agreement details</summary>
            <MetricsPanel metrics={metrics} onRefresh={refreshMetrics} />
          </details>
        </aside>

        <main className="review-focus-panel">
          <div className="review-focus-heading">
            <div>
              <span className="type-badge">{tier === "verify" ? "Evidence review" : "Claim review"}</span>
              <h3>{queueTitle}</h3>
              <p>{queueHelp}</p>
            </div>
            {tierSummary && (
              <div className="review-position">
                <strong>{tierSummary.remaining_by_reviewer?.[reviewerId] || 0}</strong>
                <span>remaining</span>
              </div>
            )}
          </div>

          {mode === "single" ? (
            currentItem ? (
              <ReviewCard item={currentItem} onDecide={handleDecide} busy={busy} />
            ) : (
              <div className="empty-note">Nothing left in this queue for {reviewerId}.</div>
            )
          ) : batchItems.length ? (
            <BatchGroup items={batchItems} onDecide={handleDecide} busy={busy} />
          ) : (
            <div className="empty-note">Nothing left in this queue for {reviewerId}.</div>
          )}
        </main>
      </div>
    </div>
  );
}
