"""
PHASE 4c - review result persistence + metrics.

data/review_suggestions.jsonl - one row per item_id, the frozen LLM
    pre-label (written once by scripts/prelabel_review_queue.py, read-only
    from here on). Never applied to anything; purely a display/comparison
    artifact.
data/review_results.jsonl - APPEND-ONLY. One row per (reviewer_id,
    item_id) human verdict. Both reviewers may review the same item (that's
    what makes Cohen's kappa computable) - this file is never overwritten,
    never deduplicated in place; if a reviewer changes their mind, a new
    row is appended and the LATEST row per (reviewer_id, item_id) wins for
    metrics purposes.

validation_queue.jsonl itself is never touched by any function here.

Readiness review item 2: these local JSONL files are NOT durable on a
deployed (Cloud Run) service - restarting it wipes them. record_verdict
also durably logs via learner_model.research_log (no-op locally when
DATABASE_URL isn't set); load_results reads from there INSTEAD OF the
local file whenever DATABASE_URL is set, so the deployed admin review
dashboard reflects reality rather than a perpetually-empty local file -
see that module's docstring. save_suggestion (the frozen LLM pre-label,
purely a display/comparison artifact, never applied to anything) stays
local-only, same as validation_queue.jsonl.
"""
from __future__ import annotations
import json
import time
from pathlib import Path
from learner_model.research_log import is_durable_backend_configured, log_record, query_records
REPO_ROOT = Path(__file__).resolve().parent.parent
SUGGESTIONS_PATH = REPO_ROOT / 'data' / 'review_suggestions.jsonl'
RESULTS_PATH = REPO_ROOT / 'data' / 'review_results.jsonl'
REVIEWERS = ['reviewer_1', 'reviewer_2']

def _now() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())

def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]

def append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as f:
        f.write(json.dumps(row) + '\n')

def load_suggestions() -> dict[str, dict]:
    return {r['item_id']: r for r in read_jsonl(SUGGESTIONS_PATH)}

def save_suggestion(item_id: str, tier: str, suggestion: dict) -> None:
    append_jsonl(SUGGESTIONS_PATH, {'item_id': item_id, 'tier': tier, **suggestion, 'model': None, 'ts': _now()})

def load_results() -> list[dict]:
    if is_durable_backend_configured():
        return list(reversed(query_records('review:result')))
    return read_jsonl(RESULTS_PATH)

def latest_results_by_reviewer_item() -> dict[tuple[str, str], dict]:
    """{(reviewer_id, item_id): latest row} - a later row for the same pair
    overrides an earlier one, without ever deleting the earlier row from disk."""
    latest: dict[tuple[str, str], dict] = {}
    for row in load_results():
        latest[row['reviewer_id'], row['item_id']] = row
    return latest

def reviewed_item_ids(reviewer_id: str) -> set[str]:
    return {item_id for rid, item_id in latest_results_by_reviewer_item() if rid == reviewer_id}

def record_verdict(*, reviewer_id: str, item_id: str, tier: str, verdict: str, note: str, edited: dict | None, llm_suggested_verdict: str | None, llm_confidence: float | None) -> dict:
    row = {'reviewer_id': reviewer_id, 'item_id': item_id, 'tier': tier, 'verdict': verdict, 'note': note, 'edited': edited, 'llm_suggested_verdict': llm_suggested_verdict, 'llm_confidence': llm_confidence, 'ts': _now()}
    append_jsonl(RESULTS_PATH, row)
    log_record('review:result', row)
    return row

def cohens_kappa(pairs: list[tuple[str, str]]) -> float | None:
    """Standard 2-rater Cohen's kappa over a list of (verdict_a, verdict_b)
    pairs on the SAME items. None if fewer than 2 shared items (undefined)."""
    n = len(pairs)
    if n < 2:
        return None
    categories = sorted({v for pair in pairs for v in pair})
    po = sum((1 for a, b in pairs if a == b)) / n
    from collections import Counter
    count_a = Counter((a for a, _ in pairs))
    count_b = Counter((b for _, b in pairs))
    pe = sum((count_a[c] / n * (count_b[c] / n) for c in categories))
    if pe == 1.0:
        return 1.0 if po == 1.0 else 0.0
    return (po - pe) / (1 - pe)

def compute_metrics() -> dict:
    latest = latest_results_by_reviewer_item()
    suggestions = load_suggestions()
    by_item: dict[str, dict[str, str]] = {}
    tier_by_item: dict[str, str] = {}
    for (reviewer_id, item_id), row in latest.items():
        by_item.setdefault(item_id, {})[reviewer_id] = row['verdict']
        tier_by_item[item_id] = row['tier']
    shared_pairs_all = []
    shared_pairs_by_tier: dict[str, list] = {'verify': [], 'judge': []}
    for item_id, verdicts in by_item.items():
        a, b = (verdicts.get(REVIEWERS[0]), verdicts.get(REVIEWERS[1]))
        if a is None or b is None:
            continue
        shared_pairs_all.append((a, b))
        tier = tier_by_item.get(item_id)
        if tier in shared_pairs_by_tier:
            shared_pairs_by_tier[tier].append((a, b))
    kappa_overall = cohens_kappa(shared_pairs_all)
    kappa_by_tier = {tier: cohens_kappa(pairs) for tier, pairs in shared_pairs_by_tier.items()}
    llm_agree = 0
    llm_total = 0
    llm_agree_by_tier = {'verify': [0, 0], 'judge': [0, 0]}
    for (reviewer_id, item_id), row in latest.items():
        if row['verdict'] not in ('accept', 'reject'):
            continue
        sugg = suggestions.get(item_id)
        if not sugg:
            continue
        llm_total += 1
        agree = sugg['suggested_verdict'] == row['verdict']
        if agree:
            llm_agree += 1
        tier = row['tier']
        if tier in llm_agree_by_tier:
            llm_agree_by_tier[tier][1] += 1
            if agree:
                llm_agree_by_tier[tier][0] += 1
    return {'n_verdicts_total': len(latest), 'n_items_reviewed_by_both': len(shared_pairs_all), 'cohens_kappa_overall': kappa_overall, 'cohens_kappa_by_tier': kappa_by_tier, 'llm_agreement_rate': round(llm_agree / llm_total, 4) if llm_total else None, 'llm_agreement_n': llm_total, 'llm_agreement_by_tier': {tier: {'rate': round(a / t, 4) if t else None, 'n': t} for tier, (a, t) in llm_agree_by_tier.items()}}
