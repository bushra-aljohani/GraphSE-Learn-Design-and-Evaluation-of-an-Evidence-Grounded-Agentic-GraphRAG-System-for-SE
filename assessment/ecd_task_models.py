"""ECD task-model library (ecd-task-models-v1) and the evidence-role check (offline).

Decision D1 (17 October 2026): Phase 1 MCQs are knowledge-level only, at revised
Bloom Remember and Understand, for factual and conceptual knowledge. Bloom is
the constraint on the task models, not optional metadata. There are no scenario
or application items, so ``task.assumptions`` is always empty.

Decision D2: four templates. Each one fixes the claim wording (which must pass
G1 V5), the evidence the claim needs, what a correct response does not
establish, the distractor rule and the Bloom tag. The model only chooses a
template, cites sentences, and writes distractor targets and teaching points.
The server builds everything else from the template (D3).

The evidence-role check is deterministic and lexical. A sentence *states*
something about concept X when X (or, inside a section titled by X, the trailing
part of X's name) is the subject of its main clause, is one of its coordinated
subjects, or labels a description in parentheses. A sentence that only names,
lists or mentions X elsewhere does not. A concept with no stating sentence is
not sent to the model (the eligibility rule of D3). This screens structure, not
meaning: whether the sentence supports the key is for the judge and reviewers.
"""
from __future__ import annotations
import json
import re
from functools import lru_cache
from pathlib import Path
from assessment.ecd_spec import _fold
TASK_MODELS_VERSION = 'ecd-task-models-v1.1'
ROLE_CHECK_VERSION = 'evidence-role-v2'
TEMPLATE_IDS = ('T1', 'T2', 'T3', 'T4')
OPTION_COUNT = 4
DOES_NOT_ESTABLISH = 'Ability to apply {x}, to design with it, or to produce work that uses it.'
TEMPLATES = {'T1': {'name': 'Definition', 'bloom': {'process': 'Remember', 'knowledge': 'Factual'}, 'claim': 'Given four statements, the learner can identify the one that defines {x}.', 'requires': 'a sentence that states what {x} is', 'correct_response_shows': 'Recognises the statement that the cited SWEBOK sentence gives as the definition of {x}.', 'given_information': 'A stem asking which statement defines {x}, and four statements.'}, 'T2': {'name': 'Purpose or role', 'bloom': {'process': 'Understand', 'knowledge': 'Conceptual'}, 'claim': 'Given four statements, the learner can identify the main purpose of {x}.', 'requires': 'a sentence that states what {x} does, is for or achieves', 'correct_response_shows': 'Recognises the purpose or role of {x} that the cited SWEBOK sentence states.', 'given_information': 'A stem asking for the main purpose of {x}, and four statements.'}, 'T3': {'name': 'Instance or characteristic', 'bloom': {'process': 'Understand', 'knowledge': 'Conceptual'}, 'claim': 'Given four statements, the learner can identify the characteristic or example of {x}.', 'requires': 'a sentence that gives an example, category or property of {x}', 'correct_response_shows': 'Recognises a characteristic, category or example of {x} that the cited SWEBOK sentence states.', 'given_information': 'A stem asking which statement is a characteristic or example of {x}, and four statements.'}, 'T4': {'name': 'Distinction', 'bloom': {'process': 'Understand', 'knowledge': 'Conceptual'}, 'claim': 'Given four statements, the learner can distinguish {x} from {y}.', 'requires': 'cited sentences that state something about both {x} and {y}', 'correct_response_shows': 'Recognises what the cited SWEBOK sentences state that distinguishes {x} from {y}.', 'given_information': 'A stem asking what distinguishes {x} from {y}, and four statements.'}}
DISTRACTOR_RULE = "2-3 plausible confusions that the cited evidence contradicts or does not support: a related concept's meaning, a too-broad or too-narrow statement, or a common misconception."
_OPENERS = re.compile('^(?:for example|for instance|in general|in practice|in particular|in short|in brief|typically|usually|often|generally|thus|therefore|however|moreover|in addition|succinctly described|simply put|specifically|essentially|basically|finally|then|first|second|similarly|likewise|in other words|that is),\\s*')
_SUBORDINATE = ('because', 'before', 'after', 'although', 'though', 'when', 'whenever', 'while', 'since', 'if', 'unless', 'once', 'as', 'according', 'depending', 'in', 'on', 'at', 'during', 'for', 'with', 'without', 'by', 'from', 'unlike', 'like', 'given', 'to', 'where', 'whereas')
_LEADING_ADVERBS = ('often', 'usually', 'typically', 'sometimes', 'generally', 'commonly', 'also', 'today', 'currently')
_DETERMINERS = ('a', 'an', 'the', 'this', 'these', 'those', 'each', 'every', 'any', 'such')
_ADVERBS = ('often', 'also', 'usually', 'sometimes', 'not', 'always', 'generally', 'typically', 'mainly', 'primarily', 'essentially', 'basically', 'commonly', 'thus', 'then', 'therefore', 'only', 'frequently', 'normally', 'simply', 'still', 'now', 'further', 'itself', 'themselves')
_VERBS = frozenset('\nis are was were be has have had can could may might must should will would shall does do did\nmeans mean refers refer involves involve include includes consists consist concerns concern provides provide\nuses use focuses focus aims aim helps help allows allow enables enable ensures ensure requires require\nsupports support describes describe defines define represents represent verifies verify measures measure\nbuilds build highlights highlight deals deal addresses address captures capture specifies specify determines\ndetermine identifies identify reduces reduce increases increase improves improve relies rely depends depend\noccurs occur applies apply produces produce generates generate checks check tests test contains contain\ncomprises comprise covers cover promotes promote separates separate hides hide encapsulates encapsulate\norganizes organize divides divide decomposes decompose evaluates evaluate examines examine assesses assess\nselects select chooses choose executes execute exercises exercise detects detect prevents prevent protects\nprotect handles handle manages manage controls control models model emphasizes emphasize treats treat\nserves serve offers offer gives give makes make creates create takes take keeps keep stores store\nsupplies supply establishes establish complements complement extends extend reflects reflect relates relate\ncorresponds correspond targets target attempts attempt seeks seek tries try needs need lets let\nfacilitates facilitate simplifies simplify integrates integrate combines combine compares compare\nruns run shows show plays play becomes become remains remain appears appear exists exist works work\noperates operate considers consider denotes denote indicates indicate stands stand falls fall belongs belong\ndiffers differ varies vary reveals reveal simulates simulate explores explore exploits exploit automates automate\nrecords record documents document tracks track traces trace monitors monitor validates validate assures assure\nguarantees guarantee leads lead results result causes cause affects affect influences influence achieves achieve\nobtains obtain derives derive follows follow contributes contribute constitutes constitute embodies embody\nfits fit regards regard views view starts start ends end begins begin forms form performs perform\nstructures structure arranges arrange partitions partition refines refine isolates isolate groups group\nenhances enhance transforms transform converts convert maps map aggregates aggregate restricts restrict\nlimits limit expresses express defers defer exposes expose abstracts abstract assigns assign\n'.split())
_HEADS = 'principles|principle|goals|goal|purposes|purpose|aims|aim|objectives|objective|roles|role|ideas|idea|essence|basis|focus|advantages|advantage|benefits|benefit|characteristics|characteristic|features|feature|properties|property|preconditions|precondition|definition|intent|motivation|scope|strengths|strength|limitations|limitation'
_FRAGMENT = '\\s*(?:\\([^()]*\\)\\s*)?,\\s*(?:in which|where|wherein|whereby|which)\\b'
_DEFINES = '\\s*\\(\\s*(?:i\\.\\s?e\\.|that is|namely)'
_GENERIC_HEADS = frozenset('testing test tests design designs process processes analysis method methods model models management data software system systems development programming construction quality requirement requirements technique techniques tool tools approach approaches activity activities principle principles concept concepts practice practices'.split())

def concept_terms(name: str, aliases=()) -> list[str]:
    """Folded names to match: the name, its aliases, and for 'Long form (ABBR)'
    both the long form and the abbreviation."""
    out = []
    for t in [name, *(aliases or [])]:
        m = re.match('^(.*?)\\s*\\(([^()]+)\\)\\s*$', t)
        for v in [t, m.group(1), m.group(2)] if m else [t]:
            f = _fold(v).strip()
            if f and f not in out:
                out.append(f)
    return out

def _participle(word: str) -> str | None:
    if word.endswith('ization'):
        return word[:-7] + 'ized'
    if word.endswith('ation'):
        return word[:-5] + 'ated'
    if word.endswith('ing') and len(word) > 5:
        stem = word[:-3]
        return stem + ('d' if stem.endswith('e') else 'ed')
    return None

def _gerund(word: str) -> str | None:
    if word.endswith('ization'):
        return word[:-7] + 'izing'
    if word.endswith('ation'):
        return word[:-5] + 'ating'
    return None

def term_patterns(terms: list[str]) -> list[str]:
    """Regexes for X: each folded name, plus morphology variants (v2):
    'test case generation' -> 'generation of test cases', 'how test cases are generated';
    'error handling' -> 'handling of errors', 'how errors are handled';
    'separation of concerns' -> 'separating concerns'."""
    out = [re.escape(t) for t in terms]
    for t in terms:
        words = t.split()
        if len(words) >= 2 and re.search('(?:tion|sion|ment|ance|ence|ing|sis)$', words[-1]):
            rest = '\\s+'.join(map(re.escape, words[:-1])) + '(?:e?s)?'
            out.append(f'{re.escape(words[-1])}\\s+of\\s+(?:the\\s+)?{rest}')
            if (pp := _participle(words[-1])):
                out.append(f'how\\s+(?:the\\s+)?{rest}\\s+(?:is|are|was|were)\\s+{pp}')
        m = re.match('^(\\w+)\\s+of\\s+(.+)$', t)
        if m and (g := _gerund(m.group(1))):
            out.append(f'{g}\\s+{re.escape(m.group(2))}')
    return list(dict.fromkeys(out))

def _depth0_split(s: str, sep: str) -> list[str]:
    parts, depth, start = ([], 0, 0)
    for i, ch in enumerate(s):
        if ch in '([':
            depth += 1
        elif ch in ')]':
            depth = max(0, depth - 1)
        elif ch == sep and depth == 0:
            parts.append(s[start:i])
            start = i + 1
    return [p.strip() for p in parts + [s[start:]] if p.strip()]

def _depth0_comma(s: str) -> int:
    depth = 0
    for i, ch in enumerate(s):
        if ch in '([':
            depth += 1
        elif ch in ')]':
            depth = max(0, depth - 1)
        elif ch == ',' and depth == 0:
            return i
    return -1

def main_clause(folded: str) -> str:
    """Drop fronted adverbials and subordinate clauses, so the main clause's subject comes first."""
    s = folded.strip()
    for _ in range(4):
        before = s
        s = _OPENERS.sub('', s)
        first = s.split(' ', 1)[0]
        if first in _SUBORDINATE and (i := _depth0_comma(s)) > 0:
            s = s[i + 1:].strip()
        elif first in _LEADING_ADVERBS and ' ' in s:
            s = s.split(' ', 1)[1]
        if s == before:
            break
    return s

def _predicate(rest: str) -> list[str]:
    """The words after the subject, without parentheticals, references, ', or <alias>,' or adverbs."""
    for _ in range(3):
        rest = re.sub('^\\s*\\([^()]*\\)', '', rest)
        rest = re.sub('^\\s*\\[[^\\[\\]]*\\]', '', rest)
        rest = re.sub('^\\s*,\\s*or\\s+[^,]+,', '', rest)
        rest = re.sub('^\\s*,', '', rest)
    words = re.findall('[a-z]+', rest)
    while words and words[0] in _ADVERBS:
        words = words[1:]
    return words

def _predicate_follows(rest: str) -> bool:
    words = _predicate(rest)
    return bool(words) and words[0] in _VERBS

def _subject_match(clause: str, tpat: str) -> tuple[str, str] | None:
    """(how, rest) when X (a regex) is the clause's subject and a predicate verb
    follows: 'subject' (X itself, or a coordinated/appositive X) or 'head_of'
    ('the principles of X are ...'), with the rest of the clause after X;
    ('fragment', '') for 'X, in which ...'; otherwise None."""
    body = re.sub(f"^(?:(?:{'|'.join(_DETERMINERS)})\\s+)", '', clause)
    end = '(?:e?s)?(?![a-z0-9])'
    if re.match(f'^{tpat}{end}{_FRAGMENT}', body):
        return ('fragment', '')
    for how, pattern in (('subject', f'^{tpat}{end}'), ('subject', f'^(?:[\\w/]+\\s+){{1,3}}(?:and|or|and/or)\\s+(?:the\\s+)?{tpat}{end}'), ('subject', f'^(?:[\\w]+\\s+){{0,3}}[\\w]+,\\s+or\\s+{tpat}{end}'), ('head_of', f'^(?:[\\w-]+\\s+){{0,2}}(?:{_HEADS})\\s+of\\s+(?:the\\s+)?{tpat}{end}')):
        m = re.match(pattern, body)
        if m and _predicate_follows(body[m.end():]):
            return (how, body[m.end():])
    return None

def _subject_term(clause: str, tpat: str) -> bool:
    return _subject_match(clause, tpat) is not None

def _labels(folded: str, terms: list[str]) -> bool:
    """'<description> (X)': X in parentheses names the description before it.
    An abbreviation right after its own long form ('Jakarta EE (JEE)') does not count."""
    for m in re.finditer('\\(([^()]*)\\)', folded):
        inside = m.group(1).strip()
        if inside in terms:
            before = folded[:m.start()].rstrip()
            if not any((len(t) > len(inside) and before.endswith(t) for t in terms)):
                return True
    return False

def _sub_terms(terms: list[str]) -> list[str]:
    """Trailing parts of multi-word names ('pattern' of 'design pattern'), minus generic heads."""
    out = []
    for t in terms:
        words = re.findall('[a-z0-9]+', t)
        for i in range(1, len(words)):
            tail = ' '.join(words[i:])
            if tail not in _GENERIC_HEADS and len(tail) >= 4 and (tail not in out):
                out.append(tail)
    return out

def stating_clause(text: str, terms: list[str], titled: bool=False) -> tuple[str, str] | None:
    """How the sentence states something about X, as (how, rest): 'subject' or
    'head_of' (rest = the predicate after X), 'fragment' ('X, in which ...'),
    'defines' ('X (i.e., ...)') or 'label' ('<description> (X)'). None if it does not."""
    folded = _fold(text)
    if folded.rstrip().endswith(':'):
        return None
    patterns = term_patterns(terms) + ([re.escape(s) for s in _sub_terms(terms)] if titled else [])
    for clause in _depth0_split(folded, ';'):
        clause = main_clause(clause)
        for tpat in patterns:
            match = _subject_match(clause, tpat)
            if match is not None:
                return match
    if any((re.search(f'(?<![a-z0-9]){tpat}(?:e?s)?{_DEFINES}', folded) for tpat in term_patterns(terms))):
        return ('defines', '')
    if _labels(folded, terms):
        return ('label', '')
    return None

def sentence_role(text: str, terms: list[str], titled: bool=False) -> str | None:
    """'states', 'mentions' or None (X absent). ``titled``: the sentence's
    section title names X, which admits a trailing-part subject."""
    if stating_clause(text, terms, titled):
        return 'states'
    folded = _fold(text)
    present = any((re.search(f'(?<![a-z0-9]){tpat}', folded) for tpat in term_patterns(terms)))
    return 'mentions' if present else None
_ALIAS_MAP = Path(__file__).resolve().parents[1] / 'data/heading_alias_map.json'

@lru_cache(maxsize=1)
def heading_aliases() -> dict[str, str]:
    """TOC title -> printed body title, from the audited alias map (e.g. the
    'Bounday Value Analysis' TOC typo). Exact entries only, no fuzzy matching."""
    if not _ALIAS_MAP.exists():
        return {}
    aliases = json.loads(_ALIAS_MAP.read_text(encoding='utf-8')).get('aliases', {})
    return {a['toc_title']: a['search_title'] for a in aliases.values()}

def resolve_title(section: str) -> str:
    """The section's own title (last breadcrumb part, numbering removed), through the alias map."""
    title = re.sub('^\\s*[\\d.]+\\s*', '', section.split('>')[-1]).strip()
    return heading_aliases().get(title, title)

def section_titles(section: str, terms: list[str]) -> bool:
    title = _fold(resolve_title(section))
    return any((t in title for t in terms))

def stating_sentences(sentences, terms: list[str], contiguous_pairs=()) -> list[str]:
    """IDs of the bundle sentences that state something about X. An 'It'/'Its'
    sentence counts only when G2 verified it directly follows a stating sentence
    whose subject is X (the approved V4 continuation rule)."""
    rows = [s if isinstance(s, dict) else s.model_dump() for s in sentences]
    states = [r['id'] for r in rows if sentence_role(r['text'], terms, section_titles(r['section'], terms)) == 'states']
    previous = {b: a for a, b in contiguous_pairs or []}
    for r in rows:
        first = _fold(r['text']).split()[:1]
        if r['id'] not in states and first and (first[0] in ('it', 'its')) and (previous.get(r['id']) in states):
            states.append(r['id'])
    return sorted(states, key=lambda i: int(i[1:]))

def template_fields(template_id: str, concept_name: str, claim_support: list[str], distractor_targets: list[str], contrast: str | None=None) -> dict:
    """The server-owned parts of a task-model spec (D3)."""
    t = TEMPLATES[template_id]
    fill = lambda s: s.format(x=concept_name, y=contrast or '')
    return {'claim': fill(t['claim']), 'claim_support': list(claim_support), 'expected_evidence': {'correct_response_shows': fill(t['correct_response_shows']), 'does_not_establish': DOES_NOT_ESTABLISH.format(x=concept_name), 'support': list(claim_support)}, 'task': {'given_information': fill(t['given_information']), 'assumptions': [], 'response_format': 'single_best_answer', 'option_count': OPTION_COUNT, 'distractor_targets': list(distractor_targets)}, 'bloom': {'intended': [dict(t['bloom'])], 'reviewed': None}, 'task_model': template_id}
_PURPOSE = re.compile('\\b(?:aims?|intends?|seeks?|serves?|helps?|means|attempts?|strives?)\\s+to\\s+[a-z]+|\\b(?:is|are)\\s+(?:used|intended|designed|meant)\\s+to\\b|\\bso\\s+that\\b|\\bin\\s+order\\s+to\\b|\\bfor\\s+the\\s+purpose\\s+of\\b|\\buses?\\s+[^,;.]{1,60}?\\s+to\\s+(?!the\\b|a\\b|an\\b)[a-z]+')
_DEFINITION_START = ('a', 'an', 'the', 'defined', 'called', 'known')

def sentence_template(text: str, terms: list[str], titled: bool=False) -> str:
    """The template a stating sentence supports: T2 when it states a purpose
    ('to ...', 'so that ...', 'aims to ...'); otherwise T1 for 'X is a/the ...',
    'X is defined as ...' or 'X means ...'; otherwise T3 (a property or example).
    A purpose wins over a definition form ('X means to protect ...' is T2)."""
    folded = _fold(text)
    if _PURPOSE.search(folded):
        return 'T2'
    how = stating_clause(text, terms, titled)
    rest = how[1] if how and how[0] == 'subject' else folded[3:] if folded.startswith('it ') else None
    words = _predicate(rest) if rest is not None else []
    if words[:1] in (['means'], ['mean']) or (words[:1] in (['is'], ['are']) and words[1:2] and (words[1] in _DEFINITION_START)):
        return 'T1'
    return 'T3'

def allowed_templates(spec: dict, stating: list[str]) -> set[str]:
    """Templates the cited stating sentences support (T4 is checked separately)."""
    terms = concept_terms(spec['concept_name'])
    rows = {s['id']: s for s in spec['sentences']}
    return {sentence_template(rows[i]['text'], terms, section_titles(rows[i]['section'], terms)) for i in spec.get('claim_support') or [] if i in rows and i in stating}

def promote_draft(draft: dict, reviewer: str, decided_on: str, basis: str) -> dict:
    """A reviewed draft becomes an approved reviewed spec only with its review record."""
    return {**draft, 'status': 'approved', 'review': {'reviewer': reviewer, 'decided_on': decided_on, 'basis': basis}}

def check_task_model(spec: dict, stating: list[str] | None=None) -> list[str]:
    """Template conformance. ``stating`` (derived specs): the claim must cite at
    least one sentence that states something about X. Reviewed specs pass None;
    their reviewer has judged the evidence."""
    failures = []
    tid = spec.get('task_model')
    if tid not in TEMPLATES:
        return [f'unknown task model {tid!r}']
    contrast = spec.get('contrast_concept') if 'contrast_concept' in spec else None
    if tid == 'T4':
        m = re.match('^Given four statements, the learner can distinguish .+ from (.+)\\.$', spec.get('claim') or '')
        contrast = contrast or (m.group(1) if m else None)
    expected = template_fields(tid, spec['concept_name'], spec.get('claim_support') or [], (spec.get('task') or {}).get('distractor_targets') or [], contrast)
    for key in ('claim', 'expected_evidence'):
        if spec.get(key) != expected[key]:
            failures.append(f'{key} does not match template {tid}')
    bloom = spec.get('bloom') or {}
    if bloom.get('intended') != expected['bloom']['intended'] or bloom.get('reviewed') not in (None, bloom.get('intended')):
        failures.append(f'bloom does not match template {tid}')
    task = spec.get('task') or {}
    if task.get('assumptions') != []:
        failures.append('knowledge-level items have no scenario assumptions')
    if task.get('option_count') != OPTION_COUNT:
        failures.append('knowledge-level items have exactly four options')
    if not 2 <= len(task.get('distractor_targets') or []) <= 3:
        failures.append('2-3 distractor targets are required')
    if stating is not None:
        if not set(spec.get('claim_support') or []) & set(stating):
            failures.append(f"no cited sentence states what {spec['concept_name']!r} is, does or is like")
        elif tid != 'T4' and tid not in (fit := allowed_templates(spec, stating)):
            names = {'T1': "a definition ('X is/means/is defined as')", 'T2': "a purpose ('to', 'so that', 'aims to')", 'T3': 'a property or example'}
            failures.append(f'template {tid} does not fit the cited sentences, which state ' + ' or '.join((names[f] for f in sorted(fit))) + f": use {' or '.join(sorted(fit))}")
        if tid == 'T4':
            cited = ' '.join((_fold(s['text']) for s in spec['sentences'] if s['id'] in (spec.get('claim_support') or [])))
            if not contrast or _fold(contrast) in concept_terms(spec['concept_name']) or _fold(contrast) not in cited:
                failures.append('a distinction needs cited sentences that also state something about the other concept')
    return failures
