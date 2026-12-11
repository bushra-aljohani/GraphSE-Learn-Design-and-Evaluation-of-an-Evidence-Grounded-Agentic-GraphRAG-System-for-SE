"""Offline pre-call source and query gates for retrieval-query-v1.1.

The subject-position rule is a conservative lexical proxy, not semantic proof.
All decisions and exact source queues are recorded before regeneration.
"""
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path
import json
import re
from nltk.stem import PorterStemmer
from .core import digest, name_leaks, normalized, validate_plan
PROMPT_VERSION = 'retrieval-query-v1.1'
GATE_VERSION = 'retrieval-source-query-gates-v1.1'
GENERIC = {'software', 'testing', 'design', 'data', 'process'}
STOPWORDS = set('a an the and or of in on for to with by from as at is are was were be been being that which who whose how what why when where does do did can could should would this these those it its their they about between than both two each same different difference differ versus vs compared compare contrast'.split())
ANAPHOR = re.compile('^(?:this|these|they|it|such|in this case|in this approach|consequently|finally|in addition)\\b', re.I)
CROSS_REFERENCE = re.compile('^(?:(?:please\\s+)?see|refer\\s+to)\\b[^.!?]*\\bKA\\s*\\d+\\b[^.!?]*[.!?]?$', re.I)
CONTRAST = re.compile('\\b(?:whereas|unlike|differ(?:s|ed|ent|ence)?|versus|vs\\.?|compared|while|in contrast|rather than)\\b', re.I)
LIST_TYPES = re.compile('\\b(?:types|kinds|categories|forms|approaches|methods|techniques)\\b', re.I)
QUESTION_CONTRAST = re.compile('\\b(?:differ\\w*|difference|compare|contrast|unlike|versus)\\b', re.I)
QUESTION_PAIR = re.compile('\\b(?:and|between|both|two|versus|vs)\\b', re.I)
STEMMER = PorterStemmer()
EXTRA_ALIASES = {'CONCEPT::Concept::0212': ('Parameterized types', 'Parameterized type')}

def _tokens(text):
    return re.findall('[^\\W_]+', normalized(text))

def _lemma(token):
    """Small deterministic inflection normalization; Porter catches derivations."""
    if token.endswith('ies') and len(token) > 4:
        return token[:-3] + 'y'
    if token.endswith('ing') and len(token) > 5:
        base = token[:-3]
        return base[:-1] if len(base) > 2 and base[-1] == base[-2] else base
    if token.endswith('ed') and len(token) > 4:
        return token[:-2]
    if token.endswith('s') and (not token.endswith(('ss', 'us', 'is'))) and (len(token) > 4):
        return token[:-1]
    return token

def _content(text):
    words = [t for t in _tokens(text) if t not in STOPWORDS and t not in GENERIC and (len(t) > 1)]
    return {stem for t in words for stem in (STEMMER.stem(t), STEMMER.stem(_lemma(t)))}

def graph_names(plan, graph_path=None):
    names = defaultdict(set)
    for candidate in plan['candidates'].values():
        if len(candidate['concept_ids']) == 1:
            names[candidate['concept_ids'][0]].update(candidate['names'])
    if graph_path is not None:
        for line in Path(graph_path).read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            concept = json.loads(line)
            cid = concept.get('canonical_id')
            if cid in names:
                names[cid].update((n for n in [concept.get('name'), *(concept.get('aliases') or [])] if n))
    for cid, aliases in EXTRA_ALIASES.items():
        if cid in names:
            names[cid].update(aliases)
    return {cid: sorted(items) for cid, items in names.items()}

def _mention_position(sentence, names):
    words = _tokens(sentence)
    positions = []
    for name in names:
        phrase = _tokens(name)
        if not phrase:
            continue
        positions.extend((i for i in range(len(words) - len(phrase) + 1) if words[i:i + len(phrase)] == phrase))
    return min(positions) if positions else None

def source_reasons(candidate, names_by_id):
    sentence = candidate['sentence'].strip()
    reasons = []
    if ANAPHOR.match(sentence):
        reasons.append('anaphoric_start')
    if CROSS_REFERENCE.fullmatch(sentence):
        reasons.append('cross_reference_only')
    words = _tokens(sentence)
    if len(words) < 10:
        reasons.append('under_10_words')
    positions = []
    for cid in candidate['concept_ids']:
        position = _mention_position(sentence, names_by_id.get(cid, ()))
        if position is None:
            reasons.append('gold_name_or_alias_absent:' + cid)
        else:
            positions.append(position)
    if len(candidate['concept_ids']) == 1 and positions:
        if positions[0] > 12 or positions[0] >= max(1, (len(words) + 1) // 2):
            reasons.append('target_not_early_subject')
    if len(candidate['concept_ids']) == 2:
        marker = bool(CONTRAST.search(sentence))
        lo, hi = sorted(positions) if len(positions) == 2 else (0, len(words))
        between = words[lo:hi + 1]
        list_positions = [i for i, w in enumerate(words) if LIST_TYPES.fullmatch(w)]
        list_introduces_names = any((i < lo for i in list_positions))
        names_define_list = any((words[i:i + 2] == ['are', 'two'] and i + 2 in list_positions for i in range(hi + 1, min(len(words) - 2, hi + 6))))
        typed_list = bool((list_introduces_names or names_define_list) and hi - lo <= 20 and any((t in ('and', 'or') for t in between)))
        if not (marker or typed_list):
            reasons.append('no_supported_t3_contrast')
    return reasons

def leak_terms(query, target_names):
    query_content = _content(query)
    leaks = set()
    for name in target_names:
        exact = _tokens(name)
        if len(exact) == 1 and exact[0] in GENERIC:
            continue
        hits = query_content & _content(name)
        leaks.update(hits)
    return sorted(leaks)

def query_reasons(query, candidate, names_by_id, kind):
    names = sorted({n for cid in candidate['concept_ids'] for n in names_by_id.get(cid, ())})
    reasons = []
    if name_leaks(query, names) or leak_terms(query, names):
        reasons.append('target_name_or_content_word_leak')
    if kind == 'T3' and (not (QUESTION_CONTRAST.search(query) and QUESTION_PAIR.search(query))):
        reasons.append('t3_query_does_not_ask_difference_of_two')
    return reasons

def amend_plan(v1_plan, graph_path=None):
    """Keep seed, slots, allocation and queue order; remove only ineligible sentences."""
    validate_plan(v1_plan)
    names = graph_names(v1_plan, graph_path)
    updated = deepcopy(v1_plan)
    updated['source_plan_parent_sha256'] = v1_plan['plan_sha256']
    updated['source_gate_version'] = GATE_VERSION
    updated['generator_prompt_version'] = PROMPT_VERSION
    updated['v11_graph_names'] = names
    updated['v11_gold_names'] = {c['concept_ids'][0]: c['names'][0] for c in updated['candidates'].values() if len(c['concept_ids']) == 1}
    reject = []
    for slot in updated['slots']:
        survivors = []
        for source_id in slot['candidate_queue']:
            reasons = source_reasons(updated['candidates'][source_id], names)
            if reasons:
                reject.append(dict(query_id=slot['query_id'], source_id=source_id, reasons=reasons))
            else:
                survivors.append(source_id)
        slot['candidate_queue'] = survivors
    updated['plan_sha256'] = digest({k: v for k, v in updated.items() if k != 'plan_sha256'})
    validate_plan(updated)
    grouped = defaultdict(set)
    slots = defaultdict(list)
    for slot in updated['slots']:
        cell = (slot['ka'], slot['type'])
        grouped[cell].update(slot['candidate_queue'])
        slots[cell].append(slot)
    rows = []
    for allocation in updated['allocation_table']:
        cell = (allocation['ka'], allocation['type'])
        target = allocation['development'] + allocation['heldout']
        count = len(grouped[cell])
        rows.append(dict(KA=cell[0], type=cell[1], surviving_candidates=count, required_queries=target, can_fill=count >= target, minimum_slot_queue=min((len(s['candidate_queue']) for s in slots[cell])), development=allocation['development'], heldout=allocation['heldout']))
    return (updated, dict(version=GATE_VERSION, parent_plan_sha256=v1_plan['plan_sha256'], plan_sha256=updated['plan_sha256'], seed=updated['seed'], cell_counts=rows, unfillable_cells=[r for r in rows if not r['can_fill']], rejection_occurrences=len(reject), rejection_reasons=dict(Counter((reason for row in reject for reason in row['reasons']))), rejections=reject, extra_aliases=EXTRA_ALIASES))

def approve_ka04_structural_shortfall(preflight_plan):
    """Apply the researcher's fixed 0/4 KA04-T3 decision; keep all other slots."""
    validate_plan(preflight_plan)
    if preflight_plan.get('generator_prompt_version') != PROMPT_VERSION:
        raise ValueError('Only v1.1 source plans are eligible')
    blocked = [s for s in preflight_plan['slots'] if s['ka'] == 'KA04' and s['type'] == 'T3']
    if len(blocked) != 4 or any((s['candidate_queue'] for s in blocked)):
        raise ValueError('KA04 T3 is not an evidenced 0/4 structural shortfall')
    plan = deepcopy(preflight_plan)
    plan['slots'] = [s for s in plan['slots'] if not (s['ka'] == 'KA04' and s['type'] == 'T3')]
    plan['allocation_table'] = [r for r in plan['allocation_table'] if not (r['ka'] == 'KA04' and r['type'] == 'T3')]
    plan['structural_shortfall'] = {'query_ids': sorted((s['query_id'] for s in blocked)), 'development': 1, 'heldout': 3, 'reason': 'KA04 G2 has no single sentence contrasting two named KA04 concepts', 'approved_date': '2026-10-18'}
    plan['preflight_plan_sha256'] = preflight_plan['plan_sha256']
    plan['plan_sha256'] = digest({k: v for k, v in plan.items() if k != 'plan_sha256'})
    validate_plan(plan)
    return plan
