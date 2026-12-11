"""Offline tests for the G6 development revision (17 October 2026).

1. Derivation prompt v2 permits applying stated definitions to labelled
   scenarios and still abstains on name-only or mention-only evidence.
2. The spec call uses a strict JSON schema with a required teaching_points list.
3. V4 accepts a pronoun continuation only within a verified passage.
4. Judge rubric v2 separates scenario facts from technical rules; the key is
   still withheld and the nine criteria are unchanged.
5. Contradictory assumptions are an explicit judge flag for human review.
Previous prompt and rubric versions and the G6 outputs are preserved.

Since decisions D1-D5 these versions belong to the retired application-v2 design,
which stays reproducible: the tests use the explicit *_V2 names.
"""
import copy
import json
import sqlite3
from pathlib import Path
import pytest
from agents import item_judge_agent, mcq_agent
from assessment.ecd_evidence import SourceIndex, contiguous_pairs, expand_concept
from assessment.ecd_spec import SpecContext, VALIDATOR_VERSION, bundle_digest, check_spec, concept_context, load_registry
from eval.cost_ledger import audit_hash
from tests.test_ecd_pipeline import DERIVED, SEPARATION, Provider, audit, isolated, item, report, shared, verdict
ROOT = Path(__file__).resolve().parents[1]
DETAILED_DESIGN = 'CONCEPT::Concept::0058'
G6 = ROOT / 'assessment/ecd_research/g6-dev-1'

@pytest.fixture(scope='module')
def index():
    return SourceIndex.from_root(ROOT)

def derived_on(bundle, claim_support):
    spec = copy.deepcopy(load_registry(ROOT / 'assessment/ecd_reference/reference_specs.v1.json').specs[0].model_dump())
    spec.update(origin='derived', status='candidate', review=None, trace_id='trace-test', spec_id='DERIVED-test', spec_version='1.0.0', supersedes=None, teaching_points=[], concept_id=bundle.concept_id, concept_name=bundle.concept_name, sentences=[s.model_dump() for s in bundle.sentences], bundle_sha256=bundle.bundle_sha256, claim_support=claim_support)
    spec['expected_evidence'] = {**spec['expected_evidence'], 'support': claim_support}
    return spec

def synthetic(texts):
    sentences = [{'id': f'E{i}', 'text': t, 'source_chunk_id': 'KA03_2.2', 'section': 's', 'pdf_page_start': 90, 'pdf_page_end': 90} for i, t in enumerate(texts, 1)]
    return (sentences, bundle_digest(sentences))

def test_pronoun_continuation_passes_only_with_verified_adjacency(index):
    bundle = expand_concept(index.concepts[DETAILED_DESIGN], index)
    assert bundle.sentences[1].text.startswith('It specifies')
    spec = derived_on(bundle, ['E2'])
    plain = concept_context(DETAILED_DESIGN, ROOT, current_bundle_sha256=bundle.bundle_sha256)
    assert 'V4' in {f.rule for f in check_spec(spec, plain).failures}
    verified = SpecContext.model_validate({**plain.model_dump(), 'contiguous_pairs': contiguous_pairs(bundle, index)})
    result = check_spec(spec, verified)
    assert result.passed and result.validator_version == VALIDATOR_VERSION == '1.2.0'
    assert [f.rule for f in result.flags if 'pronoun continuation' in f.detail] == ['V4']

@pytest.mark.parametrize('texts,pairs,why', [(['Cohesion is a measure of association within a module.', 'It guides how a module is organized here.'], [['E1', 'E2']], 'another concept is the subject'), (['Detailed design and testing proceed together in stages.', 'It specifies the internal structure of components.'], [['E1', 'E2']], 'coordinated subject'), (['Detailed design proceeds within high-level constraints here.', 'It specifies the internal structure of components.'], [], 'adjacency not verified'), (['Detailed design proceeds within high-level constraints here.', 'This specifies the internal structure of components.'], [['E1', 'E2']], "'This' is not allowed"), (['Detailed design proceeds within high-level constraints here.', 'Other text sits between the two sentences now.', 'It specifies the internal structure of components.'], [['E1', 'E2']], 'not the directly preceding sentence')])
def test_ambiguous_or_cross_concept_references_are_rejected(texts, pairs, why):
    sentences, digest = synthetic(texts)
    base = derived_on(type('B', (), {'concept_id': DETAILED_DESIGN, 'concept_name': 'Detailed Design', 'sentences': [], 'bundle_sha256': digest})(), [f'E{len(texts)}'])
    base.update(sentences=sentences, bundle_sha256=digest)
    context = SpecContext(concept_terms=['Detailed Design'], provenance_spans=['Detailed Design'], contiguous_pairs=pairs)
    assert 'V4' in {f.rule for f in check_spec(base, context).failures}, why

def test_contiguous_pairs_stop_at_passage_boundaries(index):
    bundle = expand_concept(index.concepts[DETAILED_DESIGN], index)
    pairs = contiguous_pairs(bundle, index)
    assert ['E1', 'E2'] in pairs and len(pairs) < len(bundle.sentences) - 1

def test_the_nine_reviewed_specs_still_pass_unchanged_rules():
    for spec in load_registry(ROOT / 'assessment/ecd_reference/reference_specs.v1.json').specs:
        raw = spec.model_dump()
        result = check_spec(raw, concept_context(spec.concept_id, ROOT, current_bundle_sha256=spec.bundle_sha256))
        assert result.passed and (not any(('pronoun' in f.detail for f in result.flags)))

def test_prompt_v2_permits_scenario_application_and_keeps_abstention_and_no_outside_rules():
    p = mcq_agent.SPEC_PROMPT_V2
    assert mcq_agent.SPEC_PROMPT_VERSION_V2 == 'ecd-spec-derivation-v2'
    assert 'apply it to a\nconcrete scenario' in p and 'labelled scenario facts' in p
    assert 'only names or mentions the concept' in p and 'Never fill a gap with outside software' in p
    assert 'never\n  state a general software engineering rule' in p and 'must not contradict each other' in p

def _strict(schema):
    if 'anyOf' in schema:
        return all((_strict(s) for s in schema['anyOf']))
    if schema.get('type') == 'object' or schema.get('properties'):
        return schema.get('additionalProperties') is False and set(schema['required']) == set(schema['properties']) and all((_strict(v) for v in schema['properties'].values()))
    if 'items' in schema:
        return _strict(schema['items'])
    return True

def test_spec_schema_follows_strict_mode_rules_and_requires_a_teaching_points_list():
    fmt = mcq_agent.SPEC_CALL_V2.response_format
    assert fmt['type'] == 'json_schema' and fmt['json_schema']['strict'] is True
    schema = fmt['json_schema']['schema']
    assert _strict(schema)
    assert schema['properties']['teaching_points'] == {'type': 'array', 'items': {'type': 'string'}}
    assert set(schema['properties']['reason_code']['enum']) == {*mcq_agent.ABSTAIN_REASONS, None}

def test_spec_request_carries_the_schema_while_other_calls_keep_json_mode(isolated, monkeypatch, shared):
    provider = Provider(monkeypatch, spec=[DERIVED], item=[item()], judge=[verdict()])
    shared.run(SEPARATION)
    by_kind = {r['kind']: r['body']['response_format'] for r in provider.requests}
    assert by_kind['spec'] == mcq_agent.SPEC_SCHEMA_V2
    assert by_kind['item'] == by_kind['judge'] == {'type': 'json_object'}

@pytest.mark.parametrize('points', [None, [], [''], 'one point'])
def test_missing_or_empty_teaching_points_are_a_rejected_attempt_then_repaired(isolated, monkeypatch, shared, points):
    provider = Provider(monkeypatch, spec=[{**DERIVED, 'teaching_points': points}, DERIVED], item=[item()], judge=[verdict()])
    result = shared.run(SEPARATION)
    assert result['status'] == 'recorded'
    assert 'teaching_points' in provider.bodies('spec')[1]['messages'][1]['content']

def test_abstention_under_the_schema_needs_no_specification_fields(isolated, monkeypatch, shared):
    abstain = {'abstain': True, 'reason_code': 'insufficient_evidence', 'reason': 'Name only.', 'claim': None, 'claim_support': None, 'expected_evidence': None, 'task': None, 'teaching_points': []}
    provider = Provider(monkeypatch, spec=[abstain])
    assert shared.run(SEPARATION)['status'] == 'abstained' and provider.count('item') == 0

def test_rubric_v2_keeps_the_nine_criteria_scale_and_withheld_key():
    v1, v2 = (item_judge_agent.ECD_RUBRIC_V1, item_judge_agent.ECD_RUBRIC_V2)
    assert v2['version'] == 'ecd-judge-rubric-v2' and list(v1['criteria']) == list(v2['criteria'])
    assert v1['ordinal_scale'] == v2['ordinal_scale'] and v1['decision_values'] == v2['decision_values']
    assert 'NOT over-inference' in v2['criteria']['claim_supported']
    assert 'define a term locally' in v2['criteria']['assumptions_legitimate']
    payload = item_judge_agent.judge_payload(DERIVED | {'concept_name': 'x'}, {**item(), 'support_ref': 0}, [{'sentence_id': 'E1', 'source_text_span': 's', 'section': 't', 'page': 1}])
    assert 'correct_index' not in json.dumps(payload) and item()['explanation'] not in json.dumps(payload)

def test_contradictory_assumptions_are_flagged_and_never_auto_checked(isolated, monkeypatch, shared):
    Provider(monkeypatch, spec=[DERIVED], item=[item()], judge=[verdict(assumptions_contradictory=True)])
    result = shared.run(SEPARATION)
    assert result['acceptance_status'] == 'ecd_not_accepted' and 'judge_assumptions_contradictory' in result['reason']
    assert result['judge']['assumptions_contradictory'] is True and result['judge']['rubric_version'] == 'ecd-judge-rubric-v2'

def test_a_verdict_without_the_contradiction_flag_is_invalid(isolated, monkeypatch, shared):
    bad = verdict()
    del bad['assumptions_contradictory']
    Provider(monkeypatch, spec=[DERIVED], item=[item()], judge=[bad])
    assert 'judge_invalid_verdict' in shared.run(SEPARATION)['reason']

def test_previous_prompt_and_rubric_versions_are_preserved():
    assert (ROOT / 'assessment/ecd_judge_rubric.v1.json').exists() and item_judge_agent.ECD_RUBRIC_V1['version'] == 'ecd-judge-rubric-v1'
    assert 'ABSTAIN. Abstaining is a correct outcome' in mcq_agent.SPEC_PROMPT_V1
    assert item_judge_agent.ECD_SYSTEM_V1 != item_judge_agent.ECD_SYSTEM

@pytest.mark.skipif(not (G6 / 'export.json').exists() or not (ROOT / 'runs.db').exists(), reason='local G6 outputs not present')
def test_g6_traces_still_match_the_v1_prompts_and_outputs_are_untouched():
    conn = sqlite3.connect((ROOT / 'runs.db').as_uri() + '?mode=ro', uri=True)
    try:
        started = [json.loads(r[0]) for r in conn.execute("SELECT request_json FROM runs WHERE category='MCQTrace' AND step='ecd_pipeline_started'")]
    finally:
        conn.close()
    g6 = [e for e in started if e['timestamp'].startswith('2026-10-17') and e['prompts']['spec']['version'] == 'ecd-spec-derivation-v1']
    assert len(g6) >= 42
    assert {e['prompts']['spec']['sha256'] for e in g6} == {audit_hash(mcq_agent.SPEC_PROMPT_V1)}
    assert {e['prompts']['judge']['sha256'] for e in g6} == {audit_hash(item_judge_agent.ECD_SYSTEM_V1)}
    rows = (G6 / 'results.jsonl').read_text(encoding='utf-8').splitlines()
    assert len(rows) == 66 and (G6 / 'defect_test/predictions.jsonl').exists()

@pytest.mark.skipif(not (G6 / 'review_blind.jsonl').exists(), reason='local G6 outputs not present')
def test_review_pack_is_phased_blind_and_its_sheets_are_checked(tmp_path):
    import csv
    import shutil
    from scripts import build_review_pack as pack
    (tmp_path / 'g6').mkdir()
    for name in ('review_blind.jsonl', 'review_key.json'):
        shutil.copyfile(G6 / name, tmp_path / 'g6' / name)
    target = pack.build('g6', out=tmp_path)
    phase1 = [json.loads(l) for l in (target / 'phase1_items.jsonl').read_text(encoding='utf-8').splitlines()]
    assert len(phase1) == 48 and all((set(r) == {'review_id', 'concept_name', 'ka_id', 'question', 'options'} for r in phase1))
    shared_files = [p for p in target.rglob('*') if p.is_file() and 'sealed' not in p.parts]
    text = ''.join((p.read_text(encoding='utf-8') for p in shared_files if p.name != 'phase3_key.jsonl'))
    for secret in ('legacy_baseline', 'auto_check_passed', 'independent_answer_index', 'trace_id', 'correct_option'):
        assert secret not in text
    phase2 = [json.loads(l) for l in (target / 'phase2_context.jsonl').read_text(encoding='utf-8').splitlines()]
    assert all((r['evidence'] for r in phase2))
    kinds = json.loads((target / 'sealed/item_kinds.json').read_text(encoding='utf-8'))
    template = target / 'ratings_template_reviewer_1.csv'
    assert len(list(csv.DictReader(template.open(encoding='utf-8')))) == 48
    assert pack.check('g6', template, out=tmp_path)
    filled = tmp_path / 'filled.csv'
    with template.open(encoding='utf-8') as src, filled.open('w', newline='', encoding='utf-8') as dst:
        reader = csv.DictReader(src)
        writer = csv.DictWriter(dst, reader.fieldnames)
        writer.writeheader()
        for row in reader:
            k = kinds[row['review_id']]
            for name, _phase, allowed, applies in pack.COLUMNS:
                if allowed and (applies == 'all' or k[applies]):
                    row[name] = '4' if allowed == pack.SCORE else allowed.split('|')[0]
            writer.writerow(row)
    assert pack.check('g6', filled, out=tmp_path) == []
    rows = list(csv.DictReader(filled.open(encoding='utf-8')))
    legacy = next((r for r in rows if not kinds[r['review_id']]['spec']))
    legacy['p2_claim_supported'] = '4'
    with filled.open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    assert any(('must be blank' in p for p in pack.check('g6', filled, out=tmp_path)))
    with pytest.raises(ValueError, match='Refusing to overwrite'):
        pack.build('g6', out=tmp_path)
