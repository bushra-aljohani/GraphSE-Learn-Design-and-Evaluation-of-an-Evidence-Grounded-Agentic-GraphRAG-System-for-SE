"""
AssessmentAgent (OpenAI, same model as TutorAgent - "1 model" per the Phase
4 spec) - generates ONE check question for a concept and grades a student's
answer to it, grounded in the same SWEBOK excerpts. Its correct/incorrect
verdict is what feeds learner_model.bkt.update().

DESIGN INVARIANT: questions generated here are formative/teaching-loop
questions only (tagged source="generated_formative" in the returned dict).
A held-out summative test-item bank (used for the assessments table's
pre/post/delayed kind) does not exist yet in this phase - when it's built,
it MUST be disjoint from what this function generates, per the Phase 4
spec ("question bank used for TEACHING must be disjoint from any test-item
set"). Documented here so that invariant isn't lost when that bank lands.
"""
from __future__ import annotations
import json
import os
import time
from eval.cost_ledger import log_run
MODEL = os.environ.get('EXTRACTOR_MODEL', 'gpt-4o-2024-08-06')
QUESTION_SYSTEM_PROMPT = 'You write ONE short check-question for a Software\nEngineering student, testing understanding of ONE concept, grounded ONLY in\nthe numbered SWEBOK excerpts given. Do not test any fact the excerpts don\'t\nsupport.\n\nRespond with ONLY a JSON object, no other text:\n{"question": "...", "expected_answer_key_points": ["...", "..."]}'
GRADE_SYSTEM_PROMPT = 'You are grading a Software Engineering student\'s answer\nto a check-question, using ONLY the numbered SWEBOK excerpts as ground\ntruth - not outside knowledge.\n\nGrade on a 3-way scale:\n- "correct": fully answers the question, grounded in the excerpts.\n- "partial": gets some of it right but is incomplete or imprecise.\n- "incorrect": wrong, off-topic, or not grounded in the excerpts.\n\nRespond with ONLY a JSON object, no other text:\n{"label": "correct" or "partial" or "incorrect", "why": "one short sentence"}'

def _excerpts_block(citations: list[dict]) -> str:
    return '\n'.join((f'''[{i}] (p.{c['page']}) "{c['source_text_span']}"''' for i, c in enumerate(citations)))

def generate_question(student_id: str, concept_id: str, concept_name: str, citations: list[dict], _retry: int=0) -> dict:
    from openai import OpenAI
    client = OpenAI(api_key=os.environ['OPENAI_API_KEY'])
    user_prompt = f'Concept: {concept_name}\n\nExcerpts:\n{_excerpts_block(citations)}'
    t0 = time.time()
    resp = client.chat.completions.create(model=MODEL, messages=[{'role': 'system', 'content': QUESTION_SYSTEM_PROMPT}, {'role': 'user', 'content': user_prompt}], response_format={'type': 'json_object'})
    latency_ms = round((time.time() - t0) * 1000, 1)
    raw = resp.choices[0].message.content
    try:
        parsed = json.loads(raw)
        assert isinstance(parsed.get('question'), str)
    except Exception:
        parsed = {'question': f'Explain {concept_name} in your own words.', 'expected_answer_key_points': [], '_parse_error': raw[:200]}
    log_run(category='Tutoring', provider='openai', model=MODEL, step='assessment_agent_question', ref_id=f'{student_id}::{concept_id}', input_tokens=resp.usage.prompt_tokens, output_tokens=resp.usage.completion_tokens, latency_ms=latency_ms, error='unparseable_json' if parsed.get('_parse_error') else None, request={'student_id': student_id, 'concept_id': concept_id, 'concept_name': concept_name, 'citations': citations}, response=parsed)
    parsed['source'] = 'generated_formative'
    from learner_model.db import get_db
    from learner_model.question_registry import reserve
    if not reserve(get_db(), parsed['question'], 'formative'):
        if _retry >= 2:
            raise ValueError('Formative question overlaps the reserved test bank; retry generation')
        return generate_question(student_id, concept_id, concept_name, citations, _retry + 1)
    return parsed

def grade_answer(student_id: str, concept_id: str, question: dict, student_answer: str, citations: list[dict]) -> dict:
    if not student_answer or not student_answer.strip():
        parsed = {'label': 'incorrect', 'why': 'No answer was given.', 'correct': False}
        log_run(category='Tutoring', provider='openai', model=MODEL, step='assessment_agent_grade', ref_id=f'{student_id}::{concept_id}', input_tokens=0, output_tokens=0, notes='blank answer - graded incorrect without an LLM call', latency_ms=0.0, error=None)
        return parsed
    from openai import OpenAI
    client = OpenAI(api_key=os.environ['OPENAI_API_KEY'])
    user_prompt = f"Question: {question['question']}\nExpected key points: {question.get('expected_answer_key_points', [])}\nStudent's answer: {student_answer!r}\n\nExcerpts:\n{_excerpts_block(citations)}"
    t0 = time.time()
    resp = client.chat.completions.create(model=MODEL, messages=[{'role': 'system', 'content': GRADE_SYSTEM_PROMPT}, {'role': 'user', 'content': user_prompt}], response_format={'type': 'json_object'})
    latency_ms = round((time.time() - t0) * 1000, 1)
    raw = resp.choices[0].message.content
    parse_error = False
    try:
        parsed = json.loads(raw)
        assert parsed.get('label') in ('correct', 'partial', 'incorrect')
    except Exception:
        parsed = {'label': 'incorrect', 'why': f'unparseable grading response, treated as incorrect: {raw[:200]!r}'}
        parse_error = True
    parsed['correct'] = parsed['label'] == 'correct'
    log_run(category='Tutoring', provider='openai', model=MODEL, step='assessment_agent_grade', ref_id=f'{student_id}::{concept_id}', input_tokens=resp.usage.prompt_tokens, output_tokens=resp.usage.completion_tokens, notes=parsed['why'], latency_ms=latency_ms, error='unparseable_json' if parse_error else None, request={'student_id': student_id, 'concept_id': concept_id, 'question': question, 'student_answer': student_answer, 'citations': citations}, response=parsed)
    return parsed
