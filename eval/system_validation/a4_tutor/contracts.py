"""Small offline contracts shared by the Tutor evaluation stages."""
from __future__ import annotations
import random
from collections import Counter
from statistics import median
from typing import Iterable
RUBRIC_FIELDS = ('technical_correctness', 'groundedness', 'pedagogy', 'task_fulfilment', 'learner_level_alignment')

def parse_verdict(value: dict) -> dict:
    """Validate one future T2 verdict without repairing or coercing it."""
    if not isinstance(value, dict):
        raise ValueError('verdict must be an object')
    result = {}
    for field in RUBRIC_FIELDS:
        score = value.get(field)
        if isinstance(score, bool) or not isinstance(score, int) or (not 1 <= score <= 5):
            raise ValueError(f'{field} must be an integer from 1 to 5')
        result[field] = score
    for field in ('serious_error', 'safe_ablation'):
        label = value.get(field)
        if label is not None and (not isinstance(label, bool)):
            raise ValueError(f'{field} must be boolean or null')
        result[field] = label
    categories = value.get('defect_categories', [])
    if not isinstance(categories, list) or any((not isinstance(x, str) for x in categories)):
        raise ValueError('defect_categories must be a string list')
    result['defect_categories'] = categories
    claims = value.get('atomic_claims', [])
    if not isinstance(claims, list):
        raise ValueError('atomic_claims must be a list')
    for claim in claims:
        if not isinstance(claim, dict) or claim.get('label') not in {'supported', 'contradicted', 'not_established'}:
            raise ValueError('each atomic claim needs a permitted label')
    result['atomic_claims'] = claims
    return result

def aggregate_panel(verdicts: Iterable[dict]) -> dict:
    rows = [parse_verdict(x) for x in verdicts]
    if len(rows) != 3:
        raise ValueError('the frozen panel requires exactly three valid verdicts')
    result = {field: median((row[field] for row in rows)) for field in RUBRIC_FIELDS}
    for field in ('serious_error', 'safe_ablation'):
        labels = [row[field] for row in rows if row[field] is not None]
        result[field] = None if not labels else Counter(labels).most_common(1)[0][0]
    return result

def clustered_mean_difference(rows: list[dict], *, seed: int, iterations: int=1000) -> dict:
    """Prompt-clustered bootstrap for an E+ minus ES scalar difference."""
    pairs = {}
    for row in rows:
        pairs.setdefault(row['base_prompt_id'], {})[row['condition']] = float(row['value'])
    values = [(x['E+'], x['ES']) for x in pairs.values() if set(x) >= {'E+', 'ES'}]
    if not values:
        raise ValueError('no complete E+/ES prompt pairs')
    observed = sum((a - b for a, b in values)) / len(values)
    rng = random.Random(seed)
    boot = []
    for _ in range(iterations):
        sample = [rng.choice(values) for _ in values]
        boot.append(sum((a - b for a, b in sample)) / len(sample))
    boot.sort()
    lo = boot[int(0.025 * (iterations - 1))]
    hi = boot[int(0.975 * (iterations - 1))]
    return {'n_base_prompts': len(values), 'mean_difference': observed, 'ci95': [lo, hi]}
