"""Pre-registered v1.2.1 replacement gates and lexical-overlap measures."""
from collections import Counter
from copy import deepcopy
from statistics import median
import re
from .core import digest, normalized, validate_plan
from .v11 import STOPWORDS
from .v12 import leak_reasons, violation_details
PROMPT_VERSION = 'retrieval-query-v1.2.1'
RETRY_PROMPT_VERSION = 'retrieval-query-v1.2.1-retry-v1'
GATE_VERSION = 'retrieval-replacement-gates-v1.2.1'
REVIEW_SHORTFALL_ID = 'Q-KA03-T3-2'
REVIEW_SHORTFALL_REASON = 'source does not contrast its two gold concepts; no unused same-cell source remains'
_INTRODUCED = re.compile('\\b(?:(?:sometimes\\s+)?(?:also\\s+)?called|also\\s+known\\s+as|i\\.e\\.)\\s*,?\\s*([^,.;)]+)', re.I)
_LEADING_ALIAS = re.compile('^\\s*([^,.;()]{2,80}?),\\s*(?:(?:sometimes\\s+)?also\\s+called|also\\s+known\\s+as|sometimes\\s+called|i\\.e\\.)\\b', re.I)
_ABBREVIATION = re.compile('\\(([A-Z][A-Z0-9-]{1,}s?)\\)')

def tokens(value):
    return normalized(value).split()

def sentence_aliases(sentence):
    """Deterministic extraction of explicit local alias introductions."""
    found = set()
    for match in _INTRODUCED.finditer(sentence):
        phrase = match.group(1).strip(' \t"\'')
        if phrase:
            found.add(phrase)
    lead = _LEADING_ALIAS.search(sentence)
    if lead:
        phrase = lead.group(1).strip()
        if len(tokens(phrase)) <= 5 and tokens(phrase)[0] not in {'the', 'a', 'an', 'this', 'these'}:
            found.add(phrase)
    for match in _ABBREVIATION.finditer(sentence):
        acronym = match.group(1)
        found.add(acronym)
        before = tokens(sentence[:match.start()])
        initials = {acronym.casefold()}
        if acronym.endswith('s'):
            initials.add(acronym.casefold()[:-1])
        for size in range(1, min(6, len(before) + 1)):
            phrase = before[-size:]
            if ''.join((word[0] for word in phrase)) in initials:
                found.add(' '.join(phrase))
                break
    return sorted(found, key=str.casefold)

def longest_verbatim(query, sentence):
    """Case/punctuation-normalized longest contiguous word run, with text."""
    left, right = (tokens(query), tokens(sentence))
    best = (0, '')
    previous = [0] * (len(right) + 1)
    for i, word in enumerate(left):
        current = [0] * (len(right) + 1)
        for j, source_word in enumerate(right):
            if word == source_word:
                current[j + 1] = previous[j] + 1
                length = current[j + 1]
                phrase = ' '.join(left[i - length + 1:i + 1])
                if length > best[0] or (length == best[0] and phrase < best[1]):
                    best = (length, phrase)
        previous = current
    return best

def content_overlap(query, sentence):
    """Share of query non-stopword token occurrences present in the source."""
    content = [word for word in tokens(query) if word not in STOPWORDS]
    if not content:
        return 0.0
    source = set(tokens(sentence))
    return sum((word in source for word in content)) / len(content)

def replacement_violations(query, candidate, names_by_id, kind):
    reasons, offending = violation_details(query, candidate, names_by_id, kind)
    aliases = sentence_aliases(candidate['sentence'])
    if aliases and leak_reasons(query, aliases):
        reasons.append('in_sentence_alias_leak')
        alias_reasons, alias_words = violation_details(query, {'concept_ids': [], 'names': aliases}, {}, kind)
        offending.extend(alias_words)
    run_length, run_text = longest_verbatim(query, candidate['sentence'])
    if run_length >= 5:
        reasons.append('source_verbatim_5plus')
        offending.append(run_text)
    return (list(dict.fromkeys(reasons)), sorted(set(offending)), dict(in_sentence_aliases=aliases, longest_verbatim_run=run_length, longest_verbatim_text=run_text, content_word_overlap=content_overlap(query, candidate['sentence'])))

def approve_review_shortfall(v12_plan):
    """Remove only the researcher-approved unreplaceable KA03 T3 dev slot."""
    validate_plan(v12_plan)
    if len(v12_plan['slots']) != 50 or v12_plan.get('generator_prompt_version') != 'retrieval-query-v1.2':
        raise ValueError('Review shortfall requires the approved v1.2 50-slot plan')
    plan = deepcopy(v12_plan)
    slot = next((s for s in plan['slots'] if s['query_id'] == REVIEW_SHORTFALL_ID))
    if (slot['ka'], slot['type'], slot['split']) != ('KA03', 'T3', 'development'):
        raise ValueError('Unexpected review-shortfall slot')
    plan['slots'] = [s for s in plan['slots'] if s['query_id'] != REVIEW_SHORTFALL_ID]
    for row in plan['allocation_table']:
        if (row['ka'], row['type']) == ('KA03', 'T3'):
            row['development'] -= 1
    plan['review_shortfall'] = dict(query_id=REVIEW_SHORTFALL_ID, reason=REVIEW_SHORTFALL_REASON, original_plan_sha256=v12_plan['plan_sha256'])
    plan['replacement_gate_version'] = GATE_VERSION
    plan['plan_sha256'] = digest({k: v for k, v in plan.items() if k != 'plan_sha256'})
    validate_plan(plan)
    return plan

def overlap_partition(queries):
    """Fix a global median and exact 24/25 halves before any retrieval."""
    if len(queries) != 49 or len({q['query_id'] for q in queries}) != 49:
        raise ValueError('Overlap partition requires the final 49 distinct queries')
    values = {q['query_id']: content_overlap(q['query'], q['source_sentence']) for q in queries}
    ordered = sorted(values, key=lambda qid: (values[qid], qid))
    low = set(ordered[:24])
    rows = [{**q, 'content_word_overlap': values[q['query_id']], 'longest_verbatim_run': longest_verbatim(q['query'], q['source_sentence'])[0], 'overlap_half': 'low' if q['query_id'] in low else 'high'} for q in queries]
    counts = Counter((q['overlap_half'] for q in rows))
    return (rows, dict(median=median(values.values()), low_count=counts['low'], high_count=counts['high'], tie_rule='sort by (overlap, query_id); first 24 low', measurement='case/punctuation-normalized exact token overlap after fixed v1.1 stopwords'))
