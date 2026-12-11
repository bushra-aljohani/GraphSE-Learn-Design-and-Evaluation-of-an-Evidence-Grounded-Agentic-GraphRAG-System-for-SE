"""Offline fail-closed tests for A1 contracts, not educational-validity tests."""
import copy
import json
from pathlib import Path
import pytest
from pydantic import ValidationError
from assessment.foundation import Pilot, ReviewEvent, GenerationTrace, MasteryAttributionRecord, CRITERIA, load_pilot, q_matrix_proposal, verify_local_sources
ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / 'assessment/pilot_a1'

@pytest.fixture
def raw():
    return json.loads((PACK / 'pilot.v1.json').read_text(encoding='utf-8'))

def test_local_provenance_and_derived_matrix_are_reproducible():
    from scripts.build_assessment_a1_pilot import build, review_markdown
    pilot = load_pilot(PACK / 'pilot.v1.json')
    verify_local_sources(pilot, ROOT)
    assert build() == pilot
    assert review_markdown(pilot) == (PACK / 'REVIEW_PACK.md').read_text(encoding='utf-8')
    assert q_matrix_proposal(pilot) == json.loads((PACK / 'q_matrix.proposal.v1.json').read_text())

def test_exported_contracts_match_current_models():
    schemas = json.loads((PACK / 'contracts.v1.json').read_text())
    assert schemas == {'pilot': Pilot.model_json_schema(), 'review_event': ReviewEvent.model_json_schema(), 'mastery_attribution_record': MasteryAttributionRecord.model_json_schema()}

def test_builder_refuses_overwriting_different_versioned_artifact(tmp_path, monkeypatch):
    from scripts import build_assessment_a1_pilot as builder
    monkeypatch.setattr(builder, 'OUT', tmp_path)
    p = tmp_path / 'pilot.v1.json'
    p.write_text('a previous artifact')
    with pytest.raises(ValueError, match='Refusing to overwrite'):
        builder.main()
    assert p.read_text() == 'a previous artifact'
    assert not (tmp_path / 'contracts.v1.json').exists()

@pytest.mark.parametrize('edit', [lambda r: r['sources'][0].update(exact_excerpt='Invented evidence'), lambda r: r['competencies'][0]['source_refs'][0].update(version='9.0.0'), lambda r: r['competencies'][0].update(concept_ids=['invented']), lambda r: r['competencies'].append(copy.deepcopy(r['competencies'][0])), lambda r: r['blueprints'][0].update(correct_index=0), lambda r: r['blueprints'][0]['intended_bloom'].update(process='Create'), lambda r: r['blueprints'][0]['intended_bloom'].update(knowledge='Difficulty'), lambda r: r['blueprints'][1].update(pool='entry_pretest'), lambda r: r['blueprints'][1].update(split='held_out'), lambda r: r['mappings'][0]['entries'][0].update(required=0), lambda r: r['mappings'][13].update(proposed_mastery_concept_id='CONCEPT::Technique::0717'), lambda r: r['mappings'][0].update(initial_review_event_ids=['invented-review']), lambda r: r['worked_items'][0]['mapping'].update(version='2.0.0'), lambda r: r['worked_items'][0].update(correct_index=99), lambda r: r['worked_items'][0].update(status='approved'), lambda r: r['worked_items'][0].update(approval_event_id='invented-approval'), lambda r: r['worked_items'][0].update(options=['Same', 'same', 'third']), lambda r: r['worked_items'][0]['generation'].update(source_snapshot_sha256='other-snapshot')])
def test_rejects_unsafe_or_inconsistent_draft_edits(raw, edit):
    edit(raw)
    with pytest.raises(ValidationError):
        Pilot.model_validate(raw)

def test_q_matrix_uses_required_mappings_not_context(raw):
    raw['mappings'][0]['entries'].append({'competency': {'id': 'GSE-KA03-C03', 'version': '1.0.0'}, 'required': 0, 'rationale': 'Context only; not required in this proposed solution.', 'source_refs': [{'id': 'SWEBOK-KA03-C03', 'version': '1.0.0'}]})
    result = q_matrix_proposal(Pilot.model_validate(raw))
    assert result['rows'][0]['values'] == [1, 0, 0, 0, 0, 0, 0, 0, 0]
    assert result['rows'][13]['values'] == [0, 0, 0, 1, 0, 0, 1, 0, 0]
    assert sum((r['item_exists'] for r in result['rows'])) == 3

def review():
    return {'id': 'review-1', 'version': '1.0.0', 'target': {'id': 'ITEM-KA03-C01-01', 'version': '1.0.0'}, 'actor_kind': 'human', 'authenticated_subject_id': 'synthetic-authenticated-reviewer', 'stage': 'initial', 'submitted_at': '2026-10-15T00:00:00Z', 'supersedes_event_id': None, 'rubric_version': '1.0.0', 'scores': {c: 4 for c in CRITERIA}, 'rationales': {c: 'Synthetic contract test; not a real review.' for c in CRITERIA}, 'reviewed_bloom': {'process': 'Understand', 'knowledge': 'Conceptual', 'reasoning': 'Test rationale'}, 'mapping_decisions': {'GSE-KA03-C01@1.0.0': 'required'}, 'decision': 'accept', 'evidence_refs': [{'id': 'SWEBOK-KA03-C01', 'version': '1.0.0'}], 'adjudicates_event_ids': [], 'serious_error': False, 'prior_rating_visibility': 'hidden'}

def test_independent_bloom_rating_does_not_overwrite_intention():
    pilot = load_pilot(PACK / 'pilot.v1.json')
    r = ReviewEvent.model_validate(review())
    assert r.reviewed_bloom.process == 'Understand'
    assert pilot.blueprints[0].intended_bloom.process == 'Analyze'

@pytest.mark.parametrize('change', [{'authenticated_subject_id': None}, {'actor_kind': 'llm'}, {'prior_rating_visibility': 'adjudication_only'}, {'scores': {}}, {'scores': {c: 6 for c in CRITERIA}}])
def test_review_contract_rejects_unattributed_unblinded_or_incomplete_ratings(change):
    r = review()
    r.update(change)
    with pytest.raises(ValidationError):
        ReviewEvent.model_validate(r)

def test_model_trace_requires_original_generation_evidence(raw):
    trace = raw['worked_items'][0]['generation']
    trace['method'] = 'model_generation'
    with pytest.raises(ValidationError, match='original output'):
        GenerationTrace.model_validate(trace)

def test_repeated_exposure_cannot_be_marked_independent_without_justification():
    record = {'id': 'update1', 'version': '1.0.0', 'item': {'id': 'i1', 'version': '1.0.0'}, 'mapping': {'id': 'm1', 'version': '1.0.0'}, 'family_id': 'f1', 'attempt_id': 'a1', 'student_pseudonym': 'synthetic', 'policy': {'id': 'concept-attribution', 'version': '1.0.0'}, 'target_concept_id': 'c1', 'decision': 'eligible_update', 'reason': 'test', 'idempotency_key': 'a1:item1:policy1', 'retake_of_attempt_id': 'a0', 'prior_item_exposures': 1, 'prior_family_exposures': 1, 'independent_evidence_justification': None}
    with pytest.raises(ValidationError, match='Repeated exposure'):
        MasteryAttributionRecord.model_validate(record)
    record['decision'] = 'score_only'
    assert MasteryAttributionRecord.model_validate(record).decision == 'score_only'

def test_source_verification_rejects_changed_snapshot(raw, tmp_path):
    (tmp_path / 'data').mkdir()
    (tmp_path / 'data/chunks_pilot.jsonl').write_text('changed source')
    with pytest.raises(ValueError, match='Source snapshot changed'):
        verify_local_sources(Pilot.model_validate(raw), tmp_path)
