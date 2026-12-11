"""
PHASE 5f - flashcard self-rating and due-card scheduling for student5's
FlashcardsView. Deliberately NOT BKT: a self-reported "Good"/"Easy" tap is
the student's own impression of recall, not a graded, verifiable answer -
mixing it into bkt.update() would let unverified self-report move the same
mastery number the ZPD policy and Test rely on as real evidence. So a
flashcard review is logged to its own table and only ever affects when that
card comes back around, never a student's mastery.

This is a lightweight FIXED-INTERVAL scheduler (a simplified Anki/SM-2-style
ladder: four flat intervals keyed by the rating), not a full spaced-
repetition implementation with per-card ease factors - that's more
machinery than a first flashcard surface needs. Swap record_review()'s
INTERVALS table for a real per-card SM-2 fit later if the flat ladder proves
too coarse; nothing else here would need to change.
"""
from __future__ import annotations
import calendar
import time
from datetime import timedelta
from learner_model.db import get_db
INTERVALS = {'again': timedelta(minutes=10), 'hard': timedelta(days=1), 'good': timedelta(days=3), 'easy': timedelta(days=7)}

def _now_iso() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())

def _iso_to_epoch(ts: str) -> float:
    return calendar.timegm(time.strptime(ts, '%Y-%m-%dT%H:%M:%SZ'))

def record_review(student_id: str, concept_id: str, rating: str) -> str:
    """Logs a self-rated review and schedules the next due date. Returns
    the new due_at (ISO UTC)."""
    if rating not in INTERVALS:
        raise ValueError(f'unknown flashcard rating {rating!r} - expected one of {sorted(INTERVALS)}')
    due_at = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() + INTERVALS[rating].total_seconds()))
    get_db().upsert_flashcard_review(student_id=student_id, concept_id=concept_id, rating=rating, reviewed_at=_now_iso(), due_at=due_at)
    return due_at

def due_concepts(student_id: str, candidates: list[dict]) -> list[dict]:
    """`candidates` is a KA's concept pool (learner_model.policy.
    get_ka_concept_ids), filtered down to cards due now: never reviewed, or
    due_at already in the past. Never-reviewed cards sort first (new
    cards), then by earliest due_at (most overdue first)."""
    reviews = get_db().get_flashcard_reviews(student_id, [c['id'] for c in candidates])
    now = time.time()

    def is_due(c: dict) -> bool:
        r = reviews.get(c['id'])
        return r is None or _iso_to_epoch(r['due_at']) <= now

    def sort_key(c: dict):
        r = reviews.get(c['id'])
        return (0, 0.0) if r is None else (1, _iso_to_epoch(r['due_at']))
    due = [c for c in candidates if is_due(c)]
    due.sort(key=sort_key)
    return due
