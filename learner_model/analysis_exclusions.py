"""Accounts excluded from every analysis, dashboard or report query (one central list).

- ``s1``: the synthetic test student in the local development database (its records are kept,
  never deleted; researcher decision). ``run-1`` is its test_run record, excluded likewise.
- Test cohorts: participants who joined through a class session opened as a *test* session
  (class QR access, ECD deployment step 2).
"""
from __future__ import annotations
STATIC_EXCLUDED_STUDENT_IDS = frozenset({'s1'})
STATIC_EXCLUDED_RECORD_IDS = frozenset({'run-1'})

def excluded_student_ids(service=None) -> frozenset[str]:
    """Static test accounts plus every member of a test cohort."""
    if service is None:
        from auth.deps import get_auth_service
        service = get_auth_service()
    return STATIC_EXCLUDED_STUDENT_IDS | frozenset(service.test_cohort_student_ids())

def is_excluded(student_id: str, service=None) -> bool:
    return student_id in excluded_student_ids(service)
