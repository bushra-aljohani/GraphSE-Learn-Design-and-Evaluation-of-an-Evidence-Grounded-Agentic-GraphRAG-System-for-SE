"""Phase 1 ECD item-specification contract and deterministic validator (G1).

Offline only: no agents, database, network or model calls. Nothing at runtime
imports this module yet. The A1 contracts in ``foundation.py`` are reused, not
changed, so the A1 review pack stays reproducible.

One schema serves two origins:
- ``reviewed``: written and approved by a person (the nine reference cases).
- ``derived``: produced automatically from retrieved SWEBOK evidence (later, G3).

The validator checks STRUCTURAL PRECONDITIONS ONLY: the spec is well formed, its
cited sentences exist in a hashed evidence bundle, the claim has an observable
form, and the spec is bound to its bundle. Passing does NOT show that the cited
sentences semantically support the claim; every result says so explicitly.
"""
from __future__ import annotations
import json
import re
from pathlib import Path
from typing import Literal
from pydantic import Field, ValidationError, model_validator
from assessment.foundation import Contract, Knowledge, Process, Ref, digest
SCHEMA_VERSION = '1.0.0'
TASK_MODEL_SCHEMA_VERSION = '1.1.0'
Origin = Literal['reviewed', 'derived']
SpecStatus = Literal['candidate', 'auto_validated', 'approved']
RuleCode = Literal['V1', 'V2', 'V3', 'V4', 'V5', 'V6', 'V7', 'V8']
ALLOWED_ACTIONS = ('identify', 'select', 'distinguish', 'classify', 'determine', 'predict', 'choose')
UNOBSERVABLE_ACTIONS = ('understand', 'know', 'learn', 'appreciate', 'design', 'write', 'construct', 'create', 'explain', 'develop', 'implement', 'describe', 'justify', 'discuss')
NORMATIVE_TERMS = ('always', 'never', 'must', 'should', 'standard', 'best practice', 'required', 'rule')
MIN_SENTENCE_WORDS = 6
VALIDATOR_VERSION = '1.2.0'
CONTINUATION_PRONOUNS = ('it', 'its')
_RUNNING_HEADER = re.compile('^[ \\t]*[A-Z][A-Z &,/-]+ \\d+-\\d+[ \\t]*$', re.MULTILINE)
_SENTENCE_END = re.compile('[.!?]["\')\\]]*$')

def normalize(text: str) -> str:
    """Deterministic comparison form: drop running headers and emphasis marks,
    collapse whitespace. Used for source matching, never to rewrite evidence."""
    return ' '.join(_RUNNING_HEADER.sub(' ', text).replace('*', '').split())

def _fold(text: str) -> str:
    return normalize(text).casefold().replace('-', ' ')

def split_sentences(text: str) -> list[str]:
    """Split a normalized passage at sentence ends followed by a capital letter."""
    return [s for s in re.split('(?<=[.!?])\\s+(?=[A-Z])', normalize(text)) if s]

class Sentence(Contract):
    id: str = Field(pattern='^E[1-9]\\d*$')
    text: str = Field(min_length=1)
    source_chunk_id: str = Field(min_length=1)
    section: str = Field(min_length=1)
    pdf_page_start: int = Field(gt=0)
    pdf_page_end: int = Field(gt=0)

def bundle_digest(sentences: list[Sentence] | list[dict]) -> str:
    rows = [s.model_dump() if isinstance(s, Sentence) else s for s in sentences]
    return digest(json.dumps(rows, sort_keys=True, ensure_ascii=False, separators=(',', ':')))

class ExpectedEvidence(Contract):
    correct_response_shows: str
    does_not_establish: str
    support: list[str]

class Task(Contract):
    given_information: str
    assumptions: list[str]
    response_format: Literal['single_best_answer']
    option_count: int
    distractor_targets: list[str]

class BloomLabel(Contract):
    process: Process
    knowledge: Knowledge

class OptionalBloom(Contract):
    """Schema 1.0.0: descriptive metadata only. Task-model specs (1.1.0): fixed by
    the template, as the constraint on the task (D1); never used to rank items."""
    intended: list[BloomLabel]
    reviewed: list[BloomLabel] | None

class Review(Contract):
    reviewer: str = Field(min_length=1)
    decided_on: str = Field(pattern='^\\d{4}-\\d{2}-\\d{2}$')
    basis: str = Field(min_length=1)

class EcdSpec(Contract):
    """Schema (V1). Q-matrix rows, mastery fields, difficulty targets, answer keys
    and generated item text are deliberately absent; extra fields are rejected."""
    schema_version: Literal['1.0.0', '1.1.0']
    spec_id: str = Field(min_length=1)
    spec_version: str = Field(pattern='^\\d+\\.\\d+\\.\\d+$')
    origin: Origin
    status: SpecStatus
    supersedes: Ref | None
    concept_id: str = Field(min_length=1)
    concept_name: str = Field(min_length=1)
    ka_id: str = Field(pattern='^KA\\d{2}$')
    sentences: list[Sentence] = Field(min_length=1)
    bundle_sha256: str = Field(pattern='^[0-9a-f]{64}$')
    claim: str = Field(min_length=1)
    claim_support: list[str]
    expected_evidence: ExpectedEvidence
    task: Task
    teaching_points: list[str]
    bloom: OptionalBloom | None = None
    review: Review | None
    trace_id: str | None
    task_model: Literal['T1', 'T2', 'T3', 'T4'] | None = None

    def key(self) -> str:
        return f'{self.spec_id}@{self.spec_version}'

    def model_dump(self, **kwargs):
        """Schema 1.0.0 specs dump exactly as before 1.1.0 existed (G1/G6 records stay reproducible)."""
        data = super().model_dump(**kwargs)
        if self.schema_version == SCHEMA_VERSION and data.get('task_model') is None:
            data.pop('task_model', None)
        return data

    @model_validator(mode='after')
    def check_origin_policy(self):
        if self.origin == 'reviewed':
            if self.status != 'approved' or self.review is None:
                raise ValueError('A reviewed spec must be approved and carry its review record')
            if not self.teaching_points:
                raise ValueError('A reviewed spec must state its teaching points')
        else:
            if self.status == 'approved' or self.review is not None:
                raise ValueError('A derived spec cannot be approved without a human review (new reviewed version)')
            if not self.trace_id:
                raise ValueError('A derived spec must link to its generation trace')
        if len({s.id for s in self.sentences}) != len(self.sentences):
            raise ValueError('Duplicate evidence sentence id')
        if (self.schema_version == TASK_MODEL_SCHEMA_VERSION) != (self.task_model is not None):
            raise ValueError('Schema 1.1.0 and task_model go together')
        if self.task_model is not None:
            if self.task.assumptions:
                raise ValueError('A knowledge-level task-model spec has no scenario assumptions')
            if self.task.option_count != 4:
                raise ValueError('A knowledge-level task-model spec has exactly four options')
            if self.bloom is None:
                raise ValueError("A task-model spec carries its template's Bloom label")
        return self

class SpecContext(Contract):
    """Facts about the target concept supplied by the caller (graph or local export).

    ``contiguous_pairs`` lists (earlier id, later id) evidence sentences that the
    caller has verified are adjacent in one source passage (G2). Only those
    pairs can use V4's pronoun-continuation exception; without them it is off."""
    concept_terms: list[str] = Field(min_length=1)
    provenance_spans: list[str]
    current_bundle_sha256: str | None = None
    contiguous_pairs: list[list[str]] | None = None
    stating_sentences: list[str] | None = None

class RuleResult(Contract):
    rule: RuleCode
    detail: str

class SpecCheck(Contract):
    passed: bool
    spec_key: str | None
    origin: Origin | None
    failures: list[RuleResult]
    flags: list[RuleResult]
    scope: Literal['structural_preconditions_only'] = 'structural_preconditions_only'
    semantic_support: Literal['unverified'] = 'unverified'
    validator_version: str = VALIDATOR_VERSION
_ACTION_WORDS = '|'.join(ALLOWED_ACTIONS + UNOBSERVABLE_ACTIONS)

def _actions(claim: str) -> list[str]:
    """Action verbs after the 'Given ...,' conditions: the first one plus any
    coordinated with and/or/then. Nouns such as 'a loosely coupled design' are
    not actions and are not matched."""
    m = re.search(f',\\s+(?:the learner can\\s+)?({_ACTION_WORDS})\\b', claim, re.IGNORECASE)
    if not m:
        return []
    rest = claim[m.end(1):]
    coordinated = re.findall(f'\\b(?:and|or|then)\\s+({_ACTION_WORDS})\\b', rest, re.IGNORECASE)
    return [m.group(1).lower(), *(v.lower() for v in coordinated)]

def _subject_is(sentence: str, terms: list[str]) -> bool:
    """A folded term is the sentence's subject: it opens the sentence, after an
    optional article, and no second noun phrase is coordinated with it."""
    s = re.sub('^(?:(?:a|an|the)\\s+)', '', _fold(sentence))
    for t in terms:
        if t and s.startswith(t) and (len(s) == len(t) or not s[len(t)].isalnum()):
            rest = re.sub('\\([^)]*\\)', ' ', s[len(t):])
            return not re.match('^\\W*(?:\\w+\\W+){0,2}?(?:and|or)\\s', rest)
    return False

def _pronoun_continuation(spec: EcdSpec, by_id: dict, terms: list[str], context: SpecContext):
    """(antecedent id, sentence id) when a claim-supporting sentence opens with
    'It'/'Its', the caller verified it directly follows the antecedent in one
    passage, and the antecedent's subject is the target concept. Anything less
    (no verified adjacency, another subject, a coordinated subject) is None."""
    pairs = {tuple(p) for p in context.contiguous_pairs or [] if len(p) == 2}
    previous = {later: earlier for earlier, later in pairs}
    for sid in spec.claim_support:
        sentence = by_id.get(sid)
        first = _fold(sentence.text).split()[:1] if sentence else []
        earlier = previous.get(sid)
        if first and first[0] in CONTINUATION_PRONOUNS and (earlier in by_id) and _subject_is(by_id[earlier].text, terms):
            return (earlier, sid)
    return None

def check_spec(raw: dict, context: SpecContext) -> SpecCheck:
    """Apply V1-V8. Returns every failure found; V1 failure stops further checks."""
    try:
        spec = EcdSpec.model_validate(raw)
    except ValidationError as exc:
        detail = '; '.join((f"{'.'.join(map(str, e['loc'])) or 'spec'}: {e['msg']}" for e in exc.errors()))
        return SpecCheck(passed=False, spec_key=None, origin=None, failures=[RuleResult(rule='V1', detail=detail)], flags=[])
    failures: list[RuleResult] = []
    flags: list[RuleResult] = []

    def fail(rule, detail):
        failures.append(RuleResult(rule=rule, detail=detail))
    by_id = {s.id: s for s in spec.sentences}
    if bundle_digest(spec.sentences) != spec.bundle_sha256:
        fail('V2', 'bundle_sha256 does not match the evidence sentences')
    for label, ids in (('claim_support', spec.claim_support), ('expected_evidence.support', spec.expected_evidence.support)):
        if not ids:
            fail('V2', f'{label} cites no evidence sentence')
        missing = [i for i in ids if i not in by_id]
        if missing:
            fail('V2', f'{label} cites unknown sentence ids {missing}')

    def complete(s: Sentence) -> bool:
        text = normalize(s.text)
        return len(text.split()) >= MIN_SENTENCE_WORDS and bool(_SENTENCE_END.search(text))
    if not any((complete(s) for s in spec.sentences)):
        fail('V3', 'no complete sentence in the evidence bundle (heading or name only)')
    terms = [_fold(t) for t in context.concept_terms if t.strip()]
    spans = [_fold(p) for p in context.provenance_spans if len(p.split()) >= MIN_SENTENCE_WORDS]
    supporting = [_fold(by_id[i].text) for i in spec.claim_support if i in by_id]
    if not any((any((t in s for t in terms)) or any((p in s or s in p for p in spans)) for s in supporting)):
        continued = _pronoun_continuation(spec, by_id, terms, context)
        stated = [i for i in spec.claim_support if i in by_id and i in (context.stating_sentences or [])]
        if stated:
            flags.append(RuleResult(rule='V4', detail=f'stating sentence accepted by the evidence-role check: {stated[0]}'))
        elif continued:
            flags.append(RuleResult(rule='V4', detail=f'pronoun continuation accepted: {continued[1]} continues {continued[0]}, whose subject is {spec.concept_name!r}'))
        else:
            fail('V4', f'no claim-supporting sentence refers to {spec.concept_name!r} or its provenance')
    claim = spec.claim.strip()
    if not claim.startswith('Given '):
        fail('V5', "claim must start with 'Given'")
    if claim.count('Given ') > 1 or ';' in claim:
        fail('V5', 'claim must state one outcome')
    actions = _actions(claim)
    if not actions:
        fail('V5', "no observable action found after the 'Given ...,' conditions")
    banned = [a for a in actions if a not in ALLOWED_ACTIONS]
    if banned:
        fail('V5', f'actions {banned} are not observable through MCQ selection')
    t, e = (spec.task, spec.expected_evidence)
    if not 3 <= t.option_count <= 4:
        fail('V6', 'option_count must be 3 or 4')
    targets = [d.strip().casefold() for d in t.distractor_targets if d.strip()]
    if len(targets) < 2 or len(set(targets)) != len(targets):
        fail('V6', 'at least two distinct distractor targets are required')
    if not e.correct_response_shows.strip() or not e.does_not_establish.strip():
        fail('V6', 'expected evidence must state what a correct response shows and does not establish')
    if not t.given_information.strip():
        fail('V6', 'task must state the information the question provides')
    for a in t.assumptions:
        hits = [w for w in NORMATIVE_TERMS if re.search(f'\\b{w}\\b', a, re.IGNORECASE)]
        if hits:
            flags.append(RuleResult(rule='V7', detail=f'assumption uses normative terms {hits}: {a!r}'))
    if context.current_bundle_sha256 is not None and context.current_bundle_sha256 != spec.bundle_sha256:
        fail('V8', 'evidence bundle changed since the spec was written (stale)')
    return SpecCheck(passed=not failures, spec_key=spec.key(), origin=spec.origin, failures=failures, flags=flags)

def concept_context(concept_id: str, root: Path, current_bundle_sha256: str | None=None) -> SpecContext:
    for line in (root / 'data/approved_for_neo4j.jsonl').read_text(encoding='utf-8').splitlines():
        node = json.loads(line)
        if node.get('canonical_id') == concept_id:
            return SpecContext(concept_terms=[node['name'], *(node.get('aliases') or [])], provenance_spans=[p['source_text_span'] for p in node['provenance']], current_bundle_sha256=current_bundle_sha256)
    raise ValueError(f'Concept not found in local graph export: {concept_id}')

def verify_local_evidence(spec: EcdSpec, root: Path) -> None:
    """Each sentence must occur in its local SWEBOK chunk, within the chunk's pages."""
    chunks = {c['chunk_id']: c for c in map(json.loads, (root / 'data/chunks_pilot.jsonl').read_text(encoding='utf-8').splitlines())}
    for s in spec.sentences:
        chunk = chunks.get(s.source_chunk_id)
        if chunk is None or normalize(s.text) not in normalize(chunk['text']):
            raise ValueError(f'{spec.key()} {s.id}: sentence not found in source chunk {s.source_chunk_id}')
        if not chunk['page_start'] <= s.pdf_page_start <= s.pdf_page_end <= chunk['page_end']:
            raise ValueError(f'{spec.key()} {s.id}: page range outside source chunk')
        if s.section != chunk['breadcrumb']:
            raise ValueError(f'{spec.key()} {s.id}: section does not match source chunk')

class ReferenceRegistry(Contract):
    """The reviewed reference specifications. Reference cases, not a coverage limit."""
    schema_version: Literal['1.0.0']
    registry: Literal['phase1_reference_specs']
    source_snapshot: dict[str, str]
    specs: list[EcdSpec] = Field(min_length=1)

    @model_validator(mode='after')
    def check_registry(self):
        if len({s.key() for s in self.specs}) != len(self.specs):
            raise ValueError('Duplicate spec version in registry')
        if len({s.concept_id for s in self.specs}) != len(self.specs):
            raise ValueError('Registry holds one reviewed spec per concept')
        if any((s.origin != 'reviewed' for s in self.specs)):
            raise ValueError('Registry accepts reviewed specs only')
        return self

def load_registry(path: Path) -> ReferenceRegistry:
    return ReferenceRegistry.model_validate(json.loads(path.read_text(encoding='utf-8')))
