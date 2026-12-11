"""
Synthetic test student - a stand-in answer source so the adaptive loop can
be run and verified end-to-end without a real person (no IRB/consent
process exists yet - see learner_model.db and PROJECT_STATUS.md Phase 4).

Its "ability" for a concept rises with repeated exposure (simulating
learning from the TutorAgent's lesson), and it produces an actual free-text
answer for AssessmentAgent.grade_answer() to grade for real - a "correct"
draw paraphrases a real cited excerpt, an "incorrect" draw either confuses
the concept with its known contrasting concept (feeding the misconception-
routing test path) or gives a vague non-answer. The REAL grading call
decides correct/incorrect from that text; this class doesn't hand BKT a
pre-baked verdict, it only controls what quality of answer gets submitted.
"""
from __future__ import annotations
import random
from learner_model.policy import find_contrasting_concept

class SyntheticStudent:

    def __init__(self, seed: int=42, base_ability: float=0.3, growth_per_exposure: float=0.2):
        self.rng = random.Random(seed)
        self.exposures: dict[str, int] = {}
        self.base_ability = base_ability
        self.growth_per_exposure = growth_per_exposure

    def answer(self, concept_id: str, concept_name: str, citations: list[dict], name_by_id: dict[str, str]) -> str:
        n = self.exposures.get(concept_id, 0)
        self.exposures[concept_id] = n + 1
        p_correct = min(0.95, self.base_ability + self.growth_per_exposure * n)
        will_be_correct = self.rng.random() < p_correct
        if will_be_correct and citations:
            span = citations[0]['source_text_span']
            return f'I think {concept_name} means: {span}'
        contrast_id = find_contrasting_concept(concept_id)
        if contrast_id and contrast_id in name_by_id:
            return f'I believe {concept_name} is basically the same thing as {name_by_id[contrast_id]}.'
        return f"I'm not totally sure - something about {concept_name} in general testing practice?"
