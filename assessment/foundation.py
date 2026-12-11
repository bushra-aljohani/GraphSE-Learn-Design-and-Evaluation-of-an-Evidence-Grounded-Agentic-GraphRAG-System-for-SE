"""Offline A0/A1 assessment contracts. No agents, database or model calls.

These contracts validate evidence bookkeeping, not educational validity. Runtime
approval, author integration and mastery attribution are later phases.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
Process = Literal['Remember', 'Understand', 'Apply', 'Analyze', 'Evaluate', 'Create']
Knowledge = Literal['Factual', 'Conceptual', 'Procedural', 'Metacognitive']
Pool = Literal['formative', 'entry_pretest', 'posttest', 'delayed', 'research_evaluation']
Status = Literal['draft', 'in_review', 'approved', 'rejected', 'retired']

def digest(value: str) -> str:
    return hashlib.sha256(value.encode('utf-8')).hexdigest()

class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

class Ref(Contract):
    id: str = Field(min_length=1)
    version: str = Field(pattern='^\\d+\\.\\d+\\.\\d+$')

    def key(self) -> str:
        return f'{self.id}@{self.version}'

class Record(Ref):
    status: Status
    supersedes: Ref | None
    change_reason: str = Field(min_length=1)

class Bloom(Contract):
    process: Process
    knowledge: Knowledge
    reasoning: str = Field(min_length=1)

class EvidenceSource(Ref):
    concept_id: str
    ka_id: Literal['KA03', 'KA04', 'KA05']
    chunk_id: str
    pdf_page_1based: int = Field(gt=0)
    pdf_page_end_1based: int = Field(gt=0)
    printed_page: str
    printed_page_end: str
    locator: str
    exact_excerpt: str = Field(min_length=1)
    excerpt_sha256: str = Field(pattern='^[0-9a-f]{64}$')
    chunk_sha256: str = Field(pattern='^[0-9a-f]{64}$')
    graph_support: Literal['EXPLICIT']
    provenance_limit: str

    @model_validator(mode='after')
    def check_hash(self):
        if digest(self.exact_excerpt) != self.excerpt_sha256:
            raise ValueError('Evidence excerpt hash mismatch')
        if self.pdf_page_end_1based < self.pdf_page_1based:
            raise ValueError('Evidence page range is reversed')
        return self

class Competency(Record):
    ka_id: Literal['KA03', 'KA04', 'KA05']
    title: str
    objective: str = Field(min_length=1)
    observable_capability: str = Field(min_length=1)
    expected_evidence: list[str] = Field(min_length=1)
    concept_ids: list[str] = Field(min_length=1)
    source_refs: list[Ref] = Field(min_length=1)
    formats: list[Literal['mcq', 'constructed_response', 'practical_artifact']]
    inference_limit: str
    expert_review_required: list[str] = Field(min_length=1)
    origin: Literal['source_grounded_design_proposal']

class Blueprint(Record):
    competency_refs: list[Ref] = Field(min_length=1)
    source_refs: list[Ref] = Field(min_length=1)
    claim: str = Field(min_length=1)
    expected_evidence: list[str] = Field(min_length=1)
    task: str = Field(min_length=1)
    response_format: Literal['mcq', 'constructed_response', 'practical_artifact']
    intended_bloom: Bloom
    reviewed_bloom: list['BloomReview']
    constraints: list[str]
    pool: Pool
    split: Literal['development', 'held_out']
    family_id: str
    reserved_item: Ref
    empirical_difficulty: float | None = Field(default=None, ge=0, le=1)

class BloomReview(Contract):
    review_event_id: str
    authenticated_subject_id: str
    classification: Bloom

class MappingEntry(Contract):
    competency: Ref
    required: Literal[0, 1]
    rationale: str = Field(min_length=1)
    source_refs: list[Ref] = Field(min_length=1)

class Mapping(Record):
    item: Ref
    blueprint: Ref
    entries: list[MappingEntry] = Field(min_length=1)
    initial_review_event_ids: list[str]
    adjudication_event_id: str | None
    proposed_mastery_concept_id: str | None
    attribution_rationale: str

class GenerationTrace(Contract):
    method: Literal['offline_worked_example', 'model_generation']
    generator_model: str | None
    settings: dict
    prompt_ref: str | None
    raw_output_ref: str | None
    parent_output_ref: str | None
    source_snapshot_sha256: str
    latency_ms: int | None = Field(ge=0)
    cost_usd: float | None = Field(ge=0)

    @model_validator(mode='after')
    def check_trace(self):
        if self.method == 'model_generation' and (not all((self.generator_model, self.prompt_ref, self.raw_output_ref))):
            raise ValueError('Model generations require model, prompt and original output references')
        return self

class Item(Record):
    blueprint: Ref
    mapping: Ref
    family_id: str
    pool: Pool
    split: Literal['development', 'held_out']
    stem: str = Field(min_length=1)
    options: list[str] = Field(min_length=3, max_length=4)
    correct_index: int = Field(ge=0)
    explanation: str
    distractor_rationales: dict[str, str]
    source_refs: list[Ref]
    generation: GenerationTrace
    judge_event_ids: list[str]
    human_review_event_ids: list[str]
    approval_event_id: str | None

    @model_validator(mode='after')
    def check_options(self):
        if self.correct_index >= len(self.options):
            raise ValueError('Invalid server-side answer key')
        if len({s.strip().casefold() for s in self.options}) != len(self.options):
            raise ValueError('Duplicate options')
        if set(self.distractor_rationales) != {str(i) for i in range(len(self.options)) if i != self.correct_index}:
            raise ValueError('Every distractor needs a rationale')
        return self
CRITERIA = ('technical_correctness', 'source_grounding', 'competency_alignment', 'evidence_adequacy', 'bloom_alignment', 'knowledge_component_mapping', 'single_correct_answer', 'distractor_quality', 'clarity_accessibility', 'absence_of_answer_cues')

class ReviewEvent(Ref):
    """Storage contract only: trusted server must supply subject, never the browser.

    Do not use presence of this object as proof of authentication or approval.
    Initial reviews and adjudications are distinct immutable events.
    """
    target: Ref
    actor_kind: Literal['human', 'llm']
    authenticated_subject_id: str | None
    stage: Literal['initial', 'adjudication', 'advisory_judge']
    submitted_at: str
    supersedes_event_id: str | None
    rubric_version: str
    scores: dict[str, int]
    rationales: dict[str, str]
    reviewed_bloom: Bloom
    mapping_decisions: dict[str, Literal['required', 'context_only', 'disputed']]
    evidence_refs: list[Ref] = Field(min_length=1)
    adjudicates_event_ids: list[str]
    decision: Literal['accept', 'revise', 'reject']
    serious_error: bool
    prior_rating_visibility: Literal['hidden', 'adjudication_only']

    @model_validator(mode='after')
    def check_review(self):
        if set(self.scores) != set(CRITERIA) or set(self.rationales) != set(CRITERIA):
            raise ValueError('All ten rubric dimensions require scores and rationales')
        if any((type(v) is not int or not 1 <= v <= 5 for v in self.scores.values())):
            raise ValueError('Rubric scores must be integers 1-5')
        if any((not v.strip() for v in self.rationales.values())):
            raise ValueError('Review rationales cannot be blank')
        if self.actor_kind == 'llm' and self.stage != 'advisory_judge':
            raise ValueError('LLM decisions are advisory only')
        if self.actor_kind == 'human' and (not self.authenticated_subject_id or self.stage == 'advisory_judge'):
            raise ValueError('Human event requires authenticated identity and human review stage')
        if self.stage == 'initial' and self.prior_rating_visibility != 'hidden':
            raise ValueError('Initial reviews must be blinded')
        if self.stage == 'adjudication':
            if len(set(self.adjudicates_event_ids)) < 2:
                raise ValueError('Adjudication must link at least two initial review events')
        elif self.adjudicates_event_ids:
            raise ValueError('Only adjudications can resolve initial review events')
        return self

class MasteryAttributionRecord(Ref):
    """Future audit envelope; not a new BKT algorithm or update mechanism."""
    item: Ref
    mapping: Ref
    family_id: str
    attempt_id: str
    student_pseudonym: str
    policy: Ref
    target_concept_id: str | None
    decision: Literal['score_only', 'eligible_update', 'duplicate_noop']
    reason: str
    idempotency_key: str
    retake_of_attempt_id: str | None
    prior_item_exposures: int = Field(ge=0)
    prior_family_exposures: int = Field(ge=0)
    independent_evidence_justification: str | None

    @model_validator(mode='after')
    def check_update_envelope(self):
        if self.decision == 'eligible_update':
            if not self.target_concept_id:
                raise ValueError('Eligible update requires a concept target')
            if (self.prior_item_exposures or self.prior_family_exposures) and (not self.independent_evidence_justification):
                raise ValueError('Repeated exposure is not automatically independent evidence')
        return self

class Pilot(Contract):
    schema_version: Literal['1.0.0']
    stage: Literal['A1_draft_offline']
    source_snapshot: dict[str, str]
    sources: list[EvidenceSource]
    competencies: list[Competency]
    blueprints: list[Blueprint]
    mappings: list[Mapping]
    worked_items: list[Item]

    @model_validator(mode='after')
    def validate_links(self):

        def index(rows):
            d = {r.key(): r for r in rows}
            if len(d) != len(rows):
                raise ValueError('Duplicate versioned identifier')
            return d
        sources, competencies, blueprints, mappings = map(index, (self.sources, self.competencies, self.blueprints, self.mappings))
        index(self.worked_items)

        def require(refs, collection):
            for ref in refs:
                if ref.key() not in collection:
                    raise ValueError(f'Unresolved versioned reference: {ref.key()}')
        for c in self.competencies:
            require(c.source_refs, sources)
            if any((sources[r.key()].concept_id not in c.concept_ids or sources[r.key()].ka_id != c.ka_id for r in c.source_refs)):
                raise ValueError('Competency provenance does not match concept/KA')
        item_refs = set()
        families = {}
        for b in self.blueprints:
            require(b.competency_refs, competencies)
            require(b.source_refs, sources)
            if b.reserved_item.key() in item_refs:
                raise ValueError('An item version can belong to only one blueprint')
            item_refs.add(b.reserved_item.key())
            boundary = (b.pool, b.split)
            if b.family_id in families and families[b.family_id] != boundary:
                raise ValueError('Item-family leakage across pool/split boundaries')
            families[b.family_id] = boundary
            if b.response_format == 'mcq' and b.intended_bloom.process == 'Create':
                raise ValueError('MCQ selection cannot establish Create-level performance')
            if not {r.key() for c in b.competency_refs for r in competencies[c.key()].source_refs} <= {r.key() for r in b.source_refs}:
                raise ValueError('Blueprint omits required competency evidence')
        mapped_items = set()
        for m in self.mappings:
            require([m.blueprint], blueprints)
            b = blueprints[m.blueprint.key()]
            if m.item != b.reserved_item or m.item.key() in mapped_items:
                raise ValueError('Mapping item reference is inconsistent or duplicated')
            mapped_items.add(m.item.key())
            if len({e.competency.key() for e in m.entries}) != len(m.entries):
                raise ValueError('Duplicate competency in mapping')
            targets = [e for e in m.entries if e.required == 1]
            if {e.competency.key() for e in targets} != {r.key() for r in b.competency_refs}:
                raise ValueError('Required mappings differ from blueprint requirements')
            for e in m.entries:
                require([e.competency], competencies)
                require(e.source_refs, sources)
                if not {r.key() for r in e.source_refs} <= {r.key() for r in competencies[e.competency.key()].source_refs}:
                    raise ValueError('Mapping evidence is not attached to its competency')
            if m.proposed_mastery_concept_id is not None:
                if len(targets) != 1 or m.proposed_mastery_concept_id not in competencies[targets[0].competency.key()].concept_ids:
                    raise ValueError('Mastery proposal needs one target and explicit matching concept')
        if mapped_items != item_refs:
            raise ValueError('Every reserved item requires a mapping proposal')
        for i in self.worked_items:
            require([i.blueprint], blueprints)
            require([i.mapping], mappings)
            require(i.source_refs, sources)
            b, m = (blueprints[i.blueprint.key()], mappings[i.mapping.key()])
            if Ref(id=i.id, version=i.version) != m.item or m.blueprint != i.blueprint:
                raise ValueError('Worked item mapping/version mismatch')
            if (i.family_id, i.pool, i.split) != (b.family_id, b.pool, b.split):
                raise ValueError('Worked item changed its protected boundary')
            if i.generation.source_snapshot_sha256 != self.source_snapshot['chunks_sha256']:
                raise ValueError('Worked item source snapshot mismatch')
        for rows in [self.competencies, self.blueprints, self.mappings, self.worked_items]:
            if any((r.status != 'draft' for r in rows)):
                raise ValueError('A1 accepts drafts only; authenticated approval is not implemented here')
        if any((b.split != 'development' or b.pool != 'research_evaluation' or b.reviewed_bloom for b in self.blueprints)):
            raise ValueError('A1 examples must remain unreviewed development research artifacts')
        if any((m.initial_review_event_ids or m.adjudication_event_id for m in self.mappings)):
            raise ValueError('A1 contains no human-reviewed mappings')
        if any((i.approval_event_id or i.human_review_event_ids or i.judge_event_ids for i in self.worked_items)):
            raise ValueError('A1 contains no approved/judged worked examples')
        return self

def load_pilot(path: Path) -> Pilot:
    return Pilot.model_validate(json.loads(path.read_text(encoding='utf-8')))

def q_matrix_proposal(pilot: Pilot) -> dict:
    """Derived review view, never an independent editable mapping store."""
    columns = sorted((c.key() for c in pilot.competencies))
    return {'status': 'unreviewed_proposal_not_for_activation', 'columns': columns, 'rows': [{'item': m.item.key(), 'mapping': m.key(), 'item_exists': m.item.key() in {i.key() for i in pilot.worked_items}, 'values': [int(any((e.required == 1 and e.competency.key() == c for e in m.entries))) for c in columns]} for m in pilot.mappings]}

def verify_local_sources(pilot: Pilot, root: Path) -> None:
    """Compare exact snapshot bytes, source spans and graph provenance offline."""
    for name, field in [('data/chunks_pilot.jsonl', 'chunks_sha256'), ('data/approved_for_neo4j.jsonl', 'graph_sha256'), ('data/swebok-v4.pdf', 'pdf_sha256')]:
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != pilot.source_snapshot[field]:
            raise ValueError(f'Source snapshot changed: {name}')
    chunks = {c['chunk_id']: c for c in (json.loads(l) for l in (root / 'data/chunks_pilot.jsonl').read_text(encoding='utf-8').splitlines())}
    nodes = {n['canonical_id']: n for n in (json.loads(l) for l in (root / 'data/approved_for_neo4j.jsonl').read_text(encoding='utf-8').splitlines()) if 'canonical_id' in n}
    for s in pilot.sources:
        chunk = chunks[s.chunk_id]
        if s.exact_excerpt not in chunk['text'] or digest(chunk['text']) != s.chunk_sha256:
            raise ValueError(f'Source span changed: {s.key()}')
        if chunk['ka_id'] != s.ka_id or not chunk['page_start'] <= s.pdf_page_1based <= s.pdf_page_end_1based <= chunk['page_end']:
            raise ValueError('Source locator outside original chunk')
        if not any((p['source_chunk_id'] == s.chunk_id and p['support_status'] == s.graph_support for p in nodes[s.concept_id]['provenance'])):
            raise ValueError('Source is not linked to graph concept')
