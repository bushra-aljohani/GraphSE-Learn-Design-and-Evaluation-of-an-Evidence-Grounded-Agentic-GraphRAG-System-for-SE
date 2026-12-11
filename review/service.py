"""
PHASE 4c - review service. Loads both prioritized queues, resolves every
endpoint's context, and attaches each item's frozen LLM suggestion ONCE at
startup (mirrors retrieval/engine.py's own "cache everything expensive at
init, keep request handling cheap" pattern) - not touched by review/triage.py,
review/context.py, or review/store.py directly; this module is what
api/main.py's /admin/review/* endpoints call.
"""
from __future__ import annotations
from review.context import resolve_endpoints
from review.store import REVIEWERS, load_results, load_suggestions, record_verdict, compute_metrics
from review.triage import load_and_prioritize
from review.loader import load_accepted_edge

def _present(item: dict, tier: str, endpoints: dict, suggestions: dict) -> dict:
    from_ep = endpoints.get(item.get('from_canonical_id'), {})
    to_ep = endpoints.get(item.get('to_canonical_id'), {})
    from_name = from_ep.get('name') or item.get('from_name') or item.get('from') or item.get('from_canonical_id')
    to_name = to_ep.get('name') or item.get('to_name') or item.get('to') or item.get('to_canonical_id')
    suggestion = suggestions.get(item['item_id'])
    return {'item_id': item['item_id'], 'tier': tier, 'type': item.get('type'), 'from': {'id': item.get('from_canonical_id'), 'name': from_name, 'breadcrumb': from_ep.get('breadcrumb'), 'ka_id': from_ep.get('ka_id'), 'definition': from_ep.get('def')}, 'to': {'id': item.get('to_canonical_id'), 'name': to_name, 'breadcrumb': to_ep.get('breadcrumb'), 'ka_id': to_ep.get('ka_id'), 'definition': to_ep.get('def')}, 'support_status': item.get('support_status'), 'confidence': item.get('confidence'), 'source_text_span': item.get('source_text_span'), 'page': item.get('page'), 'rationale': item.get('rationale'), 'centrality': item.get('centrality'), 'section_depth': item.get('section_depth'), 'batch_key': item.get('batch_key'), 'llm_suggestion': {'verdict': suggestion['suggested_verdict'], 'confidence': suggestion['confidence'], 'rationale': suggestion['rationale']} if suggestion else None}

class ReviewService:

    def __init__(self):
        queues = load_and_prioritize()
        all_items = [('verify', it) for it in queues['queue_verify']] + [('judge', it) for it in queues['queue_judge']]
        endpoint_ids = sorted({it[key] for _, it in all_items for key in ('from_canonical_id', 'to_canonical_id') if it.get(key)})
        endpoints = resolve_endpoints(endpoint_ids)
        suggestions = load_suggestions()
        self.items_by_tier: dict[str, list[dict]] = {'verify': [], 'judge': []}
        self.items_by_id: dict[str, dict] = {}
        self.raw_by_id: dict[str, dict] = {}
        for tier, item in all_items:
            presented = _present(item, tier, endpoints, suggestions)
            self.items_by_tier[tier].append(presented)
            self.items_by_id[item['item_id']] = presented
            self.raw_by_id[item['item_id']] = item

    def queue_summary(self) -> dict:
        latest = load_results()
        reviewed_by_reviewer: dict[str, set] = {r: set() for r in REVIEWERS}
        for row in latest:
            if row['reviewer_id'] in reviewed_by_reviewer:
                reviewed_by_reviewer[row['reviewer_id']].add(row['item_id'])
        out = {}
        for tier, items in self.items_by_tier.items():
            ids = {it['item_id'] for it in items}
            out[tier] = {'total': len(items), 'remaining_by_reviewer': {r: len(ids - reviewed_by_reviewer[r]) for r in REVIEWERS}}
        return out

    def get_next(self, tier: str, reviewer_id: str) -> dict | None:
        reviewed = {row['item_id'] for row in load_results() if row['reviewer_id'] == reviewer_id}
        for item in self.items_by_tier.get(tier, []):
            if item['item_id'] not in reviewed:
                return item
        return None

    def get_batch(self, tier: str, reviewer_id: str, max_size: int=8) -> list[dict]:
        """Next un-reviewed batch group: every item sharing the batch_key
        of the first un-reviewed item, so a reviewer clears near-identical
        proposals (same source concept + relation type) together."""
        reviewed = {row['item_id'] for row in load_results() if row['reviewer_id'] == reviewer_id}
        remaining = [it for it in self.items_by_tier.get(tier, []) if it['item_id'] not in reviewed]
        if not remaining:
            return []
        key = remaining[0]['batch_key']
        group = [it for it in remaining if it['batch_key'] == key]
        return group[:max_size]

    def submit(self, *, reviewer_id: str, item_id: str, verdict: str, note: str, edited: dict | None) -> dict:
        if reviewer_id not in REVIEWERS:
            raise ValueError(f'Unknown reviewer_id {reviewer_id!r} - must be one of {REVIEWERS}')
        presented = self.items_by_id.get(item_id)
        if presented is None:
            raise ValueError(f'Unknown item_id {item_id!r}')
        if verdict not in ('accept', 'reject', 'edit'):
            raise ValueError(f'verdict must be accept/reject/edit, got {verdict!r}')
        suggestion = presented.get('llm_suggestion')
        row = record_verdict(reviewer_id=reviewer_id, item_id=item_id, tier=presented['tier'], verdict=verdict, note=note, edited=edited, llm_suggested_verdict=suggestion['verdict'] if suggestion else None, llm_confidence=suggestion['confidence'] if suggestion else None)
        loaded = None
        load_error = None
        if verdict == 'accept':
            raw = self.raw_by_id[item_id]
            try:
                loaded = load_accepted_edge(raw, reviewer_id)
            except ValueError as exc:
                load_error = str(exc)
        return {'result': row, 'loaded': loaded, 'load_error': load_error}

    def metrics(self) -> dict:
        return compute_metrics()
_service: ReviewService | None = None

def get_service() -> ReviewService:
    global _service
    if _service is None:
        _service = ReviewService()
    return _service
