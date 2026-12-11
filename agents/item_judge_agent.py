"""Independent rubric judge for candidate assessment items.

This is a screening opinion, never the final acceptance decision. Human
review and adjudication remain mandatory before form activation.
"""
import json, os
from pathlib import Path
from eval.cost_ledger import log_run
RUBRIC = json.loads((Path(__file__).resolve().parent.parent / 'assessment' / 'item_review_rubric.json').read_text(encoding='utf-8'))
SYSTEM = "You independently review a software-engineering MCQ. Use only the supplied source evidence and rubric. Score every non-difficulty criterion from 1 to 5, classify difficulty as easy/medium/hard, identify defects, and decide accept/revise/reject. Return JSON only. Do not assume the author's answer is correct."

def judge_item(item, citations):
    from openai import OpenAI
    client = OpenAI(api_key=os.environ['DEEPSEEK_API_KEY'], base_url='https://api.deepseek.com')
    model = os.environ.get('JUDGE_MODEL', 'deepseek-chat')
    payload = {'rubric': RUBRIC, 'candidate': item, 'source_evidence': citations}
    response = client.chat.completions.create(model=model, messages=[{'role': 'system', 'content': SYSTEM}, {'role': 'user', 'content': json.dumps(payload)}], response_format={'type': 'json_object'}, temperature=0)
    verdict = json.loads(response.choices[0].message.content)
    if verdict.get('decision') not in RUBRIC['decision_values']:
        raise ValueError('Judge returned an invalid decision')
    scores = verdict.get('scores', {})
    for criterion in ('source_grounding', 'concept_alignment', 'single_best_answer', 'distractor_quality', 'clarity', 'answer_cues'):
        if type(scores.get(criterion)) is not int or not 1 <= scores[criterion] <= 5:
            raise ValueError(f'Judge omitted score: {criterion}')
    log_run(category='Assessment', provider='deepseek', model=model, step='mcq_rubric_judge', ref_id=item.get('item_id', item.get('question', 'unknown'))[:120], input_tokens=response.usage.prompt_tokens, output_tokens=response.usage.completion_tokens, request=payload, response=verdict)
    return verdict
_ASSESSMENT = Path(__file__).resolve().parent.parent / 'assessment'
ECD_RUBRIC_V1 = json.loads((_ASSESSMENT / 'ecd_judge_rubric.v1.json').read_text(encoding='utf-8'))
ECD_RUBRIC_V2 = json.loads((_ASSESSMENT / 'ecd_judge_rubric.v2.json').read_text(encoding='utf-8'))
ECD_RUBRIC_V3 = json.loads((_ASSESSMENT / 'ecd_judge_rubric.v3.json').read_text(encoding='utf-8'))
ECD_RUBRIC = json.loads((_ASSESSMENT / 'ecd_judge_rubric.v4.json').read_text(encoding='utf-8'))
ECD_SYSTEM_V1 = 'You independently review an automatically produced assessment specification\nand the multiple-choice item written for it, using only the supplied SWEBOK evidence\nsentences and rubric. First answer the item yourself: the answer key and the author\'s\nexplanation are withheld. Then score every criterion from 1 to 5, classify\ndifficulty, list defects (each with target specification, item or evidence), and\ndecide accept/revise/reject. Check whether the claim over-infers from its cited\nsentences and whether any scenario assumption smuggles in a software engineering\nrule. Return JSON only:\n{"independent_answer_index": 0, "scores": {"<criterion>": 1}, "difficulty": "easy",\n "defects": [{"target": "item", "criterion": "<criterion>", "detail": "..."}],\n "decision": "revise", "rationale": "..."}'
ECD_SYSTEM_V2 = 'You independently review an automatically produced assessment specification\nand the multiple-choice item written for it, using only the supplied SWEBOK evidence\nsentences and rubric. First answer the item yourself: the answer key and the author\'s\nexplanation are withheld. Then score every criterion from 1 to 5, classify\ndifficulty, list defects (each with target specification, item or evidence), and\ndecide accept/revise/reject.\n\nDistinguish scenario facts from technical rules. Scenario facts describe the\nparticular situation (what exists, what calls or uses what, which inputs are\ngiven, what changed) and may define a term locally for the task; they are\nlegitimate. Applying a definition or principle that the cited sentences state to\nsuch a scenario is legitimate and is not over-inference. Flag over-inference only\nwhen the claim or the key relies on a rule, property or consequence the cited\nsentences do not state, and flag an assumption only when it states a general\nsoftware engineering rule, standard, best practice or consequence that the\nevidence does not state. Set assumptions_contradictory to true when scenario facts,\nthe given information or the stem cannot all hold at once. Return JSON only:\n{"independent_answer_index": 0, "scores": {"<criterion>": 1}, "difficulty": "easy",\n "assumptions_contradictory": false,\n "defects": [{"target": "item", "criterion": "<criterion>", "detail": "..."}],\n "decision": "revise", "rationale": "..."}'
ECD_JUDGE_PROMPT_VERSION_V2 = 'ecd-item-judge-v2'
ECD_JUDGE_VALIDATOR_VERSION_V2 = 'ecd-judge-verdict-v2'
ECD_SYSTEM_V3 = 'You independently review a knowledge-level multiple-choice item and the\nspecification it was written for, using only the supplied SWEBOK evidence sentences\nand rubric. The item asks the learner to recognise a definition, purpose,\ncharacteristic or distinction; it has no scenario. First answer the item yourself:\nthe answer key and the author\'s explanation are withheld. Then score every\ncriterion from 1 to 5, except assumptions_legitimate, which is "n/a" because the\nspecification has no assumptions. Classify difficulty, list defects (each with\ntarget specification, item or evidence), set both flags, and decide\naccept/revise/reject.\n\nclaim_supported: does the cited sentence state the definition, purpose,\ncharacteristic or distinction that the keyed option relies on? Score it against\nthe cited sentences and the options, not against the item\'s other qualities.\ninvalidating_flaw: true when any flaw you identify invalidates the key or the\nsingle best answer (no correct option, two defensible options, a false premise in\nthe question, or a key the evidence does not state). If it is true, you must not\ndecide accept. assumptions_contradictory: true only if facts stated in the stem\ncannot all hold at once. Return JSON only:\n{"independent_answer_index": 0, "scores": {"<criterion>": 1, "assumptions_legitimate": "n/a"},\n "difficulty": "easy", "assumptions_contradictory": false, "invalidating_flaw": false,\n "defects": [{"target": "item", "criterion": "<criterion>", "detail": "..."}],\n "decision": "revise", "rationale": "..."}'
ECD_JUDGE_PROMPT_VERSION_V3 = 'ecd-item-judge-v3'
ECD_JUDGE_VALIDATOR_VERSION_V3 = 'ecd-judge-verdict-v3'
CHECKLIST = tuple(ECD_RUBRIC['checklist'])
CHECKLIST_PASS = ECD_RUBRIC['checklist_pass']
ECD_SYSTEM = ECD_SYSTEM_V3.replace('cannot all hold at once. Return JSON only:', 'cannot all hold at once.\n\nThen answer the four checklist questions in the rubric, each true (yes) or\nfalse (no):\n' + '\n'.join((f'{k}: {q}' for k, q in ECD_RUBRIC['checklist'].items())) + '\nAnswer them from the item and evidence alone; they are separate from the scores. Return JSON only:', 1).replace('"invalidating_flaw": false,\n', '"invalidating_flaw": false,\n "checklist": {"C1": true, "C2": true, "C3": false, "C4": false},\n', 1)
assert ECD_SYSTEM.count('C1: Does the stem') == 1 and '"checklist": {"C1"' in ECD_SYSTEM
ECD_JUDGE_PROMPT_VERSION = 'ecd-item-judge-v4'
ECD_JUDGE_VALIDATOR_VERSION = 'ecd-judge-verdict-v4'
ECD_JUDGE_MODEL = ECD_RUBRIC['judge_model']
ECD_JUDGE_EXTRA_BODY = {'thinking': {'type': 'disabled'}}
ECD_JUDGE_TEMPERATURE = 0
ECD_JUDGE_SETTINGS = {'model': ECD_JUDGE_MODEL, 'thinking': 'disabled', 'temperature': ECD_JUDGE_TEMPERATURE, 'settings_id': 'deepseek-flash/non-thinking/t0'}
ECD_CRITERIA = tuple(ECD_RUBRIC['criteria'])
assert ECD_CRITERIA == tuple(ECD_RUBRIC_V2['criteria']) == tuple(ECD_RUBRIC_V3['criteria']), 'v3 and v4 keep the nine criteria'

def _design(spec, version=None):
    """v4 (or v3 when asked) for knowledge-level task-model specs; v2 for schema-1.0.0 (scenario) specs."""
    if not spec.get('task_model'):
        return 'v2'
    return version or 'v4'

def judge_payload(spec, item, citations, version=None):
    """What the judge sees: specification, item WITHOUT key, explanation or option order, evidence."""
    rubric = {'v4': ECD_RUBRIC, 'v3': ECD_RUBRIC_V3, 'v2': ECD_RUBRIC_V2}[_design(spec, version)]
    return {'rubric': rubric, 'specification': {k: spec[k] for k in ('concept_name', 'claim', 'claim_support', 'expected_evidence', 'task')}, 'candidate': {'question': item['question'], 'options': item['options'], 'author_support_sentence': citations[item['support_ref']]['sentence_id']}, 'evidence_sentences': [{'id': c['sentence_id'], 'text': c['source_text_span'], 'section': c['section'], 'page': c['page']} for c in citations]}

def validate_ecd_verdict(verdict, item):
    """v2 verdicts (schema-1.0.0 specs)."""
    if not isinstance(verdict, dict) or verdict.get('decision') not in ECD_RUBRIC_V2['decision_values']:
        raise ValueError('Judge returned an invalid decision')
    scores = verdict.get('scores')
    if not isinstance(scores, dict):
        raise ValueError('Judge omitted scores')
    for criterion in ECD_CRITERIA:
        if type(scores.get(criterion)) is not int or not 1 <= scores[criterion] <= 5:
            raise ValueError(f'Judge omitted score: {criterion}')
    answer = verdict.get('independent_answer_index')
    if type(answer) is not int or not 0 <= answer < len(item['options']):
        raise ValueError('Judge omitted a valid independent answer')
    if verdict.get('difficulty') not in ECD_RUBRIC_V2['difficulty_values']:
        raise ValueError('Judge omitted difficulty')
    defects = verdict.get('defects', [])
    if not isinstance(defects, list) or any((not isinstance(d, dict) or d.get('target') not in ECD_RUBRIC_V2['defect_targets'] for d in defects)):
        raise ValueError('Judge defects must name a target')
    contradictory = verdict.get('assumptions_contradictory')
    if not isinstance(contradictory, bool):
        raise ValueError('Judge omitted assumptions_contradictory')
    key_agreement = answer == item['correct_index']
    passed = verdict['decision'] == 'accept' and key_agreement and (min((scores[c] for c in ECD_CRITERIA)) >= 3) and (not contradictory)
    return ({'decision': verdict['decision'], 'scores': {c: scores[c] for c in ECD_CRITERIA}, 'independent_answer_index': answer, 'key_agreement': key_agreement, 'difficulty': verdict['difficulty'], 'assumptions_contradictory': contradictory, 'defects': defects, 'rationale': str(verdict.get('rationale', '')), 'rubric_version': ECD_RUBRIC_V2['version'], 'auto_check_passed': passed, 'advisory': True}, 'server_key_comparison')

def validate_ecd_verdict_v4(verdict, item, spec):
    """v4 verdicts: the v3 verdict plus the four checklist answers, which enter the gate."""
    out, transformation = validate_ecd_verdict_v3(verdict, item, spec, rubric=ECD_RUBRIC)
    checklist = verdict.get('checklist')
    if not isinstance(checklist, dict) or any((not isinstance(checklist.get(k), bool) for k in CHECKLIST)):
        raise ValueError('Judge omitted a checklist answer (C1-C4 must each be true or false)')
    answers = {k: checklist[k] for k in CHECKLIST}
    failed = [k for k in CHECKLIST if answers[k] != CHECKLIST_PASS[k]]
    return ({**out, 'checklist': answers, 'checklist_failed': failed, 'v3_gate_passed': out['auto_check_passed'], 'auto_check_passed': out['auto_check_passed'] and (not failed)}, transformation)

def validate_ecd_verdict_v3(verdict, item, spec, rubric=None):
    """v3 verdicts (knowledge-level specs). assumptions_legitimate is stored as
    'n/a' when the spec has no assumptions, whatever the judge returned. An accept
    with invalidating_flaw true is kept, marked inconsistent, and does not pass."""
    rubric = rubric or ECD_RUBRIC_V3
    if not isinstance(verdict, dict) or verdict.get('decision') not in rubric['decision_values']:
        raise ValueError('Judge returned an invalid decision')
    raw = verdict.get('scores')
    if not isinstance(raw, dict):
        raise ValueError('Judge omitted scores')
    not_applicable = {c for c in rubric['not_applicable'] if not spec['task']['assumptions']}
    scores = {}
    for criterion in ECD_CRITERIA:
        if criterion in not_applicable:
            scores[criterion] = 'n/a'
        elif type(raw.get(criterion)) is not int or not 1 <= raw[criterion] <= 5:
            raise ValueError(f'Judge omitted score: {criterion}')
        else:
            scores[criterion] = raw[criterion]
    answer = verdict.get('independent_answer_index')
    if type(answer) is not int or not 0 <= answer < len(item['options']):
        raise ValueError('Judge omitted a valid independent answer')
    if verdict.get('difficulty') not in rubric['difficulty_values']:
        raise ValueError('Judge omitted difficulty')
    defects = verdict.get('defects', [])
    if not isinstance(defects, list) or any((not isinstance(d, dict) or d.get('target') not in rubric['defect_targets'] for d in defects)):
        raise ValueError('Judge defects must name a target')
    flags = {k: verdict.get(k) for k in ('assumptions_contradictory', 'invalidating_flaw')}
    for name, value in flags.items():
        if not isinstance(value, bool):
            raise ValueError(f'Judge omitted {name}')
    key_agreement = answer == item['correct_index']
    applicable = [s for s in scores.values() if s != 'n/a']
    inconsistent = verdict['decision'] == 'accept' and flags['invalidating_flaw']
    passed = verdict['decision'] == 'accept' and (not flags['invalidating_flaw']) and key_agreement and (min(applicable) >= 3) and (not flags['assumptions_contradictory'])
    return ({'decision': verdict['decision'], 'scores': scores, 'independent_answer_index': answer, 'key_agreement': key_agreement, 'difficulty': verdict['difficulty'], **flags, 'inconsistent_accept': inconsistent, 'defects': defects, 'rationale': str(verdict.get('rationale', '')), 'rubric_version': rubric['version'], 'auto_check_passed': passed, 'advisory': True}, 'server_key_comparison')

def judge_ecd_item(spec, item, citations, version=None):
    """One combined semantic review, traced inside the current ECD generation
    trace. Advisory: a pass is screening evidence, never human acceptance, and an
    invalid or failed verdict counts as not accepted. Knowledge-level specs get
    judge v4 (``version="v3"`` reproduces v3); schema-1.0.0 specs keep judge v2.
    v4 pins its model; v2 and v3 keep the JUDGE_MODEL default they ran with."""
    from agents.mcq_agent import ProviderCall, _active_trace, _attempt
    trace = _active_trace.get()
    if trace is None:
        raise RuntimeError('The ECD judge runs inside an ECD generation trace')
    design = _design(spec, version)
    model = ECD_JUDGE_MODEL if design == 'v4' else os.environ.get('JUDGE_MODEL', 'deepseek-chat')
    system, prompt_version, validator_version, validate = {'v4': (ECD_SYSTEM, ECD_JUDGE_PROMPT_VERSION, ECD_JUDGE_VALIDATOR_VERSION, lambda verdict: validate_ecd_verdict_v4(verdict, item, spec)), 'v3': (ECD_SYSTEM_V3, ECD_JUDGE_PROMPT_VERSION_V3, ECD_JUDGE_VALIDATOR_VERSION_V3, lambda verdict: validate_ecd_verdict_v3(verdict, item, spec)), 'v2': (ECD_SYSTEM_V2, ECD_JUDGE_PROMPT_VERSION_V2, ECD_JUDGE_VALIDATOR_VERSION_V2, lambda verdict: validate_ecd_verdict(verdict, item))}[design]
    call = ProviderCall('judge', 'deepseek', model, 'DEEPSEEK_API_KEY', 'https://api.deepseek.com', system, prompt_version, validator_version, 'Assessment', 'ecd_item_judge', ECD_JUDGE_TEMPERATURE, extra_body=ECD_JUDGE_EXTRA_BODY if design == 'v4' else None)
    payload = judge_payload(spec, item, citations, version)
    return _attempt(trace, call, spec['concept_name'], citations, lambda: json.dumps(payload, ensure_ascii=False), validate)
