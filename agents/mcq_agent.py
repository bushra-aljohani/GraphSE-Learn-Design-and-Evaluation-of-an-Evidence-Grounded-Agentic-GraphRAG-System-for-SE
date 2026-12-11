"""Author test-bank MCQs independently of the formative question generator."""
import json
import hashlib
import logging
import os
import random
import re
import time
import unicodedata
import uuid
from contextvars import ContextVar
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from agents.assessment_agent import MODEL, _excerpts_block
from eval.cost_ledger import PRICING, audit_hash, estimate_cost, log_generation_event, log_run
PROMPT_VERSION = 'mcq-evidence-author-v1'
VALIDATOR_VERSION = 'mcq-structure-source-ref-v1'
_active_trace = ContextVar('mcq_generation_trace', default=None)
_logger = logging.getLogger(__name__)

class GenerationAuditError(RuntimeError):
    """Audit unavailable: abort generation, never trigger the ValueError retry."""

class generation_trace:
    """Scope the existing bank retry loop; standalone calls use the same scope.

    IDs describe authoring, never grading attempts. No student identifiers,
    transactions, model retry policy or question-selection policy are changed.
    """

    def __init__(self, concept_name, **context):
        self.trace_id = uuid.uuid4().hex
        self.concept_name = concept_name
        self.context = context
        self.sequence = 0
        self.attempt_number = 0
        self.last_attempt_id = None
        self.last_attempt_outcome = None
        self.outcome = 'validated'
        self.failed = False
        self.transport_counts = {}
        self.stage_attempts = {}
        self.started = time.monotonic()

    def emit(self, event_type, **payload):
        self.sequence += 1
        try:
            return log_generation_event({'schema_version': 'mcq-trace-v1', 'trace_id': self.trace_id, 'event_id': uuid.uuid4().hex, 'sequence': self.sequence, 'event_type': event_type, **payload})
        except Exception:
            self.failed = True
            _logger.error('MCQ audit write failed; trace=%s event=%s', self.trace_id, event_type)
            raise GenerationAuditError('MCQ audit storage unavailable; generation trace is incomplete') from None

    def __enter__(self):
        files = [Path(__file__), Path(__file__).with_name('assessment_agent.py')]
        self.emit('request_started', state='incomplete', concept_name=self.concept_name, context=self.context, code_sha256={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}, prompt_version=PROMPT_VERSION, prompt_sha256=audit_hash(PROMPT), validator_version=VALIDATOR_VERSION)
        self.token = _active_trace.set(self)
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if not self.failed:
                outcome = self.outcome if exc is None else 'interrupted' if not isinstance(exc, Exception) else 'rejected' if isinstance(exc, (ValueError, TypeError)) and self.last_attempt_outcome != 'failed' else 'failed'
                self.emit('request_finished', outcome=outcome, exception_type=exc_type.__name__ if exc_type else None, attempt_count=self.attempt_number, latency_ms=round((time.monotonic() - self.started) * 1000, 1))
        finally:
            _active_trace.reset(self.token)
        return False

    def transport_hooks(self, attempt_id):
        """Observe SDK HTTP retries without changing retry/timeout defaults.

        Hooks never raise into the SDK: a logging failure must not itself cause
        an SDK retry. The author fails explicitly after the SDK returns instead.
        Authorization headers, URLs, request bodies and exception strings are
        deliberately excluded from these transport summaries.
        """
        starts = {}

        def record(event_type, **payload):
            try:
                self.emit(event_type, attempt_id=attempt_id, **payload)
            except GenerationAuditError:
                pass

        def request_hook(request):
            number = self.transport_counts.get(attempt_id, 0) + 1
            starts[id(request)] = (number, time.monotonic())
            self.transport_counts[attempt_id] = number
            record('transport_started', transport_attempt=number, state='incomplete')

        def response_hook(response):
            number, started = starts.get(id(response.request), (None, time.monotonic()))
            record('transport_response', transport_attempt=number, status_code=response.status_code, provider_request_id=response.headers.get('x-request-id'), headers_latency_ms=round((time.monotonic() - started) * 1000, 1))
        return {'request': [request_hook], 'response': [response_hook]}
PROMPT = 'Author ONE multiple-choice software engineering TEST item, using\nonly the supplied SWEBOK excerpts. Ask a focused application or distinction\nquestion, not a generic \'explain the concept\' teaching check. Provide 3 or 4\ndistinct options and exactly one unambiguously correct option. Distractors\nmust be plausible confusions of the supplied context, not unrelated trivia.\nDo not use all/none of the above. Return JSON:\n{"question":"...", "options":["...","...","...","..."],\n "correct_index":0, "explanation":"Why the correct option follows from the excerpt",\n "support_ref":0}.\nsupport_ref must be the zero-based number of the single supplied excerpt that\nbest substantiates the correct option. Do not copy or paraphrase a quotation;\nthe server will attach the exact source text from support_ref. Never introduce\nan unsupported premise. This is a separate test bank, never a formative item.'

def _comparable_text(value):
    return re.sub('\\s+', ' ', unicodedata.normalize('NFKC', value).casefold()).strip()

def validate_mcq(item, citations):
    if not isinstance(item, dict):
        raise ValueError('MCQ must be an object')
    for key in ('question', 'explanation'):
        if not isinstance(item.get(key), str) or not item[key].strip():
            raise ValueError(f'Missing MCQ {key}')
    options = item.get('options')
    if not isinstance(options, list) or len(options) not in (3, 4):
        raise ValueError('MCQ needs 3–4 options')
    if any((not isinstance(o, str) or not o.strip() for o in options)):
        raise ValueError('Empty MCQ option')
    if len({o.strip().casefold() for o in options}) != len(options):
        raise ValueError('Duplicate MCQ options')
    index = item.get('correct_index')
    if type(index) is not int or not 0 <= index < len(options):
        raise ValueError('Invalid MCQ answer key')
    support_ref = item.get('support_ref')
    if support_ref is not None:
        if type(support_ref) is not int or not 0 <= support_ref < len(citations):
            raise ValueError('MCQ support reference is invalid')
        source_span = citations[support_ref].get('source_text_span')
        if not isinstance(source_span, str) or not source_span.strip():
            raise ValueError('MCQ support reference has no source text')
        return {**{k: item[k] for k in ('question', 'options', 'correct_index', 'explanation')}, 'support_ref': support_ref, 'support_quote': source_span.strip()}
    support_quote = item.get('support_quote')
    if not isinstance(support_quote, str) or not support_quote.strip():
        raise ValueError('Missing MCQ support evidence')
    quote = _comparable_text(support_quote)
    if not any((quote in _comparable_text(c['source_text_span']) for c in citations)):
        raise ValueError('MCQ support quote is absent from its source')
    return {k: item[k] for k in ('question', 'options', 'correct_index', 'explanation', 'support_quote')}

def generate_mcq(concept_name, citations, spec=None, feedback=None):
    """Same two-argument interface, prompt, validation and returned item as before.

    With ``spec`` (a specification that has already passed the G1 validator),
    the same Author writes an item for that specification instead. The returned
    item has the same fields either way. ``feedback`` (knowledge-level specs
    only): the validator's reason for rejecting the previous candidate.
    """
    trace = _active_trace.get()
    if trace is None:
        with generation_trace(concept_name) as trace:
            return _author(concept_name, citations, spec, trace, feedback)
    return _author(concept_name, citations, spec, trace, feedback)

def _author(concept_name, citations, spec, trace, feedback=None):
    if spec is None:
        return _attempt(trace, LEGACY_ITEM_CALL, concept_name, citations, lambda: f'Concept: {concept_name}\n{_excerpts_block(citations)}', lambda parsed: _legacy_validated(parsed, citations), precheck=lambda: _require_evidence(citations))
    if spec.get('task_model'):

        def message():
            text = _knowledge_item_message(concept_name, spec, citations)
            if feedback:
                text += '\nThe previous item was rejected by the deterministic validator: ' + feedback + '\nWrite a corrected item.'
            return text
        return _attempt(trace, ECD_ITEM_CALL, concept_name, citations, message, lambda parsed: (validate_knowledge_mcq(parsed, citations, spec, trace.trace_id), 'server_evidence_attachment_and_option_shuffle'), precheck=lambda: _require_validated_spec(spec, citations), attempt_kind='repair' if feedback else None)
    return _attempt(trace, ECD_ITEM_CALL_V1, concept_name, citations, lambda: _ecd_item_message(concept_name, spec, citations), lambda parsed: (validate_ecd_mcq(parsed, citations, spec), 'server_evidence_and_assumption_attachment'), precheck=lambda: _require_validated_spec(spec, citations))

def _require_evidence(citations):
    if not citations:
        raise ValueError('No source evidence available for this test item')

def _legacy_validated(parsed, citations):
    item = validate_mcq(parsed, citations)
    return (item, 'server_evidence_attachment' if 'support_ref' in item else 'field_projection')

@dataclass(frozen=True)
class ProviderCall:
    """One kind of traced model call. ``stage`` None is the legacy item call,
    whose events, prompt, settings and ledger rows stay exactly as before."""
    stage: str | None
    provider: str
    model: str
    api_key_env: str
    base_url: str | None
    prompt: str
    prompt_version: str
    validator_version: str
    ledger_category: str
    ledger_step: str
    temperature: float
    response_format: dict | None = None
    extra_body: dict | None = None

def _attempt(trace, call, concept_name, evidence_in, user_content, validate, precheck=None, attempt_kind=None):
    """One traced provider attempt: start, request, response, parse, validate,
    error and finish events, plus one cost-ledger row when the provider was called."""
    from openai import OpenAI, DefaultHttpxClient
    staged = {} if call.stage is None else {'call_stage': call.stage}
    parent = trace.last_attempt_id
    attempt_id = uuid.uuid4().hex
    trace.last_attempt_id = attempt_id
    trace.attempt_number += 1
    if attempt_kind is None:
        if call.stage is None:
            attempt_kind = 'regeneration' if parent else 'initial'
        else:
            attempt_kind = 'regeneration' if trace.stage_attempts.get(call.stage) else 'initial'
    if call.stage is not None:
        trace.stage_attempts[call.stage] = trace.stage_attempts.get(call.stage, 0) + 1
    evidence = json.loads(json.dumps(evidence_in, ensure_ascii=False))
    trace.emit('attempt_started', attempt_id=attempt_id, parent_attempt_id=parent, attempt_number=trace.attempt_number, attempt_kind=attempt_kind, concept_name=concept_name, evidence=evidence, evidence_sha256=audit_hash(evidence), state='incomplete', **staged)
    started = time.monotonic()
    provider_called = False
    response = None
    input_tokens = output_tokens = None
    outcome = 'failed'
    stage = 'input'
    error = None
    api_ms = None
    try:
        if precheck is not None:
            precheck()
        messages = [{'role': 'system', 'content': call.prompt}, {'role': 'user', 'content': user_content()}]
        arguments = {'model': call.model, 'messages': messages, 'response_format': call.response_format or {'type': 'json_object'}, 'temperature': call.temperature}
        if call.extra_body is not None:
            arguments['extra_body'] = call.extra_body
        trace.emit('effective_request', attempt_id=attempt_id, arguments=arguments, prompt_version=call.prompt_version, prompt_sha256=audit_hash(call.prompt), settings_sha256=audit_hash(arguments), openai_sdk_version=version('openai'), **staged)
        stage = 'provider'
        with DefaultHttpxClient(event_hooks=trace.transport_hooks(attempt_id)) as http_client:
            options = {'api_key': os.environ[call.api_key_env], 'http_client': http_client}
            if call.base_url:
                options['base_url'] = call.base_url
            with OpenAI(**options) as client:
                trace.emit('provider_started', attempt_id=attempt_id, model=call.model, sdk_max_retries=client.max_retries, endpoint={'scheme': client.base_url.scheme, 'host': client.base_url.host, 'port': client.base_url.port, 'path': client.base_url.path}, timeout_seconds=http_client.timeout.as_dict(), **staged)
                provider_called = True
                api_start = time.monotonic()
                try:
                    response = client.chat.completions.create(**arguments)
                finally:
                    api_ms = round((time.monotonic() - api_start) * 1000, 1)
        usage = getattr(response, 'usage', None)
        input_tokens = getattr(usage, 'prompt_tokens', None)
        output_tokens = getattr(usage, 'completion_tokens', None)
        choice = response.choices[0] if response.choices else None
        raw = getattr(getattr(choice, 'message', None), 'content', None)
        trace.emit('provider_response', attempt_id=attempt_id, raw_output=raw, response_snapshot=response.model_dump(), response_id=getattr(response, 'id', None), provider_request_id=getattr(response, '_request_id', None), returned_model=getattr(response, 'model', None), system_fingerprint=getattr(response, 'system_fingerprint', None), finish_reason=getattr(choice, 'finish_reason', None), usage=usage.model_dump() if usage is not None else None, latency_ms=api_ms)
        if trace.failed:
            raise GenerationAuditError('MCQ transport audit is incomplete')
        stage = 'parse'
        parsed = json.loads(raw)
        trace.emit('parsed_output', attempt_id=attempt_id, parsed_output=parsed)
        stage = 'validation'
        output, transformation = validate(parsed)
        trace.emit('validation_passed', attempt_id=attempt_id, validator_version=call.validator_version, validated_output=output, transformation=transformation, semantic_judgment='not_performed', **staged)
        outcome = 'validated'
        return output
    except BaseException as exc:
        outcome = 'interrupted' if not isinstance(exc, Exception) else 'rejected' if stage in {'input', 'parse', 'validation'} and isinstance(exc, (ValueError, TypeError)) else 'failed'
        error = f'{stage}:{type(exc).__name__}'
        if not trace.failed:
            trace.emit('attempt_error', attempt_id=attempt_id, stage=stage, outcome=outcome, exception_type=type(exc).__name__, reason=str(exc) if stage in {'input', 'parse', 'validation'} else None, status_code=getattr(exc, 'status_code', None), provider_request_id=getattr(exc, 'request_id', None), **staged)
        raise
    finally:
        trace.last_attempt_outcome = outcome
        cost = estimate_cost(call.model, input_tokens, output_tokens) if provider_called else 0.0
        if not trace.failed:
            if provider_called:
                try:
                    log_run(category=call.ledger_category, provider=call.provider, model=call.model, step=call.ledger_step, ref_id=trace.trace_id, input_tokens=input_tokens, output_tokens=output_tokens, latency_ms=api_ms, error=error, trace_context={'trace_id': trace.trace_id, 'attempt_id': attempt_id, **staged})
                except Exception:
                    trace.failed = True
                    _logger.error('MCQ cost audit write failed; trace=%s', trace.trace_id)
                    raise GenerationAuditError('MCQ cost audit unavailable; trace is incomplete') from None
            trace.emit('attempt_finished', attempt_id=attempt_id, outcome=outcome, provider_called=provider_called, input_tokens=input_tokens, output_tokens=output_tokens, usage_complete=not provider_called or (input_tokens is not None and output_tokens is not None), transport_attempts=trace.transport_counts.get(attempt_id, 0), usage_scope='final_provider_response_only' if provider_called else 'no_provider_call', cost_complete=not provider_called or (cost is not None and trace.transport_counts.get(attempt_id) == 1), cost_usd=cost, pricing={'rates_per_million': PRICING.get(call.model), 'table_sha256': audit_hash(PRICING), 'basis': 'estimated_uncached_token_rates'}, provider_latency_ms=api_ms, latency_ms=round((time.monotonic() - started) * 1000, 1), **staged)
LEGACY_ITEM_CALL = ProviderCall(None, 'openai', MODEL, 'OPENAI_API_KEY', None, PROMPT, PROMPT_VERSION, VALIDATOR_VERSION, 'Tutoring', 'test_bank_mcq', 0.2)
SPEC_PROMPT_VERSION_V2 = 'ecd-spec-derivation-v2'
SPEC_VALIDATOR_VERSION_V2 = 'ecd-spec-shape-v2'
SPEC_PROMPT_VERSION_V3 = 'ecd-spec-derivation-v3'
SPEC_PROMPT_VERSION = 'ecd-spec-derivation-v3.1'
SPEC_VALIDATOR_VERSION = 'ecd-spec-shape-v3'
ECD_PROMPT_VERSION_V1 = 'mcq-ecd-author-v1'
ECD_VALIDATOR_VERSION_V1 = 'mcq-ecd-structure-v1'
ECD_PROMPT_VERSION_V2 = 'mcq-ecd-author-v2'
ECD_VALIDATOR_VERSION_V2 = 'mcq-ecd-structure-v2'
ECD_PROMPT_VERSION_V3 = 'mcq-ecd-author-v3'
ECD_VALIDATOR_VERSION_V3 = 'mcq-ecd-structure-v3'
ECD_PROMPT_VERSION = 'mcq-ecd-author-v4'
ECD_VALIDATOR_VERSION = 'mcq-ecd-structure-v3.1'
SPEC_ALLOWED_ACTIONS = ('identify', 'select', 'distinguish', 'classify', 'determine', 'predict', 'choose')
ABSTAIN_REASONS = ('insufficient_evidence', 'no_observable_claim', 'concept_not_central')
APPROVED_SPEC_STATUSES = ('approved', 'auto_validated')
SPEC_PROMPT_V1 = f'''Write ONE minimal assessment specification (Evidence-Centered\nDesign: claim, expected evidence, task) for a single-best-answer multiple-choice\nitem about ONE software engineering concept, using ONLY the numbered SWEBOK\nevidence sentences supplied. The sentences were located automatically. They may\nonly name or mention the concept. If they do not support a narrow, observable\nclaim about this concept that one single-best-answer item could evidence,\nABSTAIN. Abstaining is a correct outcome, not a failure.\n\nRules:\n- claim: one sentence, "Given <conditions>, the learner can <action> ...". The\n  action must be one of: {', '.join(SPEC_ALLOWED_ACTIONS)}. Never understand,\n  know, explain, describe, design, write, implement or similar. One outcome only;\n  no semicolons.\n- claim_support and expected_evidence.support: IDs of the evidence sentences\n  (e.g. "E2") that state what the claim relies on. Cite only sentences that\n  support it, and at least one sentence that names the concept.\n- expected_evidence.correct_response_shows: what a correct answer demonstrates.\n  expected_evidence.does_not_establish: what a correct answer does NOT show.\n- task.given_information: what the question stem gives the learner.\n- task.assumptions: 0 to 3 labelled scenario facts the learner will be shown\n  (for example "Module A calls two functions of module B."). An assumption must\n  never state a software engineering rule, definition, standard or\n  recommendation; any rule the item relies on must come from the evidence.\n- task.option_count: 3 or 4. task.distractor_targets: 2 or 3 distinct,\n  plausible misconceptions that the evidence contradicts.\n- teaching_points: 2 to 4 short points a tutor should teach before this item,\n  each grounded in the cited sentences.\nReturn JSON only, either\n{{"abstain": true, "reason_code": "{'|'.join(ABSTAIN_REASONS)}", "reason": "..."}}\nor\n{{"abstain": false, "claim": "...", "claim_support": ["E1"],\n "expected_evidence": {{"correct_response_shows": "...", "does_not_establish": "...", "support": ["E1"]}},\n "task": {{"given_information": "...", "assumptions": ["..."], "option_count": 4,\n          "distractor_targets": ["...", "..."]}},\n "teaching_points": ["...", "..."]}}'''
SPEC_PROMPT_V2 = f"""Write ONE minimal assessment specification (Evidence-Centered\nDesign: claim, expected evidence, task) for a single-best-answer multiple-choice\nitem about ONE software engineering concept, using ONLY the numbered SWEBOK\nevidence sentences supplied. The sentences were located automatically.\n\nWhen to write a specification: a definition, principle or characteristic that\nthe evidence states IS enough if the item asks the learner to apply it to a\nconcrete scenario described by labelled scenario facts. For example, from a\ndefinition of coupling: "Given a short description of modules and their\ndependencies, the learner can identify the more loosely coupled design."\n\nWhen to abstain: the evidence only names or mentions the concept (lists it,\nuses it in passing, or refers to it) without stating what it is, what it\nrequires, or how it differs from something else; or no claim about THIS concept\ncould be decided from the evidence alone. Never fill a gap with outside software\nengineering knowledge. Abstaining is a correct outcome, not a failure.\n\nRules:\n- claim: one sentence, "Given <conditions>, the learner can <action> ...". The\n  action must be one of: {', '.join(SPEC_ALLOWED_ACTIONS)}. Never understand,\n  know, explain, describe, design, write, implement or similar. One outcome only;\n  no semicolons.\n- claim_support and expected_evidence.support: IDs of the evidence sentences\n  (e.g. "E2") that state the definition, principle or fact the claim applies.\n  Cite only sentences that support it, and at least one that names the concept.\n- expected_evidence.correct_response_shows: what a correct answer demonstrates.\n  expected_evidence.does_not_establish: what a correct answer does NOT show.\n- task.given_information: what the question stem gives the learner.\n- task.assumptions: 0 to 3 labelled scenario facts about the particular\n  situation the learner is shown (what exists, what calls or uses what, which\n  inputs are given, what changed). A scenario fact may define a term locally for\n  the task (for example "'Affected' means must be modified."). It must never\n  state a general software engineering rule, standard, best practice or\n  consequence: every rule the correct answer relies on must be stated in the\n  cited evidence sentences. Assumptions must not contradict each other or the\n  given information.\n- task.option_count: 3 or 4. task.distractor_targets: 2 or 3 distinct,\n  plausible misconceptions that the evidence contradicts.\n- teaching_points: always a list. When not abstaining, 2 to 4 short points a\n  tutor should teach before this item, each grounded in the cited sentences.\n  When abstaining, an empty list.\nReturn JSON matching the supplied schema. When abstaining, set abstain true,\nreason_code ({'|'.join(ABSTAIN_REASONS)}) and reason, set the specification\nfields to null, and teaching_points to []."""
_TEXT = {'type': 'string'}
_IDS = {'type': 'array', 'items': _TEXT}

def _closed(properties):
    """A strict-mode object: every property required, nothing extra."""
    return {'type': 'object', 'additionalProperties': False, 'required': list(properties), 'properties': properties}
SPEC_SCHEMA_V2 = {'type': 'json_schema', 'json_schema': {'name': 'assessment_specification', 'strict': True, 'schema': _closed({'abstain': {'type': 'boolean'}, 'reason_code': {'type': ['string', 'null'], 'enum': [*ABSTAIN_REASONS, None]}, 'reason': {'type': ['string', 'null']}, 'claim': {'type': ['string', 'null']}, 'claim_support': {'type': ['array', 'null'], 'items': _TEXT}, 'expected_evidence': {'anyOf': [{'type': 'null'}, _closed({'correct_response_shows': _TEXT, 'does_not_establish': _TEXT, 'support': _IDS})]}, 'task': {'anyOf': [{'type': 'null'}, _closed({'given_information': _TEXT, 'assumptions': _IDS, 'option_count': {'type': 'integer'}, 'distractor_targets': _IDS})]}, 'teaching_points': _IDS})}}
ECD_PROMPT_V1 = 'Author ONE single-best-answer multiple-choice software engineering\nTEST item that provides evidence for the assessment claim supplied, using only the\nnumbered SWEBOK evidence sentences supplied.\n- The item must require the claim\'s action under the stated given information.\n- A correct response must show what "Correct response shows" states. Do not test\n  what "Does not establish" lists.\n- Use exactly the stated number of options and exactly one correct option. Each\n  incorrect option must reflect one of the distractor targets.\n- The server shows the scenario assumptions to the learner directly above your\n  stem. Do not restate them, do not add other assumptions, and never introduce a\n  software engineering rule that the evidence sentences do not state.\n- Do not use all/none/both of the above.\nReturn JSON:\n{"question":"stem only", "options":["...","...","...","..."],\n "correct_index":0, "explanation":"Why the correct option follows from the evidence",\n "support_ref":0}.\nsupport_ref is the zero-based number of the single evidence sentence that best\nsubstantiates the correct option, and must be one of the listed support\nsentences. Do not copy or paraphrase a quotation; the server attaches the exact\nsentence. This is a separate test bank, never a formative item.'
SPEC_CALL_V2 = ProviderCall('spec', 'openai', MODEL, 'OPENAI_API_KEY', None, SPEC_PROMPT_V2, SPEC_PROMPT_VERSION_V2, SPEC_VALIDATOR_VERSION_V2, 'Assessment', 'ecd_derivation', 0.2, SPEC_SCHEMA_V2)
ECD_ITEM_CALL_V1 = ProviderCall('item', 'openai', MODEL, 'OPENAI_API_KEY', None, ECD_PROMPT_V1, ECD_PROMPT_VERSION_V1, ECD_VALIDATOR_VERSION_V1, 'Assessment', 'ecd_research_mcq', 0.2)
TASK_MODELS = {'T1': ('Definition', 'a sentence that states what X is'), 'T2': ('Purpose or role', 'a sentence that states what X does, is for or achieves'), 'T3': ('Instance or characteristic', 'a sentence that gives an example, category or property of X'), 'T4': ('Distinction', 'cited sentences that state something about both X and Y')}
ABSTAIN_REASONS_V3 = ('mention_only',)
ELIGIBILITY_RULE = 'A sentence that states what X is, does, is for, or requires is sufficient. Abstain only when X is merely named, listed or mentioned in passing.'
SPEC_PROMPT_V3 = f"""Choose how ONE knowledge-level multiple-choice item will assess ONE software\nengineering concept X, using ONLY the numbered SWEBOK evidence sentences supplied.\nThe item is a short knowledge check after a micro-lesson (revised Bloom: Remember or\nUnderstand). It never presents a scenario, a case or code to apply.\n\nEligibility: {ELIGIBILITY_RULE}\n\nTask models (choose exactly one):\n- T1 Definition: the learner identifies the statement that defines X. Needs {TASK_MODELS['T1'][1]}.\n- T2 Purpose or role: the learner identifies the main purpose of X. Needs {TASK_MODELS['T2'][1]}.\n- T3 Instance or characteristic: the learner identifies a characteristic or example of X.\n  Needs {TASK_MODELS['T3'][1]}.\n- T4 Distinction: the learner distinguishes X from another concept Y. Needs\n  {TASK_MODELS['T4'][1]}; set contrast_concept to Y. This is rare.\n\nFields:\n- template_id: T1, T2, T3 or T4.\n- claim_support: IDs of the sentences (e.g. "E1") that state what the correct answer\n  will rely on, including at least one that states what X is, does, is for or requires.\n- contrast_concept: Y for T4, otherwise null.\n- distractor_targets: 2 or 3 plausible confusions that the cited evidence contradicts or\n  does not support: a related concept's meaning, a too-broad or too-narrow statement, or\n  a common misconception. Describe the confusion; do not write the options.\n- teaching_points: 2 to 4 short points a tutor should teach first, each grounded in the\n  cited sentences.\nNever use outside software engineering knowledge for the correct answer. The server\nwrites the claim, expected evidence and task from the chosen template.\nReturn JSON matching the supplied schema. When abstaining, set abstain true, reason_code\n"mention_only" and reason, set the other fields to null, and teaching_points to []."""
TEMPLATE_CHOICE = 'Choosing the template (the server checks it against the cited sentence):\n- T2 when the cited sentence states a purpose ("to ...", "so that ...", "aims to ...");\n- T3 when it states a property or an example;\n- T1 only when it has the form "X is ...", "X means ..." or "X is defined as ...".\nA purpose takes precedence: "X means to protect ..." is T2.\n'
assert SPEC_PROMPT_V3.count('\nFields:\n') == 1
SPEC_PROMPT = SPEC_PROMPT_V3.replace('\nFields:\n', '\n' + TEMPLATE_CHOICE + '\nFields:\n')
SPEC_SCHEMA = {'type': 'json_schema', 'json_schema': {'name': 'assessment_task_model', 'strict': True, 'schema': _closed({'abstain': {'type': 'boolean'}, 'reason_code': {'type': ['string', 'null'], 'enum': [*ABSTAIN_REASONS_V3, None]}, 'reason': {'type': ['string', 'null']}, 'template_id': {'type': ['string', 'null'], 'enum': [*TASK_MODELS, None]}, 'claim_support': {'type': ['array', 'null'], 'items': _TEXT}, 'contrast_concept': {'type': ['string', 'null']}, 'distractor_targets': {'type': ['array', 'null'], 'items': _TEXT}, 'teaching_points': _IDS})}}
ECD_PROMPT_V2 = 'Author ONE knowledge-level single-best-answer multiple-choice software\nengineering TEST item for the assessment claim supplied, using only the numbered SWEBOK\nevidence sentences supplied. It is a short knowledge check (revised Bloom: Remember or\nUnderstand).\n- The stem is one direct question about the concept, for example "Which statement\n  defines coupling?" or "What is the main purpose of defensive programming?". No\n  scenario, case, code, assumptions, or lettered or numbered list.\n- Exactly four options and exactly one correct option. The options are parallel: the\n  same grammatical form, similar length, and the same capitalisation and end\n  punctuation. Never a bare label such as "A" or "Option B". Do not use\n  all/none/both of the above.\n- The correct option states, in plain words, what the support sentence says. Each\n  incorrect option reflects one of the distractor targets and is contradicted or\n  unsupported by the evidence. Do not test what "Does not establish" lists.\n- explanation: one or two sentences in your own words on why the correct option follows\n  from the support sentence. Never refer to an option by letter or position: the\n  server shuffles the options.\nReturn JSON:\n{"question":"...", "options":["...","...","...","..."],\n "correct_index":0, "explanation":"...", "support_ref":0}.\nsupport_ref is the zero-based number of the single evidence sentence that best\nsubstantiates the correct option, and must be one of the listed support sentences. Do\nnot copy or paraphrase a quotation; the server attaches the exact sentence. This is a\nseparate test bank, never a formative item.'
_KEY_RULE_V2 = '- The correct option states, in plain words, what the support sentence says. Each\n  incorrect option reflects one of the distractor targets and is contradicted or\n  unsupported by the evidence. Do not test what "Does not establish" lists.'
_KEY_RULE = '- The correct option restates what the support sentence says in your own words:\n  paraphrase it and never copy six or more consecutive words from the evidence. Each\n  incorrect option reflects one of the distractor targets and is contradicted or\n  unsupported by the evidence. Do not test what "Does not establish" lists.\n- Match the options in length and style: the correct option must not be longer, more\n  detailed or more formal than the others.'
_QUOTE_V2 = 'Do\nnot copy or paraphrase a quotation; the server attaches the exact sentence.'
_QUOTE = 'Do\nnot add a quotation field; the server attaches the exact support sentence.'
assert ECD_PROMPT_V2.count(_KEY_RULE_V2) == 1 and ECD_PROMPT_V2.count(_QUOTE_V2) == 1
ECD_PROMPT_V3 = ECD_PROMPT_V2.replace(_KEY_RULE_V2, _KEY_RULE).replace(_QUOTE_V2, _QUOTE)
_DISTRACTOR_RULE = '\n- Each incorrect option is a plausible confusion (a related concept\'s meaning, a\n  too-broad or too-narrow statement, a common misconception), never an absolute or a\n  negation such as "X is unrelated to ...", "X never ...", "X does not ...", "only ..."\n  or "solely ...".'
assert ECD_PROMPT_V3.count('detailed or more formal than the others.') == 1
ECD_PROMPT = ECD_PROMPT_V3.replace('detailed or more formal than the others.', 'detailed or more formal than the others.' + _DISTRACTOR_RULE)
SPEC_CALL = ProviderCall('spec', 'openai', MODEL, 'OPENAI_API_KEY', None, SPEC_PROMPT, SPEC_PROMPT_VERSION, SPEC_VALIDATOR_VERSION, 'Assessment', 'ecd_derivation', 0.2, SPEC_SCHEMA)
ECD_ITEM_CALL = ProviderCall('item', 'openai', MODEL, 'OPENAI_API_KEY', None, ECD_PROMPT, ECD_PROMPT_VERSION, ECD_VALIDATOR_VERSION, 'Assessment', 'ecd_research_mcq', 0.2)
SPEC_MODES = ('legacy', 'research', 'ecd')

def spec_mode():
    """``MCQ_SPEC_MODE``: ``legacy`` (default) and ``research`` leave Quiz Me
    exactly as it is. ``ecd`` would serve ECD items to students and needs a
    separate release approval, so it fails closed instead of guessing."""
    mode = os.environ.get('MCQ_SPEC_MODE', '').strip().lower() or 'legacy'
    if mode not in SPEC_MODES:
        raise ValueError(f"Unknown MCQ_SPEC_MODE {mode!r}; expected one of {', '.join(SPEC_MODES)}")
    if mode == 'ecd':
        raise ValueError('MCQ_SPEC_MODE=ecd needs a separate release approval and is not enabled')
    return mode

def spec_citations(spec):
    """Evidence sentences of a specification in the citation shape the Author uses."""
    return [{'node_id': spec['concept_id'], 'sentence_id': s['id'], 'page': s['pdf_page_start'], 'page_end': s['pdf_page_end'], 'section': s['section'], 'source_chunk_id': s['source_chunk_id'], 'source_text_span': s['text']} for s in spec['sentences']]

def render_stem(stem, assumptions):
    """Server-side assumption block, so the learner always sees every assumption verbatim."""
    if not assumptions:
        return stem
    lines = '\n'.join((f'A{i}. {a.strip()}' for i, a in enumerate(assumptions, 1)))
    return f'Scenario assumptions:\n{lines}\n\n{stem.strip()}'

def _require_validated_spec(spec, citations):
    """Defence in depth: the offline pipeline validates first; this refuses any
    specification that does not carry a validated status and an intact bundle."""
    if not isinstance(spec, dict) or spec.get('status') not in APPROVED_SPEC_STATUSES:
        raise ValueError('Specification has not passed validation; no item is authored')
    if audit_hash(spec.get('sentences')) != spec.get('bundle_sha256'):
        raise ValueError('Specification evidence does not match its bundle hash')
    if citations != spec_citations(spec):
        raise ValueError("Item evidence must be the specification's own evidence sentences")

def _evidence_lines(citations):
    return '\n'.join((f'''[{i}] {c['sentence_id']} (p.{c['page']}; {c['section']}) "{c['source_text_span']}"''' for i, c in enumerate(citations)))

def _ecd_item_message(concept_name, spec, citations):
    task, expected = (spec['task'], spec['expected_evidence'])
    assumptions = '\n'.join((f'A{i}. {a}' for i, a in enumerate(task['assumptions'], 1))) or '(none)'
    targets = '\n'.join((f'- {d}' for d in task['distractor_targets']))
    support = ', '.join(dict.fromkeys(spec['claim_support'] + expected['support']))
    return f"Concept: {concept_name}\nAssessment claim: {spec['claim']}\nCorrect response shows: {expected['correct_response_shows']}\nDoes not establish: {expected['does_not_establish']}\nGiven information: {task['given_information']}\nScenario assumptions (shown by the server):\n{assumptions}\nNumber of options: {task['option_count']}\nDistractor targets:\n{targets}\nSupport sentences: {support}\nEvidence:\n{_evidence_lines(citations)}"
_ALL_OF_THE_ABOVE = re.compile('\\b(?:all|none|both)\\s+of\\s+the\\s+above\\b', re.IGNORECASE)

def validate_ecd_mcq(item, citations, spec):
    """Structural checks for an ECD item, then the server attaches evidence and
    assumptions. Not a semantic judgment: the Item Judge reviews meaning."""
    if not isinstance(item, dict) or item.get('support_ref') is None:
        raise ValueError('ECD item must cite one evidence sentence by support_ref')
    base = validate_mcq(item, citations)
    expected = spec['task']['option_count']
    if len(base['options']) != expected:
        raise ValueError(f'ECD item needs exactly {expected} options')
    allowed = set(spec['claim_support']) | set(spec['expected_evidence']['support'])
    if citations[base['support_ref']]['sentence_id'] not in allowed:
        raise ValueError("ECD item support is not one of the specification's support sentences")
    if any((_ALL_OF_THE_ABOVE.search(o) for o in base['options'])):
        raise ValueError('ECD item uses an all/none/both-of-the-above option')
    return {**base, 'question': render_stem(base['question'], spec['task']['assumptions'])}

def _spec_shape_v2(parsed):
    """Only the shape the specification stage itself needs; the G1 validator
    checks the specification after the server assembles it."""
    if not isinstance(parsed, dict) or not isinstance(parsed.get('abstain'), bool):
        raise ValueError('Specification output must say whether it abstains')
    if parsed['abstain']:
        if parsed.get('reason_code') not in ABSTAIN_REASONS or not isinstance(parsed.get('reason'), str) or (not parsed['reason'].strip()):
            raise ValueError('An abstention needs a known reason_code and a reason')
        return ({'abstain': True, 'reason_code': parsed['reason_code'], 'reason': parsed['reason'].strip()}, 'abstention')
    points = parsed.get('teaching_points')
    if not isinstance(points, list) or not points or any((not isinstance(t, str) or not t.strip() for t in points)):
        raise ValueError('A specification needs teaching_points as a non-empty list of strings')
    return (parsed, 'none')

def _spec_shape(parsed):
    """v3 shape: an abstention with its reason, or a template choice with cited
    sentences, 2-3 distractor targets and a non-empty teaching_points list. The
    server then builds the spec from the template and G1 checks it."""
    if not isinstance(parsed, dict) or not isinstance(parsed.get('abstain'), bool):
        raise ValueError('Specification output must say whether it abstains')
    if parsed['abstain']:
        if parsed.get('reason_code') not in ABSTAIN_REASONS_V3 or not isinstance(parsed.get('reason'), str) or (not parsed['reason'].strip()):
            raise ValueError('An abstention needs a known reason_code and a reason')
        return ({'abstain': True, 'reason_code': parsed['reason_code'], 'reason': parsed['reason'].strip()}, 'abstention')
    if parsed.get('template_id') not in TASK_MODELS:
        raise ValueError('A specification must choose template T1, T2, T3 or T4')
    support = parsed.get('claim_support')
    if not isinstance(support, list) or not support or any((not isinstance(s, str) for s in support)):
        raise ValueError('A specification must cite at least one evidence sentence')
    targets = parsed.get('distractor_targets')
    if not isinstance(targets, list) or not 2 <= len(targets) <= 3 or any((not isinstance(d, str) or not d.strip() for d in targets)):
        raise ValueError('A specification needs 2-3 distractor targets')
    contrast = parsed.get('contrast_concept')
    if (parsed['template_id'] == 'T4') != (isinstance(contrast, str) and bool(contrast.strip())):
        raise ValueError('contrast_concept is required for T4 and only for T4')
    points = parsed.get('teaching_points')
    if not isinstance(points, list) or not points or any((not isinstance(t, str) or not t.strip() for t in points)):
        raise ValueError('A specification needs teaching_points as a non-empty list of strings')
    return ({'abstain': False, 'template_id': parsed['template_id'], 'claim_support': support, 'contrast_concept': contrast.strip() if parsed['template_id'] == 'T4' else None, 'distractor_targets': [d.strip() for d in targets], 'teaching_points': [t.strip() for t in points]}, 'none')

def _knowledge_item_message(concept_name, spec, citations):
    expected = spec['expected_evidence']
    targets = '\n'.join((f'- {d}' for d in spec['task']['distractor_targets']))
    return f"Concept: {concept_name}\nTask model: {spec['task_model']} {TASK_MODELS[spec['task_model']][0]}\nAssessment claim: {spec['claim']}\nCorrect response shows: {expected['correct_response_shows']}\nDoes not establish: {expected['does_not_establish']}\nNumber of options: 4\nDistractor targets:\n{targets}\nSupport sentences: {', '.join(dict.fromkeys(spec['claim_support'] + expected['support']))}\nEvidence:\n{_evidence_lines(citations)}"
_AOTA_V2 = re.compile('\\b(?:all|none|both|neither)\\s+of\\s+(?:the\\s+)?(?:above|these|them|the\\s+options)\\b|\\bboth\\s+[a-d]\\s+and\\s+[a-d]\\b', re.IGNORECASE)
_LABEL_ONLY = re.compile('^\\s*\\(?(?:option|choice|answer)?\\s*\\(?[a-d1-4]\\s*[).:]?\\s*$', re.IGNORECASE)
_LETTERED_LIST = re.compile('(?:^|\\s)\\(\\s*(?:[a-d]|[ivx]{1,3}|[1-4])\\s*\\)\\s|(?:^|\\n)\\s*(?:[a-d]|[1-4]|i{1,3}|iv)[.)]\\s', re.IGNORECASE)
_SCENARIO = re.compile('\\bscenario\\b|\\bassume\\b|\\bsuppose\\b|\\bimagine\\b|\\bconsider\\s+(?:a|an|the|this)\\b|\\bgiven\\s+(?:a|an|the|this|these|that)\\b|\\bin\\s+(?:a|this)\\s+(?:project|team|company|system|situation|case)\\b|\\b(?:module|function|class|routine|program)\\s+(?-i:[A-Z])\\b|[{};]|==|\\bif\\s*\\(|\\breturn\\b|\\b[a-z]\\s*=\\s*\\S|(?:^|\\n)\\s*A\\d+\\.', re.IGNORECASE)
_OPTION_REFERENCE = re.compile('\\b(?:option|choice)\\s+[A-Da-d1-4]\\b|\\(\\s*[A-Da-d]\\s*\\)|\\b(?:first|second|third|fourth|last)\\s+(?:option|choice|answer)\\b', re.IGNORECASE)
_SCHEMA_TEXT = ('why the correct option follows',)
MAX_STEM_WORDS = 40

def _unescape(value):
    return value.replace('\\n', '\n') if isinstance(value, str) else value

def scenario_text(stem):
    """The D4 'stem only' check, shared with the post-run audit."""
    return bool(_SCENARIO.search(stem)) or '\n' in stem.strip() or len(stem.split()) > MAX_STEM_WORDS
VERBATIM_RUN = 6

def _words(text):
    return re.findall('[a-z0-9]+', _comparable_text(text))

def longest_shared_run(a, b):
    """Length of the longest run of consecutive words that two texts share."""
    x, y = (_words(a), _words(b))
    best, row = (0, [0] * (len(y) + 1))
    for i in range(1, len(x) + 1):
        prev, row = (row, [0] * (len(y) + 1))
        for j in range(1, len(y) + 1):
            if x[i - 1] == y[j - 1]:
                row[j] = prev[j - 1] + 1
                best = max(best, row[j])
    return best

def verbatim_key(options, correct_index, cited_texts, n=VERBATIM_RUN):
    """The verbatim-key cue: the key shares an n+ word run with a cited sentence
    and no distractor does. Also used by the post-run audit."""
    run = lambda option: max((longest_shared_run(option, c) for c in cited_texts), default=0)
    return run(options[correct_index]) >= n and all((run(o) < n for i, o in enumerate(options) if i != correct_index))

def option_order(trace_id, n=4):
    """Deterministic option order from the trace id: shuffled position -> original index."""
    order = list(range(n))
    random.Random(int(hashlib.sha256(trace_id.encode()).hexdigest()[:16], 16)).shuffle(order)
    return order

def validate_knowledge_mcq(item, citations, spec, trace_id):
    """Structural D4 checks for a knowledge-level item, then the server attaches the
    evidence quote and shuffles the options (seed from the trace id) before any
    judge call. Not a semantic judgment: the Item Judge reviews meaning."""
    if not isinstance(item, dict) or item.get('support_ref') is None:
        raise ValueError('ECD item must cite one evidence sentence by support_ref')
    item = {**item, **{k: _unescape(item.get(k)) for k in ('question', 'explanation')}, 'options': [_unescape(o) for o in item['options']] if isinstance(item.get('options'), list) else item.get('options')}
    base = validate_mcq(item, citations)
    stem, options, explanation = (base['question'].strip(), [o.strip() for o in base['options']], base['explanation'].strip())
    if len(options) != 4:
        raise ValueError('A knowledge-level item needs exactly 4 options')
    allowed = set(spec['claim_support']) | set(spec['expected_evidence']['support'])
    if citations[base['support_ref']]['sentence_id'] not in allowed:
        raise ValueError("ECD item support is not one of the specification's support sentences")
    if scenario_text(stem):
        raise ValueError('A knowledge-level stem is one direct question: no scenario, code, assumptions or extra lines')
    if _LETTERED_LIST.search(stem):
        raise ValueError('The stem must not contain a lettered or numbered list')
    if any((_LABEL_ONLY.match(o) for o in options)):
        raise ValueError('An option must not be a bare label')
    if any((_AOTA_V2.search(o) for o in options)):
        raise ValueError('ECD item uses an all/none/both-of-the-above option')
    if any(('\n' in o for o in options)):
        raise ValueError('An option must be a single line')
    words = [len(o.split()) for o in options]
    key_words, others = (words[base['correct_index']], [w for i, w in enumerate(words) if i != base['correct_index']])
    if max(words) > 2 * min(words) + 3:
        raise ValueError('Options must be of similar length')
    if key_words >= 1.5 * max(others) and key_words - max(others) >= 4:
        raise ValueError('The keyed option is conspicuously longer than the others')
    if len({o.endswith('.') for o in options}) > 1 or len({o[0].isupper() for o in options if o[0].isalpha()}) > 1:
        raise ValueError('Options must share capitalisation and end punctuation')
    folded = _comparable_text(explanation)
    if folded in ('', '...', '…') or any((folded.startswith(s) for s in _SCHEMA_TEXT)):
        raise ValueError('The explanation repeats the output template instead of explaining')
    if _OPTION_REFERENCE.search(explanation):
        raise ValueError('The explanation must not refer to options by letter or position (options are shuffled)')
    cited = [c['source_text_span'] for c in citations if c['sentence_id'] in allowed]
    if verbatim_key(options, base['correct_index'], cited):
        sid = citations[base['support_ref']]['sentence_id']
        raise ValueError(f"The keyed option copies {VERBATIM_RUN} or more consecutive words from the cited sentence while no distractor does (verbatim cue): paraphrase the key using the SAME cited sentence ({sid}, support_ref {base['support_ref']}); do not switch to other evidence")
    order = option_order(trace_id, len(options))
    return {**base, 'question': stem, 'options': [options[i] for i in order], 'correct_index': order.index(base['correct_index']), 'explanation': explanation, 'option_order': order}

def derive_spec(concept_name, concept_terms, citations, feedback=None, call=None, stating=None):
    """One traced specification call. Returns the model's candidate (or its
    abstention); the caller assembles and validates it before any item call.
    ``call`` defaults to the current (v3) call; ``SPEC_CALL_V2`` reproduces G6-v2.
    ``stating`` (v3): IDs the server's evidence-role check found stating something about X."""
    call = call or SPEC_CALL
    trace = _active_trace.get()
    if trace is None:
        raise RuntimeError('Specification derivation runs inside an ECD generation trace')

    def message():
        aliases = [t for t in concept_terms if t != concept_name]
        text = f'Concept: {concept_name}' + (f" (also: {', '.join(aliases)})" if aliases else '') + '\nEvidence sentences (located automatically; they may be insufficient):\n' + '\n'.join((f'''{c['sentence_id']} (p.{c['page']}; {c['section']}) "{c['source_text_span']}"''' for c in citations))
        if stating:
            text += '\nServer check: the concept is the subject of, or is named as, the description in ' + ', '.join(stating) + '.'
        if feedback:
            text += '\nA previous specification was rejected by the deterministic validator:\n' + '\n'.join((f'- {f}' for f in feedback))
            text += '\nWrite a corrected specification, or abstain.'
        return text
    shape = _spec_shape if call is SPEC_CALL else _spec_shape_v2
    return _attempt(trace, call, concept_name, citations, message, shape, precheck=lambda: _require_evidence(citations), attempt_kind='repair' if feedback else None)
