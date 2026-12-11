"""Single shared state for the Phase 4 tutoring loop's LangGraph. Each node
below writes to its own, disjoint set of keys (single-writer) - no two
nodes ever write the same field, so there's no merge/conflict logic to
reason about."""
from __future__ import annotations
from typing import Any, Callable, TypedDict

class LearnerState(TypedDict, total=False):
    student_id: str
    ka_id: str
    concept_id: str
    concept_name: str
    candidates: list[dict]
    engine: Any
    answer_provider: Callable[[str, str, list[dict], dict], str]
    just_answered_concept_id: str | None
    just_answered_correct: bool | None
    mode: str
    idempotency_key: str | None
    citations: list[dict]
    subgraph: dict
    mastery_before_turn: float
    lesson: dict
    question: dict
    answer_text: str
    grading: dict
    p_before: float
    p_after: float
    session_id: str
    next_pick: dict
