"""Offline tests for the knowledge-level design (decisions D1-D5, 17 October 2026).

D2 task-model library and the deterministic evidence-role check; D3 spec call v3
(the server builds the spec from the template); D4 item rules and the seeded
option shuffle; D5 judge v3. Real OpenAI SDK, mocked HTTP, temporary stores, no
network. Model outputs are fixtures: these tests check control flow, gates and
records, never the semantic quality of an item.
"""
import copy
import hashlib
import json
from collections import Counter
from pathlib import Path
import pytest
from agents import item_judge_agent, mcq_agent
from assessment import ecd_pipeline
from assessment.ecd_evidence import contiguous_pairs, expand_concept
from assessment.ecd_spec import EcdSpec, check_spec, concept_context, load_registry
from assessment.ecd_task_models import TEMPLATES, check_task_model, concept_terms, promote_draft, sentence_role, stating_sentences, template_fields
from tests.test_ecd_pipeline import COUPLING, Provider, audit, events, isolated
ROOT = Path(__file__).resolve().parents[1]
DRAFTS = ROOT / 'assessment/ecd_reference/reference_specs.knowledge.draft.json'
DEFINITION_PRESENT = ['Coupling', 'Encapsulation', 'Assertion', 'semaphore', 'Design Pattern', 'integrated development environment (IDE)', 'Beta Testing']
MENTION_ONLY = ['SOFA principles', 'inheritance', 'Jakarta Enterprise Edition (JEE)', 'code reviews', 'logging software behaviors', 'Repeatable Processes', 'Non-deterministic nature']
SPEC_V3 = {'abstain': False, 'reason_code': None, 'reason': None, 'template_id': 'T1', 'claim_support': ['E1'], 'contrast_concept': None, 'distractor_targets': ['Confusing coupling with cohesion.', 'Treating coupling as module size.'], 'teaching_points': ['Coupling is a measure of the interdependence among modules.', 'Loose coupling is advocated.']}
KEY = 'How strongly the modules of a program depend on one another.'
ITEM_V2 = {'question': 'Which statement defines coupling?', 'options': [KEY, 'A measure of the association within one module.', 'A count of the functions in each module.', "A rule for hiding a module's internal data."], 'correct_index': 0, 'explanation': 'SWEBOK defines coupling [PASSAGE:8617cb10e213bd6a181b279bd43bacc4db7c7469c35495055e6ca54bc02b2ee7].', 'support_ref': 0}

def verdict_v3(decision='accept', score=4, agree=True, **extra):
    """A judge output that answers on the shuffled options it was shown."""

    def respond(body):
        options = json.loads(body['messages'][1]['content'])['candidate']['options']
        answer = options.index(KEY) if agree else (options.index(KEY) + 1) % 4
        return {'independent_answer_index': answer, 'scores': {c: score for c in item_judge_agent.ECD_CRITERIA}, 'difficulty': 'easy', 'assumptions_contradictory': False, 'invalidating_flaw': False, 'defects': [], 'checklist': {'C1': True, 'C2': True, 'C3': False, 'C4': False}, 'decision': decision, 'rationale': 'fixture', **extra}
    return respond

@pytest.fixture(scope='module')
def knowledge():
    return ecd_pipeline.Pipeline()

def by_name(pipeline, name):
    return next((c for c in pipeline.index.concepts.values() if c['name'] == name))

@pytest.mark.parametrize('name', DEFINITION_PRESENT)
def test_definition_present_concepts_are_eligible(knowledge, name):
    concept = by_name(knowledge, name)
    assert knowledge.stating(concept, expand_concept(concept, knowledge.index))
    assert knowledge.path(concept['canonical_id'], 'derive') == 'derived'

@pytest.mark.parametrize('name', MENTION_ONLY)
def test_mention_only_concepts_abstain_without_a_model_call(isolated, monkeypatch, knowledge, name):
    provider = Provider(monkeypatch)
    concept = by_name(knowledge, name)
    assert knowledge.path(concept['canonical_id']) == 'mention_only'
    result = knowledge.run(concept['canonical_id'])
    assert (result['status'], result['reason']) == ('abstained', 'mention_only') and provider.count() == 0
    gate = next((e for e in events(result['trace_id']) if e['event_type'] == 'spec_abstained'))
    assert gate['origin'] == 'server_gate'

@pytest.mark.parametrize('name, text, role', [('Coupling', 'Coupling is defined as a measure of interdependence.', 'states'), ('Programming Language', '[PASSAGE:6cb7031ccf887ee39364860623274cb7168b0f76cc1ae7ead6bdd330f8f6fb93].', 'states'), ('Beta Testing', '[PASSAGE:f90b1571155e8464d990f4db5031464b26c2a2ff44ae76fff4ee49c7bde409e1].', 'states'), ('Beta Testing', 'It is given to representative users (beta testing).', 'states'), ('integrated development environment (IDE)', '[PASSAGE:211deaaff3fcff4fc518eb725f4c24f603d85664b27cba28730691c5c4fabc1c] facilities.', 'states'), ('Jakarta Enterprise Edition (JEE)', 'Typical examples are Jakarta Enterprise Edition (JEE); POSIX.', 'mentions'), ('code reviews', 'Techniques [PASSAGE:ec2530452f702ef1113b4846176068bbffe29601eb2ddfdecc8a8de8bc59e402].', 'mentions'), ('Non-deterministic nature', 'Because of peculiarities (for instance their non-deterministic nature), testing is hard.', 'mentions'), ('Beta Testing', 'Beta testing processes include the following:', 'mentions'), ('Unit Testing', 'Unit testing tools are widely used.', 'mentions'), ('Coupling', 'Cohesion is a measure within a module.', None)])
def test_sentence_roles(name, text, role):
    assert sentence_role(text, concept_terms(name)) == role

def test_head_noun_subject_counts_only_inside_a_section_titled_by_the_concept():
    terms = concept_terms('Design Pattern')
    assert sentence_role('[PASSAGE:1b4b33eeeab93522c3cfe8111f496381c9a6df09a5fc19de333af4cf29f12cd0]".', terms, titled=True) == 'states'
    assert sentence_role('[PASSAGE:1b4b33eeeab93522c3cfe8111f496381c9a6df09a5fc19de333af4cf29f12cd0]".', terms, titled=False) is None

def test_section_titles_are_resolved_through_the_heading_alias_map(monkeypatch):
    from assessment import ecd_task_models as tm
    section = 'Software Testing > 3. Test Techniques > 3.1. Specification-Based Techniques > 3.1.2. Bounday Value Analysis'
    terms = concept_terms('Boundary Value Analysis')
    assert tm.resolve_title(section) == 'Boundary Value Analysis' and tm.section_titles(section, terms)
    row = [{'id': 'E1', 'text': 'Value analysis selects inputs at the edges of the domain.', 'section': section}]
    assert stating_sentences(row, terms) == ['E1']
    monkeypatch.setattr(tm, 'heading_aliases', lambda: {})
    assert not tm.section_titles(section, terms) and stating_sentences(row, terms) == []
    assert tm.ROLE_CHECK_VERSION == 'evidence-role-v2'

def test_pronoun_sentences_count_only_after_a_verified_stating_antecedent():
    rows = [{'id': 'E1', 'text': 'This is one of the classical design methods.', 'section': 'S > 5.2 Function-Oriented Design'}, {'id': 'E2', 'text': 'It focuses on refinement of major functions.', 'section': 'S > 5.2 Function-Oriented Design'}]
    assert stating_sentences(rows, concept_terms('Function-Oriented Design'), [['E1', 'E2']]) == []
    rows[0]['text'] = 'Function-oriented design is one of the classical design methods.'
    assert stating_sentences(rows, concept_terms('Function-Oriented Design'), [['E1', 'E2']]) == ['E1', 'E2']
    assert stating_sentences(rows, concept_terms('Function-Oriented Design'), []) == ['E1']

@pytest.mark.parametrize('tid', ['T1', 'T2', 'T3', 'T4'])
def test_every_template_claim_passes_g1_and_conforms(knowledge, tid):
    concept = by_name(knowledge, 'Beta Testing')
    bundle = expand_concept(concept, knowledge.index)
    raw = {'template_id': tid, 'claim_support': ['E1'], 'distractor_targets': ['a', 'b'], 'teaching_points': ['p'], 'contrast_concept': 'alpha testing' if tid == 'T4' else None}
    spec = ecd_pipeline._assemble_task_model(raw, concept, bundle, 'trace-test')
    context = concept_context(concept['canonical_id'], ROOT, current_bundle_sha256=bundle.bundle_sha256)
    stating = knowledge.stating(concept, bundle)
    result = check_spec(spec, context.model_copy(update={'stating_sentences': stating}))
    assert result.passed, result.failures
    failures = check_task_model(spec, stating)
    assert failures == [] if tid in ('T3', 'T4') else any(('does not fit' in f and 'use T3' in f for f in failures))
    assert spec['task']['assumptions'] == [] and spec['task']['option_count'] == 4
    assert spec['bloom']['intended'] == [TEMPLATES[tid]['bloom']] and spec['schema_version'] == '1.1.0'
    assert 'does_not_establish' in spec['expected_evidence'] and 'apply' in spec['expected_evidence']['does_not_establish']

def test_template_failures_name_the_missing_evidence(knowledge):
    concept = by_name(knowledge, 'Beta Testing')
    bundle = expand_concept(concept, knowledge.index)
    stating = knowledge.stating(concept, bundle)
    raw = {'template_id': 'T1', 'claim_support': ['E2'], 'distractor_targets': ['a', 'b'], 'teaching_points': ['p']}
    assert 'no cited sentence states' in ' '.join(check_task_model(ecd_pipeline._assemble_task_model(raw, concept, bundle, 't'), stating))
    t4 = {**raw, 'template_id': 'T4', 'claim_support': ['E1'], 'contrast_concept': 'unit testing'}
    assert 'other concept' in ' '.join(check_task_model(ecd_pipeline._assemble_task_model(t4, concept, bundle, 't'), stating))
    spec = ecd_pipeline._assemble_task_model({**raw, 'claim_support': ['E1']}, concept, bundle, 't')
    spec['task']['assumptions'] = ['The SUT is released.']
    assert 'no scenario assumptions' in ' '.join(check_task_model(spec, stating))
    with pytest.raises(Exception, match='no scenario assumptions'):
        EcdSpec.model_validate(spec)

def test_v4_accepts_a_trailing_part_stating_sentence_with_a_flag(knowledge):
    concept = by_name(knowledge, 'Control and Event Handling')
    bundle = expand_concept(concept, knowledge.index)
    stating = knowledge.stating(concept, bundle)
    spec = ecd_pipeline._assemble_task_model({'template_id': 'T2', 'claim_support': ['E1'], 'distractor_targets': ['a', 'b'], 'teaching_points': ['p']}, concept, bundle, 't')
    context = concept_context(concept['canonical_id'], ROOT, current_bundle_sha256=bundle.bundle_sha256)
    assert not check_spec(spec, context).passed
    result = check_spec(spec, context.model_copy(update={'stating_sentences': stating}))
    assert result.passed and any(('evidence-role check' in f.detail for f in result.flags))
    assert result.validator_version == '1.2.0'

def test_spec_prompt_v3_states_the_eligibility_rule_verbatim_and_mirrors_the_templates():
    rule = 'A sentence that states what X is, does, is for, or requires is sufficient. Abstain only when X is merely named, listed or mentioned in passing.'
    assert rule in mcq_agent.SPEC_PROMPT.replace('\n', ' ') and mcq_agent.SPEC_PROMPT_VERSION == 'ecd-spec-derivation-v3.1'
    for tid, (name, needs) in mcq_agent.TASK_MODELS.items():
        assert TEMPLATES[tid]['name'] == name and TEMPLATES[tid]['requires'].format(x='X', y='Y') == needs
        assert f'{tid} {name}' in mcq_agent.SPEC_PROMPT

def test_spec_schema_v3_is_strict_and_teaching_points_is_never_null():
    from tests.test_ecd_revision import _strict
    fmt = mcq_agent.SPEC_CALL.response_format
    assert fmt['json_schema']['strict'] is True and _strict(fmt['json_schema']['schema'])
    props = fmt['json_schema']['schema']['properties']
    assert props['teaching_points'] == {'type': 'array', 'items': {'type': 'string'}}
    assert set(props['template_id']['enum']) == {'T1', 'T2', 'T3', 'T4', None}
    assert 'claim' not in props and 'task' not in props

@pytest.mark.parametrize('change, message', [({'template_id': None}, 'template'), ({'template_id': 'T9'}, 'template'), ({'claim_support': []}, 'cite'), ({'distractor_targets': ['one']}, 'distractor'), ({'distractor_targets': ['a', 'b', 'c', 'd']}, 'distractor'), ({'teaching_points': []}, 'teaching_points'), ({'template_id': 'T4'}, 'contrast_concept'), ({'contrast_concept': 'Cohesion'}, 'contrast_concept')])
def test_spec_shape_v3_rejections(change, message):
    with pytest.raises(ValueError, match=message):
        mcq_agent._spec_shape({**SPEC_V3, **change})

def test_a_model_abstention_needs_the_mention_only_reason():
    ok = {'abstain': True, 'reason_code': 'mention_only', 'reason': 'Only listed.', 'teaching_points': []}
    assert mcq_agent._spec_shape(ok)[0]['reason_code'] == 'mention_only'
    with pytest.raises(ValueError):
        mcq_agent._spec_shape({**ok, 'reason_code': 'insufficient_evidence'})

def test_knowledge_pipeline_records_a_shuffled_item_judged_by_v3(isolated, monkeypatch, knowledge):
    provider = Provider(monkeypatch, spec=[SPEC_V3], item=[ITEM_V2], judge=[verdict_v3()])
    result = knowledge.run(COUPLING, spec_source='derive')
    assert result['status'] == 'recorded' and result['acceptance_status'] == 'ecd_auto_checked', result
    item = result['item']
    order = mcq_agent.option_order(result['trace_id'])
    assert item['option_order'] == order and item['options'] == [ITEM_V2['options'][i] for i in order]
    assert item['options'][item['correct_index']] == KEY and item['question'] == ITEM_V2['question']
    spec = next((e for e in events(result['trace_id']) if e['event_type'] == 'spec_validated'))['spec']
    assert spec['task_model'] == 'T1' and spec['claim'] == 'Given four statements, the learner can identify the one that defines Coupling.'
    judge_body = provider.bodies('judge')[0]
    assert judge_body['messages'][0]['content'] == item_judge_agent.ECD_SYSTEM
    payload = judge_body['messages'][1]['content']
    assert 'option_order' not in payload and 'correct_index' not in payload and (ITEM_V2['explanation'] not in payload)
    assert json.loads(payload)['candidate']['options'] == item['options']
    assert result['judge']['scores']['assumptions_legitimate'] == 'n/a' and result['judge']['rubric_version'] == 'ecd-judge-rubric-v4'
    assert provider.bodies('spec')[0]['messages'][0]['content'] == mcq_agent.SPEC_PROMPT
    assert 'Server check' in provider.bodies('spec')[0]['messages'][1]['content']
    started = next((e for e in events(result['trace_id']) if e['event_type'] == 'ecd_pipeline_started'))
    assert started['design'] == 'knowledge-v3' and started['prompts']['spec']['version'] == 'ecd-spec-derivation-v3.1'

def test_a_template_failure_is_repaired_with_feedback(isolated, monkeypatch, knowledge):
    beta = by_name(knowledge, 'Beta Testing')['canonical_id']
    first = {**SPEC_V3, 'claim_support': ['E2']}
    item = {**ITEM_V2, 'question': 'Which statement describes beta testing?'}
    provider = Provider(monkeypatch, spec=[first, {**SPEC_V3, 'template_id': 'T3'}], item=[item], judge=[verdict_v3()])
    result = knowledge.run(beta)
    assert result['status'] == 'recorded'
    assert 'template: no cited sentence states' in provider.bodies('spec')[1]['messages'][1]['content']

def test_an_accept_with_an_invalidating_flaw_is_kept_inconsistent_and_never_auto_checked(isolated, monkeypatch, knowledge):
    Provider(monkeypatch, spec=[SPEC_V3], item=[ITEM_V2], judge=[verdict_v3(invalidating_flaw=True)])
    result = knowledge.run(COUPLING, spec_source='derive')
    assert result['acceptance_status'] == 'ecd_not_accepted' and 'judge_invalidating_flaw' in result['reason']
    assert result['judge']['inconsistent_accept'] is True and result['judge']['decision'] == 'accept'

@pytest.mark.parametrize('drop', ['invalidating_flaw', 'assumptions_contradictory'])
def test_a_v3_verdict_without_a_flag_is_invalid(isolated, monkeypatch, knowledge, drop):

    def bad(body):
        v = verdict_v3()(body)
        del v[drop]
        return v
    Provider(monkeypatch, spec=[SPEC_V3], item=[ITEM_V2], judge=[bad])
    assert 'judge_invalid_verdict' in knowledge.run(COUPLING, spec_source='derive')['reason']

def test_judge_v3_scores_assumptions_as_not_applicable_whatever_it_returns():
    spec = {'task': {'assumptions': []}, 'concept_name': 'x'}
    raw = {'independent_answer_index': 0, 'scores': {c: 2 if c == 'assumptions_legitimate' else 4 for c in item_judge_agent.ECD_CRITERIA}, 'difficulty': 'easy', 'assumptions_contradictory': False, 'invalidating_flaw': False, 'defects': [], 'decision': 'accept'}
    out, _ = item_judge_agent.validate_ecd_verdict_v3(raw, {'options': ['a', 'b', 'c', 'd'], 'correct_index': 0}, spec)
    assert out['scores']['assumptions_legitimate'] == 'n/a' and out['auto_check_passed'] is True

def test_rubric_v3_keeps_the_nine_criteria_and_redefines_claim_supported():
    v2, v3 = (item_judge_agent.ECD_RUBRIC_V2, item_judge_agent.ECD_RUBRIC_V3)
    assert v3['version'] == 'ecd-judge-rubric-v3' and list(v2['criteria']) == list(v3['criteria'])
    assert v2['ordinal_scale'] == v3['ordinal_scale'] and v2['decision_values'] == v3['decision_values']
    assert 'the key relies on' in v3['criteria']['claim_supported'] and 'invalidating_flaw' in v3['flags']
    assert v3['not_applicable'] == {'assumptions_legitimate': 'the specification has no assumptions'}
    assert v2['version'] == 'ecd-judge-rubric-v2' and item_judge_agent.ECD_SYSTEM_V2 != item_judge_agent.ECD_SYSTEM_V3

def _spec():
    return {'claim_support': ['E1'], 'expected_evidence': {'support': ['E1']}, 'task': {'assumptions': []}}
CITES = [{'sentence_id': 'E1', 'source_text_span': 'Coupling is defined as a measure of interdependence.'}, {'sentence_id': 'E2', 'source_text_span': 'Most design methods advocate loose coupling.'}]

def _options(*replace):
    options = list(ITEM_V2['options'])
    for i, text in replace:
        options[i] = text
    return options

@pytest.mark.parametrize('change, message', [({'question': 'Scenario assumptions:\nA1. Module A calls B.\n\nWhich statement defines coupling?'}, 'direct question'), ({'question': 'Consider a system where module A calls B. Which statement defines coupling?'}, 'direct question'), ({'question': 'Given the code if (x > 5) { y = 1; }, which statement defines coupling?'}, 'direct question'), ({'question': 'Module A calls module B. Which statement defines coupling?'}, 'direct question'), ({'question': 'Which statement defines coupling?\\nPick one.'}, 'direct question'), ({'question': 'Which statement defines coupling? ' + 'Read every option carefully before choosing. ' * 8}, 'direct question'), ({'question': 'Which statement defines coupling: (a) one (b) two?'}, 'lettered or numbered list'), ({'options': _options((1, 'B'))}, 'bare label'), ({'options': _options((2, 'Option C'))}, 'bare label'), ({'options': _options((3, 'All of the above.'))}, 'all/none/both'), ({'options': _options((3, 'None of these.'))}, 'all/none/both'), ({'options': _options((3, 'Both a and b.'))}, 'all/none/both'), ({'options': _options()[:3]}, 'exactly 4 options'), ({'options': _options() + ['A fifth statement about modules.']}, '3–4 options'), ({'options': _options((1, 'Size.'))}, 'similar length'), ({'options': _options((0, 'A measure of the interdependence among the modules in a computer program, as SWEBOK defines it.'))}, 'similar length|conspicuously longer'), ({'options': _options((2, 'A count of the functions in each module'))}, 'capitalisation and end punctuation'), ({'options': _options((2, 'a count of the functions in each module.'))}, 'capitalisation and end punctuation'), ({'options': _options((1, 'A measure of the association\nwithin one module.'))}, 'single line'), ({'explanation': 'Why the correct option follows from the evidence'}, 'output template'), ({'explanation': '...'}, 'output template'), ({'explanation': 'Option A restates the SWEBOK definition.'}, 'letter or position'), ({'explanation': 'The first option restates the SWEBOK definition.'}, 'letter or position'), ({'support_ref': 1}, 'support sentences')])
def test_each_d4_rule_rejects_its_fixture(change, message):
    with pytest.raises(ValueError, match=message):
        mcq_agent.validate_knowledge_mcq({**ITEM_V2, **change}, CITES, _spec(), 'trace-fixture')

def test_the_valid_fixture_passes_and_literal_newlines_are_unescaped():
    out = mcq_agent.validate_knowledge_mcq({**ITEM_V2, 'explanation': 'SWEBOK defines coupling.\\nIt is a measure.'}, CITES, _spec(), 'trace-fixture')
    assert out['explanation'] == 'SWEBOK defines coupling.\nIt is a measure.'
    assert out['support_quote'] == CITES[0]['source_text_span'] and sorted(out['option_order']) == [0, 1, 2, 3]

def test_the_key_position_after_shuffling_is_uniform_over_seeds():
    seeds = [hashlib.sha256(f'seed-{i}'.encode()).hexdigest()[:32] for i in range(4000)]
    positions = Counter((mcq_agent.option_order(s).index(0) for s in seeds))
    assert set(positions) == {0, 1, 2, 3} and all((900 <= n <= 1100 for n in positions.values())), positions
    assert mcq_agent.option_order('same') == mcq_agent.option_order('same')

def test_the_nine_reference_drafts_conform_and_stay_as_drafts():
    drafts = json.loads(DRAFTS.read_text(encoding='utf-8'))
    old = {s.concept_id: s for s in load_registry(ROOT / 'assessment/ecd_reference/reference_specs.v1.json').specs}
    assert drafts['status'] == 'draft_for_approval' and len(drafts['specs']) == 9
    for draft in drafts['specs']:
        assert 'status' not in draft and 'review' not in draft
        previous = old[draft['concept_id']]
        assert draft['supersedes'] == {'id': previous.spec_id, 'version': '2.0.0'} and draft['spec_version'] == '3.0.0'
        assert draft['sentences'] == [s.model_dump() for s in previous.sentences]
        spec = promote_draft(draft, 'fixture reviewer', '2026-10-17', 'fixture')
        context = concept_context(spec['concept_id'], ROOT, current_bundle_sha256=spec['bundle_sha256'])
        assert check_spec(spec, context).passed and check_task_model(spec) == []

def test_the_approved_knowledge_registry_records_the_review_and_the_two_edits(knowledge):
    registry = load_registry(ecd_pipeline.KNOWLEDGE_REGISTRY_PATH)
    drafts = {d['concept_id']: d for d in json.loads(DRAFTS.read_text(encoding='utf-8'))['specs']}
    assert knowledge.reviewed.keys() == knowledge.reference_ids and len(registry.specs) == 9
    for spec in registry.specs:
        raw, draft = (spec.model_dump(), drafts[spec.concept_id])
        assert spec.spec_version == '3.0.0' and spec.status == 'approved' and (spec.origin == 'reviewed')
        assert spec.review.reviewer == 'Bushra' and spec.review.decided_on == '2026-10-17'
        assert 'Single-expert review' in spec.review.basis
        assert raw['bloom']['reviewed'] == raw['bloom']['intended'] == draft['bloom']['intended']
        context = concept_context(spec.concept_id, ROOT, current_bundle_sha256=spec.bundle_sha256)
        assert check_spec(raw, context).passed and check_task_model(raw) == []
        changed = {k for k in draft if k not in ('bloom',) and raw[k] != draft[k]}
        if spec.concept_name == 'Coupling':
            assert changed == {'teaching_points'} and raw['teaching_points'] == draft['teaching_points'][:2]
            assert 'teaching point 3' in spec.review.basis
        elif spec.concept_name == 'Boundary Value Analysis':
            assert changed == {'task'} and raw['task']['distractor_targets'][1] == 'Choosing test cases at random from the input domain rather than near its boundaries.'
            assert 'robustness testing' in spec.review.basis
        else:
            assert changed == set() and 'unchanged' in spec.review.basis

def test_a_reviewed_knowledge_spec_skips_the_spec_call_and_uses_the_knowledge_item_path(isolated, monkeypatch, knowledge):
    provider = Provider(monkeypatch, item=[ITEM_V2], judge=[verdict_v3()])
    result = knowledge.run(COUPLING)
    assert result['spec_path'] == 'reviewed' and result['status'] == 'recorded' and (provider.count('spec') == 0)
    assert result['spec_key'] == 'GSE-KA03-C01@3.0.0' and 'option_order' in result['item']
    assert provider.bodies('item')[0]['messages'][0]['content'] == mcq_agent.ECD_PROMPT

def test_the_v1_registry_and_its_specs_at_2_0_0_are_unchanged():
    registry = load_registry(ROOT / 'assessment/ecd_reference/reference_specs.v1.json')
    assert {s.spec_version for s in registry.specs} == {'2.0.0'} and len(registry.specs) == 9
    raw = json.loads((ROOT / 'assessment/ecd_reference/reference_specs.v1.json').read_text(encoding='utf-8'))
    assert [s.model_dump() for s in registry.specs] == raw['specs']

def test_legacy_author_is_unchanged():
    assert mcq_agent.LEGACY_ITEM_CALL.prompt == mcq_agent.PROMPT and mcq_agent.PROMPT_VERSION == 'mcq-evidence-author-v1'
    assert mcq_agent.LEGACY_ITEM_CALL.stage is None and mcq_agent.LEGACY_ITEM_CALL.response_format is None

def test_application_v2_design_still_uses_the_retired_prompts(isolated, monkeypatch):
    from tests.test_ecd_pipeline import DERIVED, SEPARATION, item, verdict
    provider = Provider(monkeypatch, spec=[DERIVED], item=[item()], judge=[verdict()])
    result = ecd_pipeline.Pipeline(design='application-v2').run(SEPARATION)
    assert result['status'] == 'recorded'
    assert [b['messages'][0]['content'] for b in provider.bodies('spec')] == [mcq_agent.SPEC_PROMPT_V2]
    assert [b['messages'][0]['content'] for b in provider.bodies('item')] == [mcq_agent.ECD_PROMPT_V1]
    assert [b['messages'][0]['content'] for b in provider.bodies('judge')] == [item_judge_agent.ECD_SYSTEM_V2]
