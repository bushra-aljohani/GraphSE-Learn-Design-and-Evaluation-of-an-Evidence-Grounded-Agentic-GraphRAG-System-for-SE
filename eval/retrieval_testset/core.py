"""Pure contracts, fixed protocol and deterministic sampling (no model imports)."""
from __future__ import annotations
from dataclasses import asdict, dataclass
import hashlib
import json
import random
import re
import unicodedata
VERSION = 'retrieval-testset-v1'
KAS = ('KA03', 'KA04', 'KA05')
TYPES = ('T1', 'T2', 'T3', 'T4')
SYSTEMS = ('hybrid', 'embedding', 'bm25')

def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)

def digest(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()

def text_hash(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()

def normalized(text):
    value = unicodedata.normalize('NFKC', text).casefold()
    value = ''.join((c for c in value if unicodedata.category(c) != 'Cf'))
    return ' '.join(re.findall('[^\\W_]+', value, flags=re.UNICODE))

def name_leaks(query, names):
    folded = ' ' + normalized(query) + ' '
    return sorted({name for name in names if normalized(name) and ' ' + normalized(name) + ' ' in folded})

@dataclass(frozen=True)
class Candidate:
    ka: str
    concept_ids: tuple[str, ...]
    names: tuple[str, ...]
    sentence: str
    sources: tuple[dict, ...]

    @property
    def id(self):
        return digest(asdict(self))

    def validate(self):
        if len(self.concept_ids) not in (1, 2) or len(set(self.concept_ids)) != len(self.concept_ids):
            raise ValueError('A source has one concept, or two distinct comparison concepts')
        if not self.sentence.strip() or not self.names or len(self.sources) != len(self.concept_ids):
            raise ValueError('Missing sentence, names/aliases or source locators')
        for source in self.sources:
            if source['sentence_sha256'] != text_hash(self.sentence):
                raise ValueError('Source sentence hash mismatch')
            if source['concept_id'] not in self.concept_ids or not source['sentence_id']:
                raise ValueError('Source concept/sentence identity mismatch')
        if {s['concept_id'] for s in self.sources} != set(self.concept_ids):
            raise ValueError('Every target requires a sentence locator')

def make_slots(seed=20261018, oos_kas=('KA01', 'KA07')):
    """Approved integer allocation: 16/32 in-scope and 2/4 OOS.

    Four seeded KA/type cells get 2 dev, all others 1. Each type has 4 dev;
    KA dev margins are 6,5,5. Each of two sampled OOS KAs has 1 dev/2 heldout.
    """
    rng = random.Random(seed)
    kas, types = (list(KAS), list(TYPES))
    rng.shuffle(kas)
    rng.shuffle(types)
    extra = {(kas[i % 3], t) for i, t in enumerate(types)}
    rows = []
    for ka in KAS:
        for kind in TYPES:
            order = list(range(4))
            rng.shuffle(order)
            dev = set(order[:1 + ((ka, kind) in extra)])
            for i in range(4):
                rows.append(dict(query_id=f'Q-{ka}-{kind}-{i + 1}', ka=ka, type=kind, split='development' if i in dev else 'heldout', in_scope=True))
    if len(set(oos_kas)) != 2 or set(oos_kas).intersection(KAS):
        raise ValueError('Exactly two non-pilot KAs required')
    for ka in sorted(oos_kas):
        dev = rng.randrange(3)
        for i in range(3):
            rows.append(dict(query_id=f'Q-OOS-{ka}-{i + 1}', ka=ka, type='OOS', split='development' if i == dev else 'heldout', in_scope=False))
    return rows

def sample_plan(candidates, seed=20261018, excluded=(), pilot_names=()):
    """Seeded source queues fixed before generation; resampling consumes queues.

    Sampling units are (source sentence, target concept set). Concepts can have
    several source sentences; no unrequested concept-disjoint split is imposed.
    Cross-split concept/source overlap is reported separately.
    """
    excluded = set(excluded)
    catalog = {}
    for candidate in candidates:
        candidate.validate()
        if not excluded.intersection(candidate.concept_ids):
            catalog[candidate.id] = asdict(candidate)
    available = sorted({c['ka'] for c in catalog.values()} - set(KAS))
    if len(available) < 2:
        raise ValueError('Two eligible out-of-scope KAs are required')
    oos_kas = sorted(random.Random(f'{seed}:oos-kas').sample(available, 2))
    rows = []
    for slot in make_slots(seed, oos_kas):
        eligible = sorted((key for key, c in catalog.items() if c['ka'] == slot['ka'] and len(c['concept_ids']) == (2 if slot['type'] == 'T3' else 1)))
        random.Random(f"{seed}:{slot['query_id']}").shuffle(eligible)
        rows.append({**slot, 'candidate_queue': eligible})
    body = dict(schema_version=VERSION, seed=seed, slots=rows, candidates=catalog, excluded_concepts=sorted(excluded), allocation_status='approved_2026-10-18', pilot_names=sorted({normalized(n) for n in pilot_names if normalized(n)}), oos_kas=oos_kas, allocation_table=[dict(ka=ka, type=t, development=sum((s['ka'] == ka and s['type'] == t and (s['split'] == 'development') for s in rows)), heldout=sum((s['ka'] == ka and s['type'] == t and (s['split'] == 'heldout') for s in rows))) for ka, t in sorted({(s['ka'], s['type']) for s in rows})])
    return {**body, 'plan_sha256': digest(body)}

def validate_plan(plan):
    if digest({k: v for k, v in plan.items() if k != 'plan_sha256'}) != plan['plan_sha256']:
        raise ValueError('Plan integrity mismatch')
    expected = {s['query_id']: s for s in make_slots(plan['seed'], plan['oos_kas'])}
    structural = plan.get('structural_shortfall')
    if structural:
        removed = {qid for qid, s in expected.items() if s['ka'] == 'KA04' and s['type'] == 'T3'}
        if structural.get('query_ids') != sorted(removed) or structural.get('reason') != 'KA04 G2 has no single sentence contrasting two named KA04 concepts' or plan.get('generator_prompt_version') not in ('retrieval-query-v1.1', 'retrieval-query-v1.2'):
            raise ValueError('Unapproved structural shortfall')
        target_ids = set(expected) - removed
        review = plan.get('review_shortfall')
        if review:
            if review.get('query_id') != 'Q-KA03-T3-2' or review.get('reason') != 'source does not contrast its two gold concepts; no unused same-cell source remains' or review.get('original_plan_sha256') != '6765e402499d4fc702120568d7b5e71249a1cfe967dc2ae6e722225abc1e8926' or (plan.get('replacement_gate_version') != 'retrieval-replacement-gates-v1.2.1'):
                raise ValueError('Unapproved review shortfall')
            target_ids.remove('Q-KA03-T3-2')
        size, dev, heldout = (49, 16, 33) if review else (50, 17, 33)
        if len(target_ids) != size or sum((expected[q]['split'] == 'development' for q in target_ids)) != dev or sum((expected[q]['split'] == 'heldout' for q in target_ids)) != heldout:
            raise ValueError('Structural allocation mismatch')
    else:
        target_ids = set(expected)
    if len(plan['slots']) != len(target_ids) or {s['query_id'] for s in plan['slots']} != target_ids:
        raise ValueError(f'Expected {len(target_ids)} distinct fixed slots')
    allocation = {(r['ka'], r['type']): (r['development'], r['heldout']) for r in plan['allocation_table']}
    counted = {(ka, kind): (sum((s['ka'] == ka and s['type'] == kind and (s['split'] == 'development') for s in plan['slots'])), sum((s['ka'] == ka and s['type'] == kind and (s['split'] == 'heldout') for s in plan['slots']))) for ka, kind in {(s['ka'], s['type']) for s in plan['slots']}}
    if allocation != counted:
        raise ValueError('Allocation table does not match fixed slots')
    for slot in plan['slots']:
        if {k: slot[k] for k in expected[slot['query_id']]} != expected[slot['query_id']]:
            raise ValueError('Fixed stratum/split altered')
        for key in slot['candidate_queue']:
            c = Candidate(**plan['candidates'][key])
            c.validate()
            if c.id != key or c.ka != slot['ka'] or len(c.concept_ids) != (2 if slot['type'] == 'T3' else 1):
                raise ValueError('Candidate identity/stratum altered')
            if set(c.concept_ids).intersection(plan['excluded_concepts']):
                raise ValueError('Excluded development concept in source queue')
    return plan

def known_gold(queries):
    return {q['query_id']: {c: 1 for c in q['concept_ids']} for q in queries if q['in_scope']}

def overlap_report(queries):
    sets = {}
    for side in ('development', 'heldout'):
        selected = [q for q in queries if q['split'] == side]
        sets[side] = (set((c for q in selected for c in q['concept_ids'])), set((s['sentence_sha256'] for q in selected for s in q['sources'])))
    return dict(shared_concepts=sorted(sets['development'][0] & sets['heldout'][0]), shared_sentence_hashes=sorted(sets['development'][1] & sets['heldout'][1]))
