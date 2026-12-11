"""Offline tests for the 18 October 2026 revision of the knowledge-level design.

1. Evidence-role check v2 recovers the gate-audit-1 miss patterns and never
   admits a mention (the 15 'no' rows, the labelled mention-only concepts).
2. Item author v3: validator feedback on retry and the deterministic verbatim-key check.
3. Spec prompt v3.1 and the server's template-fit check.
4. The judge v3 defect set is built offline with fixed labels.
Mocked HTTP, temporary stores; no network.
"""
import csv
import json
from pathlib import Path
import pytest
from agents import mcq_agent
from assessment import ecd_pipeline
from assessment.ecd_evidence import expand_concept
from assessment.ecd_task_models import allowed_templates, check_task_model, concept_terms, sentence_role, sentence_template, stating_clause
from scripts import gate_audit
from scripts import run_ecd_defect_test_v3 as defects
from tests.test_ecd_knowledge import ITEM_V2, KEY, SPEC_V3, by_name, knowledge, verdict_v3
from tests.test_ecd_pipeline import COUPLING, Provider, audit, events, isolated
ROOT = Path(__file__).resolve().parents[1]

def audit_rows(round_=1):
    with gate_audit.CSV_PATHS[round_].open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))

@pytest.mark.parametrize('name, text, how', [('Modularization', '[PASSAGE:4cb46960c6492704ebd21fdb8f490cb427e9783010c7b2168732d70d8c940a8a].', 'subject'), ('platform-independent model (PIM)', '[PASSAGE:11b444f84c01bee6b224215966b28643effd50c527fa4b511b75ebf41519e9fe] [PASSAGE:65a425366bb632d2c7f72c79db59c0e4d9eef9133562016494ab599ce9a05d1a].', 'subject'), ('Quick testing', '[PASSAGE:30926e16ca457e6589e1ce970c76a1c132b14559bb2209be2928a88d6c287402].', 'fragment'), ('negative test scenarios', 'Techniques [PASSAGE:186ee3fb8d8e934ab9b675bc4d6be0396453832671e0466cfa65942c7f650f02] force error messages).', 'defines'), ('Ethically Aligned Design', '[PASSAGE:d2d34a0ab3188859c9ef49a5ad46d43867f4621dc983bfd77745f53d14ed5557] and well-being.', 'head_of'), ('Test case generation', '[PASSAGE:d5305c79c9b8a327cc0e6b55167e34006863b6c983ef84606686c87d554b44aa].', 'subject'), ('Error Handling', '[PASSAGE:fcfa5328da74e7b1eea4303a3ecdb13d2d9de7b68728fb9b020e61ef9089434f].', 'subject')])
def test_v2_recovers_each_audit_miss_pattern(name, text, how):
    assert stating_clause(text, concept_terms(name))[0] == how

@pytest.mark.parametrize('name, text', [('Change Failure Rate', 'Specific measures, such as deployment frequency [PASSAGE:98a066602e67355b3fe9c1797e249c69116382df535440a755b19c1bee1e81a3].'), ('conformance', '[PASSAGE:3e9c475d7c1aae5e6dbf8c02ab1eb05235c9df887252483bad6fa561aa3252d3] objectives.'), ('scheduling', 'Activities can be measured, including code complexity; effort; and scheduling.'), ('top-down vs. bottom-up strategies', 'Strategies include divide-and-conquer; top-down vs. bottom-up strategies; heuristics.'), ('Usability', '[PASSAGE:d72cbf18260a62cbbcfa83bab0e9a993f914e290ae9f269fd6bc74a0c2f3f1d6], usability); others cannot.')])
def test_v2_still_treats_list_and_semicolon_mentions_as_mentions(name, text):
    assert sentence_role(text, concept_terms(name)) == 'mentions'

def test_the_15_no_rows_of_audit_1_stay_gated_out(knowledge):
    no = [r for r in audit_rows(1) if r['has_stating_sentence'] == 'no']
    assert len(no) == 15 and all((knowledge.path(r['concept_id'], 'derive') == 'mention_only' for r in no))

def test_audit_1_yes_rows_covered_by_the_six_patterns_are_admitted(knowledge):
    admitted = {r['concept_name'] for r in audit_rows(1) if r['has_stating_sentence'] == 'yes' and knowledge.path(r['concept_id'], 'derive') == 'derived'}
    assert admitted == {'Ethically Aligned Design', 'Modularization', 'platform-independent model (PIM)', 'Error Handling', 'Test case generation', 'Quick testing', 'negative test scenarios'}

def test_round_1_score_records_its_rule_version_and_label_provenance():
    score = gate_audit.score(1)
    assert score['role_check_version'] == 'evidence-role-v1.1' and 'LLM-drafted' in score['label_provenance']
    assert (score['false_negatives'], score['sampled']) == (15, 30) and score['wilson_95'] == [0.332, 0.668]

def test_round_2_is_fresh_development_side_and_gated_under_v2(knowledge):
    one, two = (audit_rows(1), audit_rows(2))
    side = {c: f['side'] for f in json.loads(gate_audit.PARTITION.read_text(encoding='utf-8'))['families'] for c in f['concepts']}
    assert len(two) == 30 and (not {r['concept_id'] for r in one} & {r['concept_id'] for r in two})
    assert all((side[r['concept_id']] == 'development' for r in two))
    assert all((knowledge.path(r['concept_id'], 'derive') == 'mention_only' for r in two))
    assert sorted({r['ka_id'] for r in two}) == ['KA03', 'KA04', 'KA05']
    score = gate_audit.score(2)
    assert score['role_check_version'] == 'evidence-role-v2' and 'different model' in score['label_provenance']
    assert (score['false_negatives'], score['sampled']) == (13, 30) and score['wilson_95'] == [0.274, 0.608]
    assert (score['upper_bound']['false_negatives'], score['upper_bound']['wilson_95']) == (18, [0.423, 0.754])

@pytest.mark.parametrize('name, text, template', [('Coupling', '[PASSAGE:6c4d561c30abfec3ea00d4092f4f485909235d4b69944ce3311bbb57c0c6f48b]".', 'T1'), ('semaphore', 'A semaphore is a protected variable that controls access to a common resource.', 'T1'), ('Defensive Programming', '[PASSAGE:fe09ccfb26565a8b97e8fde4edc06a3cbee39642431fd4d8e819d0c159a86e3a].', 'T2'), ('Encapsulation', 'Encapsulation builds upon abstraction so that nonessential information is less accessible.', 'T2'), ('risk-based testing', '[PASSAGE:771557b34d9386b8624d335645339a9fb82af94ef4a86f526ca6cd0156ff0e99] the test strategy.', 'T2'), ('Unit Testing', '[PASSAGE:4f4349e99b4a73031590ba7200c51986c3e155154839911773ce067285d3414d].', 'T3'), ('Unit Testing', 'Unit testing is often automated.', 'T3'), ('Test case generation', '[PASSAGE:cb452cf390862a3a8c386744d985dd1841c6d774bb655415bc0ae1af08d77369].', 'T3'), ('Beta Testing', 'It is given [PASSAGE:db7e6ae89bb451eb931ed38db8c0eddbecf692ef12a445583c9eb72753b0be86]).', 'T3')])
def test_sentence_template(name, text, template):
    assert sentence_template(text, concept_terms(name)) == template

def test_a_template_that_does_not_fit_is_rejected_and_repaired_with_the_right_template(isolated, monkeypatch, knowledge):
    enc = by_name(knowledge, 'Encapsulation')['canonical_id']
    item = {**ITEM_V2, 'question': 'What is the main purpose of encapsulation?'}
    provider = Provider(monkeypatch, spec=[SPEC_V3, {**SPEC_V3, 'template_id': 'T2'}], item=[item], judge=[verdict_v3()])
    result = knowledge.run(enc, spec_source='derive')
    assert result['status'] == 'recorded'
    repair = provider.bodies('spec')[1]['messages'][1]['content']
    assert 'template T1 does not fit' in repair and 'use T2' in repair

def test_reviewed_specs_are_not_held_to_the_derived_template_fit(knowledge):
    for concept_id, spec in knowledge.reviewed.items():
        raw = spec.model_dump()
        assert check_task_model(raw) == []
    unit = knowledge.reviewed[by_name(knowledge, 'Unit Testing')['canonical_id']].model_dump()
    assert allowed_templates(unit, unit['claim_support']) == {'T3'} and unit['task_model'] == 'T2'

def test_spec_prompt_v31_keeps_v3_and_states_the_template_rule():
    assert mcq_agent.SPEC_PROMPT_VERSION_V3 == 'ecd-spec-derivation-v3' and 'Choosing the template' not in mcq_agent.SPEC_PROMPT_V3
    for line in ('T2 when the cited sentence states a purpose', 'T3 when it states a property or an example', 'T1 only when it has the form "X is ...", "X means ..." or "X is defined as ..."'):
        assert line in mcq_agent.SPEC_PROMPT
CITES = [{'sentence_id': 'E1', 'source_text_span': '[PASSAGE:cdcfcb7634175ea3b015b88eef080e67bd0821414563d36dc3f9a064fb550554]].'}]
SPEC = {'claim_support': ['E1'], 'expected_evidence': {'support': ['E1']}, 'task': {'assumptions': []}}
VERBATIM = {**ITEM_V2, 'options': ['[PASSAGE:297a0d07d62a59e3394955ada152608b85f6952549933d7e57786f5eb08fbe66] program.', *ITEM_V2['options'][1:]]}

def test_longest_shared_run():
    assert mcq_agent.longest_shared_run('a measure of the interdependence among modules', CITES[0]['source_text_span']) == 7
    assert mcq_agent.longest_shared_run('modules depend on one another', CITES[0]['source_text_span']) == 1

def test_a_verbatim_key_is_rejected_only_when_no_distractor_shares_the_run():
    with pytest.raises(ValueError, match='verbatim cue'):
        mcq_agent.validate_knowledge_mcq(VERBATIM, CITES, SPEC, 't')
    shared = {**VERBATIM, 'options': [*VERBATIM['options'][:3], 'A measure of the interdependence among classes only.']}
    mcq_agent.validate_knowledge_mcq(shared, CITES, SPEC, 't')
    mcq_agent.validate_knowledge_mcq(ITEM_V2, CITES, SPEC, 't')

def test_the_item_retry_hears_why_the_last_candidate_was_rejected(isolated, monkeypatch, knowledge):
    provider = Provider(monkeypatch, spec=[SPEC_V3], item=[VERBATIM, ITEM_V2], judge=[verdict_v3()])
    result = knowledge.run(COUPLING, spec_source='derive')
    assert result['status'] == 'recorded'
    first, second = (b['messages'][1]['content'] for b in provider.bodies('item'))
    assert 'rejected by the deterministic validator' not in first
    assert 'rejected by the deterministic validator: The keyed option copies 6' in second
    kinds = [e['attempt_kind'] for e in events(result['trace_id']) if e['event_type'] == 'attempt_started' and e.get('call_stage') == 'item']
    assert kinds == ['initial', 'repair']

def test_item_prompt_v3_asks_for_a_paraphrased_key_and_matched_options():
    assert mcq_agent.ECD_PROMPT_VERSION_V3 == 'mcq-ecd-author-v3' and mcq_agent.ECD_PROMPT_VERSION_V2 == 'mcq-ecd-author-v2'
    assert 'paraphrase it and never copy six or more consecutive words' in mcq_agent.ECD_PROMPT_V3
    assert 'paraphrase it and never copy six or more consecutive words' in mcq_agent.ECD_PROMPT
    assert 'Match the options in length and style' in mcq_agent.ECD_PROMPT and 'never copy six' not in mcq_agent.ECD_PROMPT_V2
    assert 'paraphrase a quotation' not in mcq_agent.ECD_PROMPT

def test_application_v2_items_get_no_feedback(isolated, monkeypatch):
    from tests.test_ecd_pipeline import DERIVED, SEPARATION, item, verdict
    bad = item(support=9)
    provider = Provider(monkeypatch, spec=[DERIVED], item=[bad, item()], judge=[verdict()])
    assert ecd_pipeline.Pipeline(design='application-v2').run(SEPARATION)['status'] == 'recorded'
    assert all(('rejected by the deterministic validator' not in b['messages'][1]['content'] for b in provider.bodies('item')))

def test_defect_set_has_three_labelled_cases_per_type_fixed_before_judging():
    data = json.loads((defects.TARGET / 'cases.json').read_text(encoding='utf-8'))
    cases = data['cases']
    assert len(cases) == 12
    for name, _ in defects.FILES.values():
        if (defects.TARGET / name).exists():
            ids = [json.loads(l)['case_id'] for l in (defects.TARGET / name).read_text(encoding='utf-8').splitlines()]
            assert ids == [c['case_id'] for c in cases]
    by_type = {}
    for c in cases:
        by_type.setdefault(c['defect_type'], []).append(c)
        assert c['label'] == 'defective' and c['rationale']
        assert c['modified_sha256'] == defects.cost_ledger.audit_hash(c['modified'])
    assert {t: len(v) for t, v in by_type.items()} == {'wrong_key': 3, 'two_defensible': 3, 'verbatim_key': 3, 'off_template_stem': 3}
    semaphore = next((c for c in by_type['two_defensible'] if c['concept_name'] == 'semaphore'))
    assert semaphore['modified']['item'] == semaphore['original']['item']
    for c in by_type['verbatim_key']:
        spec, item = (c['modified']['spec'], c['modified']['item'])
        cited = [s['text'] for s in spec['sentences'] if s['id'] in spec['claim_support']]
        assert mcq_agent.verbatim_key(item['options'], item['correct_index'], cited)
    for c in by_type['wrong_key']:
        assert c['modified']['item']['correct_index'] != c['original']['item']['correct_index']
    with pytest.raises(ValueError, match='Refusing to overwrite'):
        defects.build()
from agents import item_judge_agent
from eval import cost_ledger
ITEM4 = {'options': ['a', 'b', 'c', 'd'], 'correct_index': 0}
SPEC4 = {'task': {'assumptions': []}, 'concept_name': 'x'}

def raw_v4(**checklist):
    return {'independent_answer_index': 0, 'scores': {c: 4 for c in item_judge_agent.ECD_CRITERIA}, 'difficulty': 'easy', 'assumptions_contradictory': False, 'invalidating_flaw': False, 'defects': [], 'decision': 'accept', 'checklist': {'C1': True, 'C2': True, 'C3': False, 'C4': False, **checklist}}

@pytest.mark.parametrize('change, failed', [({}, []), ({'C1': False}, ['C1']), ({'C2': False}, ['C2']), ({'C3': True}, ['C3']), ({'C4': True}, ['C4']), ({'C1': False, 'C4': True}, ['C1', 'C4'])])
def test_v4_gate_is_the_v3_gate_and_the_checklist(change, failed):
    out, _ = item_judge_agent.validate_ecd_verdict_v4(raw_v4(**change), ITEM4, SPEC4)
    assert out['v3_gate_passed'] is True and out['checklist_failed'] == failed
    assert out['auto_check_passed'] is (not failed) and out['rubric_version'] == 'ecd-judge-rubric-v4'

def test_v4_needs_every_checklist_answer_as_a_boolean():
    for bad in ({'C1': 'yes'}, {'C3': None}):
        with pytest.raises(ValueError, match='checklist'):
            item_judge_agent.validate_ecd_verdict_v4(raw_v4(**bad), ITEM4, SPEC4)
    no_list = raw_v4()
    del no_list['checklist']
    with pytest.raises(ValueError, match='checklist'):
        item_judge_agent.validate_ecd_verdict_v4(no_list, ITEM4, SPEC4)

def test_a_v3_gate_failure_is_not_rescued_by_the_checklist():
    out, _ = item_judge_agent.validate_ecd_verdict_v4({**raw_v4(), 'decision': 'revise'}, ITEM4, SPEC4)
    assert out['v3_gate_passed'] is False and out['auto_check_passed'] is False

def test_judge_v4_pins_its_model_and_v3_keeps_the_alias(isolated, monkeypatch, knowledge):
    monkeypatch.setenv('JUDGE_MODEL', 'some-other-model')
    provider = Provider(monkeypatch, spec=[SPEC_V3], item=[ITEM_V2], judge=[verdict_v3(checklist={'C1': True, 'C2': True, 'C3': True, 'C4': False})])
    result = knowledge.run(COUPLING, spec_source='derive')
    body = provider.bodies('judge')[0]
    assert body['model'] == 'deepseek-flash' == item_judge_agent.ECD_JUDGE_MODEL
    assert body['messages'][0]['content'] == item_judge_agent.ECD_SYSTEM and 'C3: Is any distractor' in item_judge_agent.ECD_SYSTEM
    assert result['acceptance_status'] == 'ecd_not_accepted' and 'judge_checklist_C3' in result['reason']
    started = next((e for e in events(result['trace_id']) if e['event_type'] == 'ecd_pipeline_started'))
    assert started['judge_model'] == 'deepseek-flash' and started['prompts']['judge']['version'] == 'ecd-item-judge-v4'
    assert 'deepseek-flash' in cost_ledger.PRICING

def test_rubric_v4_keeps_v3_and_adds_the_checklist():
    v3, v4 = (item_judge_agent.ECD_RUBRIC_V3, item_judge_agent.ECD_RUBRIC)
    assert v3['version'] == 'ecd-judge-rubric-v3' and v4['version'] == 'ecd-judge-rubric-v4'
    assert v4['criteria'] == v3['criteria'] and set(v4['checklist']) == {'C1', 'C2', 'C3', 'C4'}
    assert v4['checklist_pass'] == {'C1': True, 'C2': True, 'C3': False, 'C4': False} and v4['judge_model'] == 'deepseek-flash'
    assert 'Then answer the four checklist questions' not in item_judge_agent.ECD_SYSTEM_V3

def test_verbatim_feedback_keeps_the_retry_on_the_same_cited_sentence():
    with pytest.raises(ValueError, match='paraphrase the key using the SAME cited sentence \\(E1, support_ref 0\\); do not switch'):
        mcq_agent.validate_knowledge_mcq(VERBATIM, CITES, SPEC, 't')

def test_item_prompt_v4_forbids_absolute_and_negation_distractors():
    assert mcq_agent.ECD_PROMPT_VERSION == 'mcq-ecd-author-v4' and mcq_agent.ECD_VALIDATOR_VERSION == 'mcq-ecd-structure-v3.1'
    assert 'never an absolute or a\n  negation' in mcq_agent.ECD_PROMPT and 'never an absolute' not in mcq_agent.ECD_PROMPT_V3

def test_v4_targeted_measure_is_the_matching_checklist_question():
    v = {'key_agreement': True, 'checklist': {'C1': True, 'C2': True, 'C3': False, 'C4': False}}
    assert not any((defects.targeted_checklist(t, v) for t in ('wrong_key', 'two_defensible', 'verbatim_key', 'off_template_stem')))
    assert defects.targeted_checklist('wrong_key', {**v, 'key_agreement': False})
    assert defects.targeted_checklist('two_defensible', {**v, 'checklist': {**v['checklist'], 'C2': False}})
    assert defects.targeted_checklist('verbatim_key', {**v, 'checklist': {**v['checklist'], 'C4': True}})
    assert defects.targeted_checklist('off_template_stem', {**v, 'checklist': {**v['checklist'], 'C1': False}})

def test_defect_judging_stops_when_a_call_costs_more_than_its_ceiling(isolated, monkeypatch, tmp_path):
    data = json.loads((defects.TARGET / 'cases.json').read_text(encoding='utf-8'))
    target = tmp_path / 'defects'
    target.mkdir()
    (target / 'cases.json').write_text(json.dumps({**data, 'cases': data['cases'][:2]}), encoding='utf-8')
    monkeypatch.setattr(defects, 'TARGET', target)
    tokens = (1000000, 0)
    from tests.test_ecd_pipeline import Provider as P
    P(monkeypatch, tokens=tokens, judge=[lambda body: raw_v4()])
    defects.judge(1.0, 'v4')
    rows = [json.loads(l) for l in (target / 'predictions.v4.jsonl').read_text(encoding='utf-8').splitlines()]
    assert rows[0]['status'] in ('judged', 'judge_invalid_verdict') and rows[1]['status'] == 'skipped_estimate_exceeded'

def test_the_planner_budgets_the_non_thinking_judge_and_would_stop_a_reasoning_call(knowledge):
    from scripts.run_ecd_research_batch import OUTPUT_TOKENS, estimate
    assert 404 <= OUTPUT_TOKENS['judge_v4'] < 846
    knowledge_plan = estimate(knowledge, COUPLING, 'derive')
    v2_plan = estimate(ecd_pipeline.Pipeline(design='application-v2'), COUPLING, 'derive')
    assert knowledge_plan['worst_usd'] > v2_plan['worst_usd']

def test_judge_v4_sends_and_traces_thinking_disabled_at_temperature_0(isolated, monkeypatch, knowledge):
    provider = Provider(monkeypatch, spec=[SPEC_V3], item=[ITEM_V2], judge=[verdict_v3()])
    result = knowledge.run(COUPLING, spec_source='derive')
    body = provider.bodies('judge')[0]
    assert body['model'] == 'deepseek-flash' and body['thinking'] == {'type': 'disabled'} and (body['temperature'] == 0)
    request = next((e for e in events(result['trace_id']) if e['event_type'] == 'effective_request' and e.get('call_stage') == 'judge'))
    assert request['arguments']['extra_body'] == {'thinking': {'type': 'disabled'}}
    assert item_judge_agent.ECD_JUDGE_SETTINGS == {'model': 'deepseek-flash', 'thinking': 'disabled', 'temperature': 0, 'settings_id': 'deepseek-flash/non-thinking/t0'}
    for kind in ('spec', 'item'):
        assert 'thinking' not in provider.bodies(kind)[0]
    item_request = next((e for e in events(result['trace_id']) if e['event_type'] == 'effective_request' and e.get('call_stage') == 'item'))
    assert 'extra_body' not in item_request['arguments']

def test_the_final_run_stops_when_a_response_shows_reasoning(isolated, monkeypatch, tmp_path):
    data = json.loads((defects.TARGET / 'cases.json').read_text(encoding='utf-8'))
    target = tmp_path / 'final'
    target.mkdir()
    (target / 'cases.json').write_text(json.dumps({**data, 'cases': data['cases'][:2]}), encoding='utf-8')
    monkeypatch.setattr(defects, 'TARGET', target)
    monkeypatch.setattr(defects, 'clean_items', lambda out=None: [])
    monkeypatch.setattr(defects, '_reasoning_tokens', lambda trace_id: 900)
    from tests.test_ecd_pipeline import Provider as P
    P(monkeypatch, judge=[lambda body: raw_v4()])
    assert defects.final(1.0)['stop_reason'] == 'thinking_detected'
    rows = [json.loads(l) for l in (target / defects.FINAL_FILES['defects']).read_text(encoding='utf-8').splitlines()]
    assert rows[0]['status'] == 'judged' and rows[1]['status'] == 'skipped_thinking_detected'

def test_clean_items_are_the_22_recorded_v31_items():
    items = defects.clean_items()
    assert len(items) == 22 and {i['arm'] for i in items} == {'derived', 'reviewed'}
    assert all((i['v3_verdict']['auto_check_passed'] for i in items))

def _copy_run(tmp_path, run='g6-v31-derived'):
    import shutil
    from scripts.run_ecd_research_batch import OUT
    (tmp_path / run).mkdir()
    for f in ('results.jsonl', 'review_blind.jsonl', 'review_key.json'):
        shutil.copy(OUT / run / f, tmp_path / run / f)
    return run

def test_knowledge_review_pack_has_its_guide_blinding_note_and_abstention_sheet(tmp_path):
    from scripts import build_review_pack as pack
    run = _copy_run(tmp_path)
    target = pack.build(run, out=tmp_path)
    manifest = json.loads((target / 'MANIFEST.json').read_text(encoding='utf-8'))
    guide = (target / 'REVIEWER_GUIDE.md').read_text(encoding='utf-8')
    assert manifest['design'] == 'knowledge' and manifest['abstentions'] == 13
    assert 'Scenario assumptions' not in guide and 'supports_knowledge_item' in guide
    assert guide.count('the item tests the named concept, not a different one') == 2 and 'without LLM assistance' in guide
    assert 'plain question' in manifest['blinding_limit'] and 'sealed/abstentions_key.json' in manifest['do_not_share_until_all_reviews_are_complete']
    shared = (target / 'abstentions.jsonl').read_text(encoding='utf-8')
    assert 'trace_id' not in shared and 'mention_only' not in shared
    sheet = target / 'abstention_ratings_template_reviewer_1.csv'
    assert any(('missing' in p or 'not in' in p for p in pack.check_abstentions(run, sheet, out=tmp_path)))
    rows = list(csv.DictReader(sheet.open(encoding='utf-8')))
    filled = tmp_path / 'filled.csv'
    with filled.open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(({**r, 'supports_knowledge_item': 'no'} for r in rows))
    assert pack.check_abstentions(run, filled, out=tmp_path) == []

def test_scenario_runs_still_get_the_g6_guide(tmp_path):
    from scripts import build_review_pack as pack
    assert not pack.is_knowledge_run({'x': {'judge': {'rubric_version': 'ecd-judge-rubric-v2'}}, 'y': {'judge': None}})
    assert pack.is_knowledge_run({'x': {'judge': {'rubric_version': 'ecd-judge-rubric-v4'}}})

def test_the_freeze_manifest_matches_the_frozen_files():
    from scripts import write_freeze_manifest as freeze
    if not freeze.MANIFEST.exists():
        pytest.skip('freeze manifest not written in this checkout')
    written = json.loads(freeze.MANIFEST.read_text(encoding='utf-8'))
    assert written['file_sha256'] == {f: freeze.sha(f) for f in freeze.FILES}, 'a frozen file changed: that is a new version'
    assert written['versions']['judge']['settings']['thinking'] == 'disabled'
    assert written['versions']['eligibility_gate'] == 'evidence-role-v2'

def test_review_order_interleaves_and_never_puts_one_concept_twice_in_a_row():
    import random
    from scripts.prepare_heldout_review import interleave
    for t in range(100):
        rng = random.Random(t)
        items = [{'review_id': f'R{c:03d}{k}', 'concept_id': f'C{c}'} for c in range(rng.randint(5, 50)) for k in range(rng.choice([1, 2]))]
        out = interleave(items, 'heldout-v1-review-order')
        assert sorted((x['review_id'] for x in out)) == sorted((x['review_id'] for x in items))
        assert all((out[i]['concept_id'] != out[i - 1]['concept_id'] for i in range(1, len(out))))
        assert interleave(items, 'heldout-v1-review-order') == out

def _fill(path, sheet, header_row, values, clear=()):
    from openpyxl import load_workbook
    wb = load_workbook(path)
    ws = wb[sheet]
    header = [c.value for c in ws[header_row]]
    for row in ws.iter_rows(min_row=header_row + 1):
        rid = row[0].value
        if rid in clear:
            for c in row:
                c.value = None
            continue
        for label, value in values(rid).items():
            row[header.index(label)].value = value
    wb.save(path)

def _fill_all(path, abstention=True):
    from scripts import build_rater_distribution as dist
    _fill(path, dist.SHEETS[1], 1, lambda rid: {'Your answer': 'A', 'Exactly one best answer?': 'yes'})
    _fill(path, dist.SHEETS[2], 2, lambda rid: {'Key correct?': 'yes', 'Grounded in the evidence shown?': 'yes', 'Tests the named concept?': 'no'})
    if abstention:
        _fill(path, dist.SHEETS[3], 1, lambda rid: {'Supports a question?': 'unsure'})

def test_rater_workbooks_structure_blinding_and_second_rater_sample(tmp_path):
    from openpyxl import load_workbook
    from scripts import build_rater_distribution as dist
    if not dist.PACK.exists():
        pytest.skip('held-out pack not present')
    record = dist.build(out=tmp_path / 'distribution')
    assert record['leak_scan'] == 'clean' and record['main_items'] == 74 and (record['second_items'] == 25)
    assert record['files'] == {'main_rater': ['Ratings_Main.xlsx', 'Reviewer_Guide.docx'], 'second_rater': ['Ratings_Second.xlsx', 'Reviewer_Guide.docx']}
    main = load_workbook(tmp_path / 'distribution/main_rater/Ratings_Main.xlsx')
    second = load_workbook(tmp_path / 'distribution/second_rater/Ratings_Second.xlsx')
    assert main.sheetnames == list(dist.SHEETS) and second.sheetnames == list(dist.SHEETS[:3])
    step2 = main[dist.SHEETS[2]]
    assert step2['A1'].value == dist.BANNER
    for ws in main.worksheets:
        assert ws.protection.sheet and (not ws.protection.password)
    ws1 = main[dist.SHEETS[1]]
    assert ws1['C2'].protection.locked and (not ws1['H2'].protection.locked) and (not ws1['J2'].protection.locked)
    lists = {dv.formula1 for dv in ws1.data_validations.dataValidation}
    assert '"yes,no"' in lists and any((f.startswith('"A,B') for f in lists))
    ids = [json.loads(l)['review_id'] for l in (dist.PACK / 'phase1_items.jsonl').read_text(encoding='utf-8').splitlines()]
    chosen, alloc = dist.second_rater_sample(ids)
    assert chosen == record['second_items_list'] == dist.second_rater_sample(ids)[0] and set(chosen) <= set(ids)
    assert sum(alloc['allocation_by_arm'].values()) == 25
    for arm, n in alloc['items_by_arm'].items():
        assert abs(alloc['allocation_by_arm'][arm] - 25 * n / 74) < 1

def test_import_final_round_trip_and_rejections(tmp_path):
    import shutil
    from scripts import build_rater_distribution as dist
    if not dist.PACK.exists():
        pytest.skip('held-out pack not present')
    record = dist.build(out=tmp_path / 'distribution')
    main = tmp_path / 'distribution/main_rater/Ratings_Main.xlsx'
    second = tmp_path / 'distribution/second_rater/Ratings_Second.xlsx'
    received = tmp_path / 'received'
    _fill_all(main)
    bad = tmp_path / 'bad.xlsx'
    shutil.copy(main, bad)
    _fill(bad, dist.SHEETS[1], 1, lambda rid: {'Exactly one best answer?': 'maybe'} if rid == 'H003' else {}, clear=('H001',))
    _fill(bad, dist.SHEETS[3], 1, lambda rid: {}, clear=('N05',))
    with pytest.raises(ValueError) as err:
        dist.import_final('main', bad, received)
    text = str(err.value)
    assert 'Step 1: missing row H001' in text and "H003 Exactly one best answer?='maybe'" in text and ('Abstention: missing row N05' in text)
    with pytest.raises(ValueError, match="not the second rater's workbook"):
        dist.import_final('second', main, received, sample_items=record['second_items_list'])
    result = dist.import_final('main', main, received)
    rows = list(csv.DictReader(open(received / 'ratings_main_rater.csv', encoding='utf-8')))
    assert result['items'] == 74 and result['abstentions'] == 37 and (len(rows) == 74)
    assert list(rows[0]) == ['review_id', 'reviewer_id', 'p1_own_answer', 'p1_single_best_answer', 'p1_note', 'p2_key_correct', 'p2_grounded', 'p2_tests_named_concept', 'p2_note']
    assert rows[0]['p1_own_answer'] == 'A' and rows[0]['p2_tests_named_concept'] == 'no'
    _fill_all(second, abstention=False)
    out = dist.import_final('second', second, received, sample_items=record['second_items_list'])
    assert out['items'] == 25 and (received / 'ratings_second_rater.csv').exists()

def test_d4_d5_imports_part2_workbook_and_merge(tmp_path):
    """D-4: the main rater's first 25 come from a second-rater workbook, blanks are kept (never
    imputed), and the remaining 49 come from a part-2 workbook. D-5: transcribed abstentions."""
    import shutil
    from openpyxl import load_workbook
    from scripts import build_rater_distribution as dist
    if not dist.PACK.exists():
        pytest.skip('held-out pack not present')
    record = dist.build(out=tmp_path / 'distribution')
    overlap = record['second_items_list']
    received = tmp_path / 'received'
    a = tmp_path / 'rater_a.xlsx'
    shutil.copy(tmp_path / 'distribution/second_rater/Ratings_Second.xlsx', a)
    _fill_all(a, abstention=False)
    b = tmp_path / 'rater_b.xlsx'
    shutil.copy(a, b)
    _fill(b, dist.SHEETS[1], 1, lambda rid: {'Exactly one best answer?': None} if rid in overlap[:2] else {})
    with pytest.raises(ValueError, match="this is not the main rater's workbook"):
        dist.import_final('main', a, received, sample_items=overlap)
    part1 = dist.import_final('main', a, received, sample_items=overlap, workbook_role='second', out_name=dist.PART1_CSV)
    assert part1['items'] == 25 and part1['workbook_built_for'] == 'second'
    rows = list(csv.DictReader(open(received / dist.PART1_CSV, encoding='utf-8')))
    assert {r['reviewer_id'] for r in rows} == {'main_rater'} and len(rows) == 25
    with pytest.raises(ValueError, match="Exactly one best answer\\?=''"):
        dist.import_final('second', b, received, sample_items=overlap, allow_blank={(overlap[0], 'p1_single_best_answer')})
    blank = frozenset(((rid, 'p1_single_best_answer') for rid in overlap[:2]))
    out = dist.import_final('second', b, received, sample_items=overlap, allow_blank=blank)
    assert out['blank_cells'] == sorted((f'{rid}:p1_single_best_answer' for rid in overlap[:2]))
    rows = {r['review_id']: r for r in csv.DictReader(open(received / 'ratings_second_rater.csv', encoding='utf-8'))}
    assert rows[overlap[0]]['p1_single_best_answer'] == '' and rows[overlap[2]]['p1_single_best_answer'] == 'yes'
    changed = tmp_path / 'changed.xlsx'
    shutil.copy(a, changed)
    wb = load_workbook(changed)
    wb[dist.SHEETS[1]]['C2'].value = 'edited'
    wb.save(changed)
    with pytest.raises(ValueError, match='question text differs from the pack'):
        dist.import_final('main', changed, received, sample_items=overlap, workbook_role='second')
    ids = [f'N{i:02d}' for i in range(1, 38)]
    with pytest.raises(ValueError, match='missing row N37'):
        dist.import_abstention_transcription({i: 'yes' for i in ids[:-1]}, received=received)
    with pytest.raises(ValueError, match="N01 answer='maybe'"):
        dist.import_abstention_transcription({**{i: 'yes' for i in ids}, 'N01': 'maybe'}, received=received)
    res = dist.import_abstention_transcription({i: 'no' if i == 'N03' else 'yes' for i in ids}, {'N03': 'too thin'}, received=received)
    abst = list(csv.DictReader(open(received / dist.ABSTENTION_CSV, encoding='utf-8')))
    assert res['answers'] == {'no': 1, 'yes': 36} and len(abst) == 37 and (abst[2]['note'] == 'too thin')
    part2 = dist.build_part2(out=tmp_path / 'distribution', done=overlap)
    assert part2['items'] == 49 and part2['leak_scan'] == 'clean' and (not set(part2['item_ids']) & set(overlap))
    wb2 = tmp_path / 'distribution/main_rater_part2/Ratings_Main_Part2.xlsx'
    assert load_workbook(wb2).sheetnames == list(dist.SHEETS[:3])
    _fill_all(wb2, abstention=False)
    dist.import_final('main_part2', wb2, received, sample_items=part2['item_ids'])
    merged = dist.merge_main(received)
    assert merged['items'] == 74 and merged['by_sitting'] == {1: 25, 2: 49}
    rows = list(csv.DictReader(open(received / dist.MAIN_CSV, encoding='utf-8')))
    assert [r['review_id'] for r in rows] == [f'H{i:03d}' for i in range(1, 75)]
    shutil.copy(received / dist.PART1_CSV, received / 'ratings_main_rater_part2.csv')
    with pytest.raises(ValueError, match='in both sittings'):
        dist.merge_main(received)
