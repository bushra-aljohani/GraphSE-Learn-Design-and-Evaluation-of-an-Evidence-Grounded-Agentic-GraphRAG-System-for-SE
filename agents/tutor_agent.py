"""
TutorAgent (OpenAI) - produces ONE micro-lesson for ONE concept, using ONLY
the SWEBOK excerpts retrieval/engine.py already found for it (no outside
knowledge). Scaffolds to the student's current mastery: low mastery gets a
worked example at a gentler pace, high mastery gets a contrast/transfer
prompt instead of re-explaining the basics.

GUARDRAIL: the model must say which of the numbered excerpts it actually
used (citation_refs). If it claims none, that's a flag - either it invented
something, or the excerpts genuinely didn't support a lesson, and either way
the output is marked grounded=False rather than presented as if it were
fine. One retry with a stricter reminder before giving up and flagging it.
"""
from __future__ import annotations
import json
import os
import time
from eval.cost_ledger import log_run
MODEL = os.environ.get('EXTRACTOR_MODEL', 'gpt-4o-2024-08-06')
LESSON_TEMPERATURE = 0.2
SYSTEM_PROMPT = 'You are a Software Engineering tutor teaching from SWEBOK v4.\n\nSTRICT RULE: use ONLY the numbered excerpts given to you. Do not add any\nfact, example, or claim that isn\'t directly supported by them. If the\nexcerpts are too thin to teach from, say so plainly in the explanation\nrather than filling the gap with outside knowledge.\n\nRespond with ONLY a JSON object, no other text, in exactly this shape:\n{"format": "explanation", "explanation": "...", "example": "...", "citation_refs": [0, 1]}\n\ncitation_refs must list the index (0-based) of every excerpt you actually\ndrew on. Never leave it empty if you used the excerpts to write anything -\nand never write anything you can\'t point to an excerpt for.'

def _build_excerpts_block(citations: list[dict]) -> str:
    lines = []
    for i, c in enumerate(citations):
        lines.append(f'''[{i}] (p.{c['page']}) "{c['source_text_span']}"''')
    return '\n'.join(lines)

def _call(concept_name: str, citations: list[dict], mastery: float, student_id: str, strict_reminder: bool=False) -> tuple[dict, int, int]:
    from openai import OpenAI
    client = OpenAI(api_key=os.environ['OPENAI_API_KEY'])
    scaffold = "The student's current mastery of this concept is LOW - give a worked example and a gentler, step-by-step pace." if mastery < 0.5 else "The student's current mastery of this concept is HIGH - skip the basics, give a contrast with a related idea or a transfer example to a new situation instead."
    reminder = '\nREMINDER: citation_refs must NOT be empty - list every excerpt index you used.' if strict_reminder else ''
    user_prompt = f'Concept: {concept_name}\nStudent mastery estimate: {mastery:.2f}\n{scaffold}\n\nExcerpts:\n{_build_excerpts_block(citations)}{reminder}'
    resp = client.chat.completions.create(model=MODEL, messages=[{'role': 'system', 'content': SYSTEM_PROMPT}, {'role': 'user', 'content': user_prompt}], response_format={'type': 'json_object'}, temperature=LESSON_TEMPERATURE)
    raw = resp.choices[0].message.content
    try:
        parsed = json.loads(raw)
        assert isinstance(parsed.get('explanation'), str)
        parsed.setdefault('format', 'explanation')
        parsed.setdefault('citation_refs', [])
    except Exception:
        parsed = {'format': 'explanation', 'explanation': '', 'example': '', 'citation_refs': [], '_parse_error': raw[:200]}
    return (parsed, resp.usage.prompt_tokens, resp.usage.completion_tokens)

def valid_refs(refs, citations: list[dict]) -> list[int]:
    """The cited indices that point at a supplied excerpt (ints in range, no bools, no repeats)."""
    out = []
    for i in refs if isinstance(refs, list) else []:
        if type(i) is int and 0 <= i < len(citations) and (i not in out):
            out.append(i)
    return out

def generate_lesson(student_id: str, concept_id: str, concept_name: str, citations: list[dict], mastery: float) -> dict:
    if not citations:
        return {'format': 'explanation', 'explanation': f'No SWEBOK excerpts are available for {concept_name!r} yet - cannot teach it grounded.', 'example': '', 'citation_refs': [], 'grounded': False}
    t0 = time.time()
    lesson, in_tok, out_tok = _call(concept_name, citations, mastery, student_id)
    total_in, total_out = (in_tok, out_tok)
    if not valid_refs(lesson['citation_refs'], citations):
        lesson, in_tok2, out_tok2 = _call(concept_name, citations, mastery, student_id, strict_reminder=True)
        total_in += in_tok2
        total_out += out_tok2
    latency_ms = round((time.time() - t0) * 1000, 1)
    refs = valid_refs(lesson['citation_refs'], citations)
    log_run(category='Tutoring', provider='openai', model=MODEL, step='tutor_agent', ref_id=f'{student_id}::{concept_id}', input_tokens=total_in, output_tokens=total_out, notes=f'grounded={bool(refs)}', latency_ms=latency_ms, error='unparseable_json' if lesson.get('_parse_error') else None, request={'student_id': student_id, 'concept_id': concept_id, 'concept_name': concept_name, 'mastery': mastery, 'citations': citations}, response=lesson)
    lesson['citation_refs'] = refs
    lesson['grounded'] = bool(refs)
    lesson['citations_used'] = [citations[i] for i in refs]
    lesson['temperature'] = LESSON_TEMPERATURE
    return lesson
FOLLOWUP_SYSTEM_PROMPT = 'You are answering a Software Engineering student\'s\nfollow-up question about ONE concept they just studied, using ONLY the\nnumbered SWEBOK excerpts given - the SAME excerpts already used to teach\nthem. Do not use any outside knowledge, and do not answer questions about\nany other concept.\n\nIf the excerpts do not contain enough information to answer the question,\nset in_scope to false, say so plainly in the answer, and suggest the\nstudent continue - do not guess or fill the gap with outside knowledge.\n\nRespond with ONLY a JSON object, no other text, in exactly this shape:\n{"answer": "...", "in_scope": true, "citation_refs": [0, 1]}\n\ncitation_refs must list the index (0-based) of every excerpt the answer\nactually drew on, and must be empty whenever in_scope is false.'

def _build_followup_prompt(concept_name: str, citations: list[dict], question: str) -> str:
    return f"Concept: {concept_name}\n\nExcerpts:\n{_build_excerpts_block(citations)}\n\nStudent's question: {question}"

def answer_followup(student_id: str, concept_id: str, concept_name: str, citations: list[dict], question: str) -> dict:
    """Grounded one-off Q&A about the CURRENT concept, using the exact
    citations already retrieved for its lesson (no new retrieval call - the
    student is asking about what they just read, not opening a new topic)."""
    if not citations:
        return {'answer': "I don't have any SWEBOK excerpts for this concept to answer from yet.", 'in_scope': False, 'citation_refs': [], 'citations_used': []}
    from openai import OpenAI
    client = OpenAI(api_key=os.environ['OPENAI_API_KEY'])
    t0 = time.time()
    resp = client.chat.completions.create(model=MODEL, messages=[{'role': 'system', 'content': FOLLOWUP_SYSTEM_PROMPT}, {'role': 'user', 'content': _build_followup_prompt(concept_name, citations, question)}], response_format={'type': 'json_object'}, temperature=LESSON_TEMPERATURE)
    latency_ms = round((time.time() - t0) * 1000, 1)
    raw = resp.choices[0].message.content
    try:
        parsed = json.loads(raw)
        assert isinstance(parsed.get('answer'), str)
        parsed.setdefault('in_scope', bool(parsed.get('citation_refs')))
        parsed.setdefault('citation_refs', [])
    except Exception:
        parsed = {'answer': "Sorry, I couldn't process that question - please try rephrasing it.", 'in_scope': False, 'citation_refs': [], '_parse_error': raw[:200]}
    log_run(category='Tutoring', provider='openai', model=MODEL, step='tutor_agent_followup', ref_id=f'{student_id}::{concept_id}', input_tokens=resp.usage.prompt_tokens, output_tokens=resp.usage.completion_tokens, notes=f"in_scope={bool(parsed.get('in_scope'))}", latency_ms=latency_ms, error='unparseable_json' if parsed.get('_parse_error') else None, request={'student_id': student_id, 'concept_id': concept_id, 'concept_name': concept_name, 'question': question, 'citations': citations}, response=parsed)
    parsed['citation_refs'] = valid_refs(parsed['citation_refs'], citations)
    parsed['citations_used'] = [citations[i] for i in parsed['citation_refs']]
    parsed['temperature'] = LESSON_TEMPERATURE
    return parsed
