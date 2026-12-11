"""Offline G1 tests: ECD spec contract, deterministic validator and reference registry.

These are fail-closed structural tests. Passing them does not show that cited
SWEBOK sentences semantically support a claim, or that any item is valid.
"""
import copy
import hashlib
import json
from pathlib import Path
import pytest
from assessment.ecd_spec import SpecContext, bundle_digest, check_spec, concept_context, load_registry, verify_local_evidence, EcdSpec
ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / 'assessment/ecd_reference/reference_specs.v1.json'
PILOT = ROOT / 'assessment/pilot_a1/pilot.v1.json'

@pytest.fixture(scope='module')
def registry():
    return load_registry(REGISTRY)

@pytest.fixture
def specs(registry):
    return {s.spec_id: s.model_dump() for s in registry.specs}

def context_for(raw, bundle=None):
    return concept_context(raw['concept_id'], ROOT, current_bundle_sha256=bundle)

def rehash(raw):
    raw['bundle_sha256'] = bundle_digest(raw['sentences'])
    return raw

def derived(raw):
    """Turn a reviewed spec into a well-formed automatically derived candidate."""
    raw = copy.deepcopy(raw)
    raw.update(origin='derived', status='candidate', review=None, trace_id='trace-test-0001', spec_id=f"DERIVED-{raw['concept_id']}", spec_version='1.0.0', supersedes=None, teaching_points=[])
    return raw

def sentence(text, chunk='KA05_3.1.1'):
    return {'id': 'E1', 'text': text, 'source_chunk_id': chunk, 'section': 'test section', 'pdf_page_start': 126, 'pdf_page_end': 126}

def test_registry_is_reproducible_and_bound_to_the_a1_snapshot(registry):
    from scripts.build_ecd_reference_specs import build
    assert build() == registry
    a1 = json.loads(PILOT.read_text(encoding='utf-8'))
    for key in ('chunks_sha256', 'graph_sha256', 'pdf_sha256'):
        assert registry.source_snapshot[key] == a1['source_snapshot'][key]
    assert registry.source_snapshot['a1_pilot_sha256'] == hashlib.sha256(PILOT.read_bytes()).hexdigest()

def test_all_nine_reference_specs_pass_and_match_local_sources(registry):
    assert len(registry.specs) == 9
    for spec in registry.specs:
        result = check_spec(spec.model_dump(), context_for(spec.model_dump(), spec.bundle_sha256))
        assert result.passed, (spec.key(), result.failures)
        assert result.origin == 'reviewed' and (not result.failures)
        assert result.scope == 'structural_preconditions_only'
        assert result.semantic_support == 'unverified'
        verify_local_evidence(spec, ROOT)

def test_reference_specs_supersede_a1_drafts_and_use_the_approved_wording(registry):
    a1 = {c['id']: c for c in json.loads(PILOT.read_text(encoding='utf-8'))['competencies']}
    approved = (ROOT / 'docs/phase1-learning-objectives.md').read_text(encoding='utf-8')
    for spec in registry.specs:
        assert spec.supersedes.id == spec.spec_id and spec.supersedes.version == a1[spec.spec_id]['version'] == '1.0.0'
        assert spec.spec_version == '2.0.0' and spec.status == 'approved' and (spec.review is not None)
        assert spec.claim in approved
        assert spec.concept_id in a1[spec.spec_id]['concept_ids']

def test_lo3_and_lo8_evidence_is_complete(specs):
    lo3 = ' '.join((s['text'] for s in specs['GSE-KA03-C03']['sentences']))
    assert '[PASSAGE:f03c2689b445f37f2b1b50b844e9eef0885d01cdee54e72ff4f37cf8960b80be]' in lo3
    lo8 = specs['GSE-KA05-C02']['sentences']
    assert len(lo8) == 5
    assert lo8[-1]['text'].startswith('A representative test suite')
    assert not any(('SOFTWARE TESTING' in s['text'] for s in lo8))

def test_tampered_reference_sentence_fails_local_source_verification(specs):
    raw = copy.deepcopy(specs['GSE-KA03-C01'])
    raw['sentences'][1]['text'] = 'Most design methods advocate tightly coupled modules.'
    with pytest.raises(ValueError, match='not found in source chunk'):
        verify_local_evidence(EcdSpec.model_validate(rehash(raw)), ROOT)

def test_builder_refuses_to_overwrite_a_different_registry(tmp_path, monkeypatch):
    from scripts import build_ecd_reference_specs as builder
    monkeypatch.setattr(builder, 'OUT', tmp_path)
    (tmp_path / builder.NAME).write_text('a previous registry')
    with pytest.raises(ValueError, match='Refusing to overwrite'):
        builder.main()
    assert (tmp_path / builder.NAME).read_text() == 'a previous registry'

def test_bloom_is_optional(specs):
    raw = copy.deepcopy(specs['GSE-KA04-C01'])
    del raw['bloom']
    assert check_spec(raw, context_for(raw)).passed

@pytest.mark.parametrize('field', ['q_matrix', 'mastery_update', 'difficulty', 'correct_index', 'question'])
def test_q_matrix_mastery_difficulty_and_keys_are_excluded(specs, field):
    raw = copy.deepcopy(specs['GSE-KA04-C01'])
    raw[field] = 1
    result = check_spec(raw, context_for(raw))
    assert not result.passed and [f.rule for f in result.failures] == ['V1']

def test_well_formed_derived_spec_passes_but_is_not_reviewed(specs):
    raw = derived(specs['GSE-KA03-C02'])
    result = check_spec(raw, context_for(raw))
    assert result.passed and result.origin == 'derived'
    assert result.semantic_support == 'unverified'

def _cohesion_evidence_for_coupling(specs):
    raw = derived(specs['GSE-KA03-C01'])
    raw['sentences'] = copy.deepcopy(specs['GSE-KA03-C02']['sentences'])
    return rehash(raw)
CASES = [('V1', 'missing claim', lambda s: {k: v for k, v in s['GSE-KA03-C01'].items() if k != 'claim'}), ('V1', 'reviewed without review record', lambda s: {**s['GSE-KA03-C01'], 'review': None}), ('V1', 'derived marked approved', lambda s: {**derived(s['GSE-KA03-C01']), 'status': 'approved'}), ('V1', 'derived without trace', lambda s: {**derived(s['GSE-KA03-C01']), 'trace_id': None}), ('V1', 'duplicate sentence id', lambda s: rehash({**s['GSE-KA03-C01'], 'sentences': [s['GSE-KA03-C01']['sentences'][0]] * 2})), ('V2', 'unknown sentence cited', lambda s: {**s['GSE-KA03-C01'], 'claim_support': ['E9']}), ('V2', 'claim cites nothing', lambda s: {**s['GSE-KA03-C01'], 'claim_support': []}), ('V2', 'evidence text edited after hashing', lambda s: {**s['GSE-KA03-C01'], 'sentences': [{**s['GSE-KA03-C01']['sentences'][0], 'text': 'Coupling is unimportant.'}, s['GSE-KA03-C01']['sentences'][1]]}), ('V3', 'heading-only evidence', lambda s: rehash({**derived(s['GSE-KA05-C02']), 'sentences': [sentence('Equivalence partitioning')], 'claim_support': ['E1'], 'expected_evidence': {**s['GSE-KA05-C02']['expected_evidence'], 'support': ['E1']}})), ('V4', "neighbouring concept's evidence", _cohesion_evidence_for_coupling), ('V5', 'claim does not start with Given', lambda s: {**s['GSE-KA03-C01'], 'claim': 'Identify the more loosely coupled design.'}), ('V5', 'unobservable action', lambda s: {**s['GSE-KA03-C01'], 'claim': 'Given two designs, explain why one is more loosely coupled.'}), ('V5', 'coordinated production action', lambda s: {**s['GSE-KA03-C01'], 'claim': 'Given two designs, identify the tighter one and design a looser alternative.'}), ('V5', 'two outcomes', lambda s: {**s['GSE-KA03-C01'], 'claim': s['GSE-KA03-C01']['claim'] + '; select a metric.'}), ('V6', 'five options', lambda s: {**s['GSE-KA03-C01'], 'task': {**s['GSE-KA03-C01']['task'], 'option_count': 5}}), ('V6', 'one distractor target', lambda s: {**s['GSE-KA03-C01'], 'task': {**s['GSE-KA03-C01']['task'], 'distractor_targets': ['Size.']}}), ('V6', 'duplicate distractor targets', lambda s: {**s['GSE-KA03-C01'], 'task': {**s['GSE-KA03-C01']['task'], 'distractor_targets': ['Size.', 'size.']}}), ('V6', 'missing inference limit', lambda s: {**s['GSE-KA03-C01'], 'expected_evidence': {**s['GSE-KA03-C01']['expected_evidence'], 'does_not_establish': '  '}})]

@pytest.mark.parametrize('rule,case,make', CASES, ids=[f'{r}-{c}' for r, c, _ in CASES])
def test_each_rule_rejects_its_defect(specs, rule, case, make):
    raw = make(specs)
    result = check_spec(raw, context_for(specs['GSE-KA03-C01'] if 'concept_id' not in raw else raw))
    assert not result.passed
    assert rule in {f.rule for f in result.failures}, result.failures

def test_v8_rejects_a_spec_bound_to_a_changed_bundle(specs):
    raw = specs['GSE-KA03-C01']
    result = check_spec(raw, context_for(raw, bundle='0' * 64))
    assert not result.passed and [f.rule for f in result.failures] == ['V8']

def test_name_only_concept_is_ineligible(specs):
    raw = derived(specs['GSE-KA03-C01'])
    raw.update(concept_id='CONCEPT::test::frameworks', concept_name='Application Frameworks', sentences=[sentence('application frameworks', chunk='KA03_2.2')], claim_support=['E1'])
    raw['expected_evidence']['support'] = ['E1']
    result = check_spec(rehash(raw), SpecContext(concept_terms=['Application Frameworks'], provenance_spans=['application frameworks']))
    assert {f.rule for f in result.failures} == {'V3'}

def test_v7_flags_normative_assumption_without_rejecting(specs):
    raw = copy.deepcopy(specs['GSE-KA04-C01'])
    raw['task']['assumptions'].append('Guards must always reject zero.')
    result = check_spec(raw, context_for(raw))
    assert result.passed
    assert [f.rule for f in result.flags] == ['V7']

def test_noun_design_is_not_treated_as_an_action(specs):
    assert 'loosely coupled design' in specs['GSE-KA03-C01']['claim']
    assert check_spec(specs['GSE-KA03-C01'], context_for(specs['GSE-KA03-C01'])).passed

def test_no_runtime_module_imports_the_new_contract():
    for folder in ('agents', 'api', 'learner_model', 'retrieval', 'auth', 'review'):
        for path in (ROOT / folder).rglob('*.py'):
            assert 'ecd_spec' not in path.read_text(encoding='utf-8', errors='ignore'), path
