"""Phase 1 ECD research pipeline (G3-G5): evidence -> specification -> item -> judge.

Offline research mode only. It orchestrates the existing MCQ Author and Item
Judge under one generation trace; it is not an agent. Nothing in Quiz Me, the
student question bank, the API or BKT imports it, and it never reads or writes
student data: research items exist only in their own trace events and in the
batch script's output files (namespace ``mcq-ecd-v1``), never in ``test_item``.

Order and gates (each gate stops before the next model call):
1. Evidence. Reviewed reference concepts use their approved, hashed bundle,
   verified against the local chunks (G1). Other concepts use the G2 expanded
   bundle, verified by ``verify_bundle``. A G2 outcome other than ``passage`` is
   ineligible: no model call.
2. Specification. Reviewed: registry lookup, no call. Derived: up to two calls
   of the Author's specification stage; the model may abstain. The server
   assembles the specification (sentences and hash come from the bundle, never
   from the model) and the G1 validator checks it. A rejected or abstained
   specification never reaches the item call.
3. Item. Up to three Author attempts for the validated specification.
4. Judge. One combined, advisory review of the final candidate. A failed or
   invalid verdict counts as not accepted.

A located passage is structurally available evidence, not semantic sufficiency.
"""
from __future__ import annotations
import hashlib
from contextlib import contextmanager
from pathlib import Path
from agents import item_judge_agent, mcq_agent
from assessment.ecd_evidence import EXPANDER_VERSION, SourceIndex, contiguous_pairs, expand_concept, verify_bundle
from assessment.ecd_spec import TASK_MODEL_SCHEMA_VERSION, EcdSpec, ReferenceRegistry, SpecContext, bundle_digest, check_spec, concept_context, load_registry, verify_local_evidence
from assessment.ecd_task_models import ROLE_CHECK_VERSION, TASK_MODELS_VERSION, check_task_model, concept_terms, stating_sentences, template_fields
from eval.cost_ledger import audit_hash
from learner_model.question_registry import stem_key
PIPELINE_VERSION = 'ecd-research-pipeline-v1'
NAMESPACE = 'mcq-ecd-v1'
MAX_SPEC_ATTEMPTS = 2
MAX_ITEM_ATTEMPTS = 3
ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = ROOT / 'assessment/ecd_reference/reference_specs.v1.json'
KNOWLEDGE_REGISTRY_PATH = ROOT / 'assessment/ecd_reference/reference_specs.knowledge.json'
DESIGNS = ('knowledge-v3', 'application-v2')
STATUSES = ('recorded', 'ineligible', 'abstained', 'spec_rejected', 'reviewed_spec_invalid', 'item_rejected')

def _code_hashes() -> dict[str, str]:
    files = [ROOT / 'assessment/ecd_pipeline.py', ROOT / 'assessment/ecd_spec.py', ROOT / 'assessment/ecd_evidence.py', ROOT / 'assessment/ecd_task_models.py', ROOT / 'agents/item_judge_agent.py', ROOT / 'assessment/ecd_judge_rubric.v1.json', ROOT / 'assessment/ecd_judge_rubric.v2.json', ROOT / 'assessment/ecd_judge_rubric.v3.json']
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}

def _assemble(raw: dict, concept: dict, bundle, trace_id: str) -> dict:
    """Server-side specification: identity, evidence and status come from the
    pipeline; only claim, expected evidence, task and teaching points come from
    the model. Missing or wrong-typed model fields are left for V1 to reject."""
    task = raw.get('task') if isinstance(raw.get('task'), dict) else {}
    return {'schema_version': '1.0.0', 'spec_id': f"DERIVED::{concept['canonical_id']}::{bundle.bundle_sha256[:12]}", 'spec_version': '1.0.0', 'origin': 'derived', 'status': 'candidate', 'supersedes': None, 'concept_id': concept['canonical_id'], 'concept_name': concept['name'], 'ka_id': bundle.ka_id, 'sentences': [s.model_dump() for s in bundle.sentences], 'bundle_sha256': bundle.bundle_sha256, 'claim': raw.get('claim'), 'claim_support': raw.get('claim_support'), 'expected_evidence': raw.get('expected_evidence'), 'task': {**{k: task.get(k) for k in ('given_information', 'assumptions', 'option_count', 'distractor_targets')}, 'response_format': 'single_best_answer'}, 'teaching_points': raw.get('teaching_points'), 'bloom': None, 'review': None, 'trace_id': trace_id}

def _assemble_task_model(raw: dict, concept: dict, bundle, trace_id: str) -> dict:
    """v3 server-side specification (D3): the model chose the template, cited
    sentences and wrote distractor targets and teaching points; the claim,
    expected evidence, task and Bloom label come from the template."""
    return {'schema_version': TASK_MODEL_SCHEMA_VERSION, 'spec_id': f"DERIVED::{concept['canonical_id']}::{bundle.bundle_sha256[:12]}", 'spec_version': '1.0.0', 'origin': 'derived', 'status': 'candidate', 'supersedes': None, 'concept_id': concept['canonical_id'], 'concept_name': concept['name'], 'ka_id': bundle.ka_id, 'sentences': [s.model_dump() for s in bundle.sentences], 'bundle_sha256': bundle.bundle_sha256, **template_fields(raw['template_id'], concept['name'], raw['claim_support'], raw['distractor_targets'], raw.get('contrast_concept')), 'teaching_points': raw['teaching_points'], 'review': None, 'trace_id': trace_id}

@contextmanager
def _tag_errors(trace):
    """Attach the trace id to an escaping failure so the batch can account for it."""
    try:
        yield
    except BaseException as exc:
        try:
            exc.ecd_trace_id = trace.trace_id
        except AttributeError:
            pass
        raise

def _failures(check) -> list[str]:
    return [f'{f.rule}: {f.detail}' for f in check.failures]

class Pipeline:
    """Shared, read-only sources for a batch: the G2 index and the reviewed registry."""

    def __init__(self, index: SourceIndex | None=None, registry: ReferenceRegistry | None=None, root: Path=ROOT, design: str='knowledge-v3'):
        if design not in DESIGNS:
            raise ValueError(f'design must be one of {DESIGNS}')
        self.root = root
        self.design = design
        self.index = index or SourceIndex.from_root(root)
        if registry is None:
            path = REGISTRY_PATH if design == 'application-v2' else KNOWLEDGE_REGISTRY_PATH
            registry = load_registry(path) if path.exists() else None
        self.registry = registry
        self.reviewed = {s.concept_id: s for s in registry.specs} if registry else {}
        self.reference_ids = frozenset((s.concept_id for s in load_registry(REGISTRY_PATH).specs))

    @property
    def knowledge(self) -> bool:
        return self.design == 'knowledge-v3'

    def stating(self, concept: dict, bundle) -> list[str]:
        """Evidence-role check (knowledge design): sentence IDs that state something about the concept."""
        return stating_sentences(bundle.sentences, concept_terms(concept['name'], concept.get('aliases')), contiguous_pairs(bundle, self.index))

    def path(self, concept_id: str, spec_source: str='auto') -> str:
        """'reviewed', 'derived', 'mention_only' (knowledge design: no stating
        sentence, so no call) or 'ineligible', without any model call."""
        if spec_source == 'auto' and concept_id in self.reviewed:
            return 'reviewed'
        concept = self.index.concepts[concept_id]
        bundle = expand_concept(concept, self.index)
        if bundle.outcome != 'passage':
            return 'ineligible'
        return 'mention_only' if self.knowledge and (not self.stating(concept, bundle)) else 'derived'

    def run(self, concept_id: str, *, spec_source: str='auto', judge: bool=True) -> dict:
        """Run one concept. ``spec_source='derive'`` derives a specification even
        for a reviewed concept (G6 blind comparison); the reviewed spec is never
        shown to the model."""
        if spec_source not in ('auto', 'derive'):
            raise ValueError("spec_source must be 'auto' or 'derive'")
        concept = self.index.concepts[concept_id]
        bundle = expand_concept(concept, self.index)
        reviewed = self.reviewed.get(concept_id) if spec_source == 'auto' else None
        ka_id = reviewed.ka_id if reviewed else bundle.ka_id
        key = f'{NAMESPACE}::{ka_id}::{concept_id}'
        with mcq_agent.generation_trace(concept['name'], concept_id=concept_id, ka_id=ka_id, item_key=key, pipeline=PIPELINE_VERSION, mode='research', spec_source=spec_source, max_spec_attempts=MAX_SPEC_ATTEMPTS, max_generation_attempts=MAX_ITEM_ATTEMPTS) as trace, _tag_errors(trace):
            result = {'concept_id': concept_id, 'concept_name': concept['name'], 'ka_id': ka_id, 'trace_id': trace.trace_id, 'stratum': bundle.stratum, 'evidence_outcome': bundle.outcome, 'spec_path': 'reviewed' if reviewed else 'derived', 'status': None, 'reason': None, 'research_key': None, 'acceptance_status': None}
            trace.emit('ecd_pipeline_started', pipeline_version=PIPELINE_VERSION, expander_version=EXPANDER_VERSION, source_snapshot=self.index.snapshot, registry_snapshot=self.registry.source_snapshot if self.registry else None, code_sha256=_code_hashes(), design=self.design, task_models_version=TASK_MODELS_VERSION if self.knowledge else None, role_check_version=ROLE_CHECK_VERSION if self.knowledge else None, judge_model=item_judge_agent.ECD_JUDGE_MODEL if self.knowledge else None, prompts={name: {'version': v, 'sha256': audit_hash(p)} for name, v, p in ((('spec', mcq_agent.SPEC_PROMPT_VERSION, mcq_agent.SPEC_PROMPT), ('item', mcq_agent.ECD_PROMPT_VERSION, mcq_agent.ECD_PROMPT), ('judge', item_judge_agent.ECD_JUDGE_PROMPT_VERSION, item_judge_agent.ECD_SYSTEM)) if self.knowledge else (('spec', mcq_agent.SPEC_PROMPT_VERSION_V2, mcq_agent.SPEC_PROMPT_V2), ('item', mcq_agent.ECD_PROMPT_VERSION_V1, mcq_agent.ECD_PROMPT_V1), ('judge', item_judge_agent.ECD_JUDGE_PROMPT_VERSION_V2, item_judge_agent.ECD_SYSTEM_V2)))}, judge_rubric_sha256=audit_hash(item_judge_agent.ECD_RUBRIC if self.knowledge else item_judge_agent.ECD_RUBRIC_V2))
            verify_bundle(bundle, self.index)
            trace.emit('evidence_bundle', bundle=bundle.model_dump(), record_sha256=bundle.record_sha256, bundle_sha256=bundle.bundle_sha256, outcome=bundle.outcome, stratum=bundle.stratum, semantic_sufficiency=bundle.semantic_sufficiency)

            def finish(status, reason=None, **extra):
                result.update(status=status, reason=reason, **extra)
                trace.outcome = status
                trace.emit('ecd_pipeline_finished', status=status, reason=reason, research_key=result['research_key'], acceptance_status=result['acceptance_status'])
                return result
            spec = self._reviewed_spec(reviewed, trace) if reviewed else self._derived_spec(concept, bundle, trace)
            if isinstance(spec, tuple):
                return finish(*spec)
            citations = mcq_agent.spec_citations(spec)
            failures = []
            item = None
            for _ in range(MAX_ITEM_ATTEMPTS):
                try:
                    feedback = failures[-1] if failures and spec.get('task_model') else None
                    item = mcq_agent.generate_mcq(concept['name'], citations, spec=spec, feedback=feedback)
                    break
                except (ValueError, TypeError) as exc:
                    failures.append(str(exc))
                    trace.emit('candidate_rejected', attempt_id=trace.last_attempt_id, reason='author_validation', detail=str(exc))
            if item is None:
                return finish('item_rejected', failures[-1], item_failures=failures)
            verdict, judge_status = (None, 'not_run')
            if judge:
                try:
                    verdict = item_judge_agent.judge_ecd_item(spec, item, citations)
                    judge_status = 'completed'
                except mcq_agent.GenerationAuditError:
                    raise
                except (ValueError, TypeError) as exc:
                    judge_status = 'invalid_verdict'
                    trace.emit('judge_not_accepted', attempt_id=trace.last_attempt_id, reason='invalid_verdict', detail=str(exc))
                except Exception as exc:
                    judge_status = 'failed'
                    trace.emit('judge_not_accepted', attempt_id=trace.last_attempt_id, reason='judge_failed', exception_type=type(exc).__name__)
            passed = bool(verdict and verdict['auto_check_passed'])
            acceptance = 'ecd_auto_checked' if passed else 'ecd_not_accepted'
            reasons = [] if passed else [f'judge_{judge_status}'] if verdict is None else [r for r, bad in (('judge_decision_' + verdict['decision'], verdict['decision'] != 'accept'), ('judge_key_disagreement', not verdict['key_agreement']), ('judge_score_below_3', min((s for s in verdict['scores'].values() if s != 'n/a')) < 3), ('judge_assumptions_contradictory', verdict.get('assumptions_contradictory') is True), ('judge_invalidating_flaw', verdict.get('invalidating_flaw') is True)) if bad] + [f'judge_checklist_{c}' for c in verdict.get('checklist_failed', [])]
            research_key = f'{key}::{trace.trace_id}'
            result.update(research_key=research_key, acceptance_status=acceptance)
            trace.emit('release_decision', research_key=research_key, release='research_only', served_to_students=False, acceptance_status=acceptance, human_review='pending', reasons=reasons, judge_status=judge_status)
            trace.emit('research_item_recorded', research_key=research_key, namespace=NAMESPACE, item=item, spec=spec, spec_key=f"{spec['spec_id']}@{spec['spec_version']}", judge=verdict, judge_status=judge_status, acceptance_status=acceptance, stem_key=stem_key(item['question']), bundle_sha256=spec['bundle_sha256'], evidence_record_sha256=bundle.record_sha256)
            return finish('recorded', None if passed else ','.join(reasons), item=item, spec_key=f"{spec['spec_id']}@{spec['spec_version']}", judge=verdict, judge_status=judge_status)

    def _reviewed_spec(self, reviewed: EcdSpec, trace):
        """Decision 2: a reviewed spec binds to its own approved bundle, which must
        still match the local source (decision 1: G1's verifier for G1 bundles)."""
        raw = reviewed.model_dump()
        try:
            verify_local_evidence(reviewed, self.root)
        except ValueError as exc:
            trace.emit('spec_rejected', spec_key=reviewed.key(), origin='reviewed', failures=[str(exc)])
            return ('reviewed_spec_invalid', str(exc))
        check = check_spec(raw, concept_context(reviewed.concept_id, self.root, current_bundle_sha256=bundle_digest(reviewed.sentences)))
        trace.emit('spec_lookup', spec_key=reviewed.key(), origin='reviewed', spec=raw)
        failures = _failures(check) + (check_task_model(raw) if raw.get('task_model') else [])
        if failures:
            trace.emit('spec_rejected', spec_key=reviewed.key(), origin='reviewed', failures=failures)
            return ('reviewed_spec_invalid', '; '.join(failures))
        trace.emit('spec_validated', spec_key=reviewed.key(), origin='reviewed', check=check.model_dump())
        return raw

    def _derived_spec(self, concept: dict, bundle, trace):
        if bundle.outcome != 'passage':
            reasons = sorted({f'{r.outcome}: {r.detail}' for r in bundle.provenance})
            trace.emit('spec_ineligible', evidence_outcome=bundle.outcome, reasons=reasons)
            return ('ineligible', bundle.outcome)
        citations = mcq_agent.spec_citations({'concept_id': concept['canonical_id'], 'sentences': [s.model_dump() for s in bundle.sentences]})
        context = concept_context(concept['canonical_id'], self.root, current_bundle_sha256=bundle.bundle_sha256)
        stating = self.stating(concept, bundle) if self.knowledge else None
        if self.knowledge and (not stating):
            trace.emit('spec_abstained', origin='server_gate', reason_code='mention_only', role_check_version=ROLE_CHECK_VERSION, reason='no evidence sentence states what the concept is, does, is for or requires')
            return ('abstained', 'mention_only')
        context = SpecContext.model_validate({**context.model_dump(), 'contiguous_pairs': contiguous_pairs(bundle, self.index), 'stating_sentences': stating})
        if self.knowledge:
            trace.emit('evidence_roles', role_check_version=ROLE_CHECK_VERSION, stating_sentences=stating)
        call = mcq_agent.SPEC_CALL if self.knowledge else mcq_agent.SPEC_CALL_V2
        feedback = None
        for _ in range(MAX_SPEC_ATTEMPTS):
            try:
                raw = mcq_agent.derive_spec(concept['name'], context.concept_terms, citations, feedback, call=call, stating=stating)
            except (ValueError, TypeError) as exc:
                feedback = [f'output: {exc}']
                trace.emit('spec_rejected', attempt_id=trace.last_attempt_id, origin='derived', failures=feedback)
                continue
            if raw['abstain']:
                trace.emit('spec_abstained', attempt_id=trace.last_attempt_id, reason_code=raw['reason_code'], reason=raw['reason'])
                return ('abstained', raw['reason_code'])
            spec = (_assemble_task_model if self.knowledge else _assemble)(raw, concept, bundle, trace.trace_id)
            check = check_spec(spec, context)
            template_failures = check_task_model(spec, stating) if self.knowledge else []
            if check.passed and (not template_failures):
                spec['status'] = 'auto_validated'
                trace.emit('spec_validated', attempt_id=trace.last_attempt_id, spec_key=f"{spec['spec_id']}@1.0.0", origin='derived', spec=spec, check=check.model_dump())
                return spec
            feedback = _failures(check) + [f'template: {f}' for f in template_failures]
            trace.emit('spec_rejected', attempt_id=trace.last_attempt_id, origin='derived', spec=spec, failures=feedback, check=check.model_dump())
        return ('spec_rejected', '; '.join(feedback or []))

def legacy_citations(index: SourceIndex, concept_id: str) -> list[dict]:
    """The legacy Author's evidence rebuilt from the hashed local export, in the
    shape and order of ``engine.citations_for_node`` (exact provenance spans).
    Parity with the live graph is a precondition of any release (decision 3)."""
    concept = index.concepts[concept_id]
    rows = []
    for p in sorted(concept['provenance'], key=lambda p: (p.get('page') or 0, p['source_chunk_id'])):
        chunk = index.chunks.get(p['source_chunk_id'], {})
        rows.append({'node_id': concept_id, 'concept': concept['name'], 'ka': chunk.get('ka_id'), 'section': chunk.get('breadcrumb'), 'page': p.get('page'), 'source_text_span': p['source_text_span']})
    return rows

def run_legacy_baseline(pipeline: Pipeline, concept_id: str) -> dict:
    """G6 comparison arm: the unchanged two-argument Author on exact provenance,
    under a research trace. Never stored in the student bank, never judged as
    accepted; a legacy item is at most an existing item (condition 5)."""
    concept = pipeline.index.concepts[concept_id]
    citations = legacy_citations(pipeline.index, concept_id)
    key = f'{NAMESPACE}-legacy-baseline::{concept_id}'
    with mcq_agent.generation_trace(concept['name'], concept_id=concept_id, item_key=key, pipeline=PIPELINE_VERSION, mode='research', arm='legacy_baseline', max_generation_attempts=MAX_ITEM_ATTEMPTS) as trace, _tag_errors(trace):
        result = {'concept_id': concept_id, 'concept_name': concept['name'], 'trace_id': trace.trace_id, 'arm': 'legacy_baseline', 'status': None, 'reason': None, 'acceptance_status': 'legacy_existing'}
        failures = []
        for _ in range(MAX_ITEM_ATTEMPTS):
            try:
                item = mcq_agent.generate_mcq(concept['name'], citations)
            except (ValueError, TypeError) as exc:
                failures.append(str(exc))
                trace.emit('candidate_rejected', attempt_id=trace.last_attempt_id, reason='author_validation', detail=str(exc))
                if not citations:
                    break
                continue
            research_key = f'{key}::{trace.trace_id}'
            trace.emit('research_item_recorded', research_key=research_key, namespace=f'{NAMESPACE}-legacy-baseline', item=item, spec=None, judge=None, acceptance_status='legacy_existing', stem_key=stem_key(item['question']))
            trace.outcome = 'recorded'
            result.update(status='recorded', research_key=research_key, item=item)
            return result
        trace.outcome = 'item_rejected'
        result.update(status='item_rejected', reason=failures[-1] if failures else None)
        return result
