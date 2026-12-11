"""Offline v1.2 query gates; v1.1 source evidence and split remain frozen."""
from copy import deepcopy
import json
import re
from nltk.stem import PorterStemmer
from .core import digest, name_leaks, normalized, validate_plan
PROMPT_VERSION = 'retrieval-query-v1.2'
GATE_VERSION = 'retrieval-query-gates-v1.2'
RETRY_PROMPT_VERSION = 'retrieval-query-v1.2-retry-v1'
_STEM = PorterStemmer()
GENERIC_WORDS = frozenset(('software', 'test', 'testing', 'design', 'process', 'processing', 'method', 'technique', 'approach', 'tool', 'system', 'data', 'code', 'program', 'model'))
GENERIC_STEMS = frozenset((_STEM.stem(w) for w in GENERIC_WORDS))
_CONTRAST = re.compile('\\b(?:distinguish\\w*|distinction\\w*|differ\\w*|difference\\w*|compar\\w*|contrast\\w*|versus|vs)\\b', re.I)
_PAIR = re.compile('\\b(?:and|between|both|two|versus|vs|from|with)\\b', re.I)
_HOW_FROM = re.compile('\\bhow\\b.*\\bfrom\\b', re.I | re.S)

def _words(value):
    return normalized(value).split()

def _stems(value):
    return {_STEM.stem(w) for w in _words(value)}

def _acronyms(name):
    explicit = {w.casefold() for w in re.findall('\\b[A-Z][A-Z0-9]{1,}\\b', name)}
    words = _words(name)
    initialism = ''.join((w[0] for w in words))
    if len(words) >= 2 and len(initialism) >= 2:
        explicit.add(initialism)
    return explicit

def leak_reasons(query, target_names):
    """Apply the approved threshold independently to every name and alias."""
    query_stems = _stems(query)
    query_words = set(_words(query))
    exact = bool(name_leaks(query, target_names))
    acronym = False
    threshold = False
    for name in target_names:
        content = _stems(name) - GENERIC_STEMS
        if not content:
            continue
        if _acronyms(name) & query_words:
            acronym = True
        if 2 * len(content & query_stems) > len(content):
            threshold = True
    reasons = []
    if exact:
        reasons.append('exact_name_or_alias_leak')
    if acronym:
        reasons.append('name_acronym_leak')
    if threshold:
        reasons.append('name_stem_threshold_leak')
    return reasons

def t3_form_ok(query):
    return bool(_CONTRAST.search(query) and _PAIR.search(query) or _HOW_FROM.search(query))

def query_reasons(query, candidate, names_by_id, kind):
    names = sorted({n for cid in candidate['concept_ids'] for n in names_by_id.get(cid, ())} | set(candidate['names']))
    reasons = leak_reasons(query, names)
    if kind == 'T3' and (not t3_form_ok(query)):
        reasons.append('t3_query_does_not_ask_difference_of_two')
    return reasons

def violation_details(query, candidate, names_by_id, kind):
    """Return gate codes and literal query terms for a useful logged retry."""
    names = sorted({n for cid in candidate['concept_ids'] for n in names_by_id.get(cid, ())} | set(candidate['names']))
    reasons = query_reasons(query, candidate, names_by_id, kind)
    words = _words(query)
    stems = {_STEM.stem(w) for w in words}
    offending = set(name_leaks(query, names))
    for name in names:
        content = _stems(name) - GENERIC_STEMS
        if not content:
            continue
        offending.update((a for a in _acronyms(name) if a in words))
        if 2 * len(content & stems) > len(content):
            offending.update((w for w in words if _STEM.stem(w) in content))
    return (reasons, sorted(offending))

def retry_instruction(rejected_query, reasons, offending):
    """Versioned, source-local correction included verbatim in the next call."""
    quoted = json.dumps(rejected_query, ensure_ascii=False)
    rules = ', '.join(reasons)
    terms = ', '.join((json.dumps(w, ensure_ascii=False) for w in offending))
    if not terms:
        terms = 'none identified; supply an explicit comparison form if T3'
    return f'Your query {quoted} was rejected by rule(s): {rules}. Offending words or acronyms: {terms}. Rewrite the query without those terms, preserve both subjects for a comparison, and do not repeat the rejected wording. Return only the requested JSON.'

def amend_plan(v11_plan):
    """Version only the query gate/prompt, preserving sources, slots and split."""
    validate_plan(v11_plan)
    if v11_plan.get('generator_prompt_version') != 'retrieval-query-v1.1' or len(v11_plan['slots']) != 50:
        raise ValueError('v1.2 requires the approved 50-slot v1.1 plan')
    plan = deepcopy(v11_plan)
    plan['v12_parent_plan_sha256'] = v11_plan['plan_sha256']
    plan['generator_prompt_version'] = PROMPT_VERSION
    plan['query_gate_version'] = GATE_VERSION
    plan['plan_sha256'] = digest({k: v for k, v in plan.items() if k != 'plan_sha256'})
    validate_plan(plan)
    return plan
