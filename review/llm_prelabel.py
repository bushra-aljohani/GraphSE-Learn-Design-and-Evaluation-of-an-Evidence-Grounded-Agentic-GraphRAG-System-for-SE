"""
PHASE 4c - LLM pre-labeling. Suggests a verdict for each review-queue item
so a human reviewer sees a starting point, never a decision. Uses DeepSeek
(JUDGE_MODEL) - same model family this project already uses as the
fact-checking judge (ingestion/judge_pass.py), for the same reason: a
different model family than the OpenAI extractor that originally proposed
these items, so the suggestion isn't just the same model re-approving its
own work.

Suggestions are written to data/review_suggestions.jsonl (one row per
item_id) by scripts/prelabel_review_queue.py and READ (never generated
live) by the review API - see that script's docstring for why pre-labeling
is a separate, idempotent, run-once-ahead-of-time step rather than an
API-request-time call.

Both functions return {"suggested_verdict": "accept"|"reject",
"confidence": 0.0-1.0, "rationale": "..."} - a SUGGESTION dict, never
applied to anything by this module. Nothing here writes to Neo4j,
validation_queue.jsonl, or review_results.jsonl.
"""
from __future__ import annotations
import json
import os
from eval.cost_ledger import log_run
MODEL = os.environ.get('JUDGE_MODEL', 'deepseek-chat')
VERIFY_PROMPT = 'You are pre-labeling an item in an expert-review queue for a\nSoftware Engineering knowledge graph. You are NOT making the final decision -\na human reviewer will. Your job is to give them a starting suggestion.\n\nCLAIM: "{from_name}" {relation_type} "{to_name}"\n\nSPAN (verbatim, from SWEBOK v4, page {page}):\n"""{span}"""\n\nDoes this span truly and directly support the claim as stated? Judge only\nfrom the span text given, not outside knowledge.\n\nRespond with ONLY a JSON object, no other text:\n{{"suggested_verdict": "accept" or "reject", "confidence": 0.0-1.0, "rationale": "one short sentence"}}'
JUDGE_PROMPT = 'You are pre-labeling an item in an expert-review queue for a\nSoftware Engineering knowledge graph. You are NOT making the final decision -\na human reviewer will. Your job is to give them a starting suggestion.\n\nCLAIM: "{from_name}" {relation_type} "{to_name}" (proposed relationship,\nnot from verbatim SWEBOK text - no span exists for this one).\n\nThe proposing model\'s own rationale: "{rationale}"\n\nContext - each concept\'s own SWEBOK definition, for grounding:\n[{from_name}] (p.{from_page}): "{from_def}"\n[{to_name}] (p.{to_page}): "{to_def}"\n\nUsing ONLY the definitions and rationale given, does this {relation_type}\nclaim plausibly hold? Judge conservatively - if the definitions don\'t\nclearly support it, suggest reject.\n\nRespond with ONLY a JSON object, no other text:\n{{"suggested_verdict": "accept" or "reject", "confidence": 0.0-1.0, "rationale": "one short sentence"}}'

def _call(prompt: str, ref_id: str, step: str) -> dict:
    from openai import OpenAI
    client = OpenAI(api_key=os.environ['DEEPSEEK_API_KEY'], base_url='https://api.deepseek.com')
    resp = client.chat.completions.create(model=MODEL, messages=[{'role': 'user', 'content': prompt}], response_format={'type': 'json_object'})
    raw = resp.choices[0].message.content
    try:
        parsed = json.loads(raw)
        assert parsed.get('suggested_verdict') in ('accept', 'reject')
        parsed['confidence'] = float(parsed.get('confidence', 0.5))
    except Exception:
        parsed = {'suggested_verdict': 'reject', 'confidence': 0.0, 'rationale': f'unparseable response, defaulted to reject: {raw[:200]!r}'}
    log_run(category='Review', provider='deepseek', model=MODEL, step=step, ref_id=ref_id, input_tokens=resp.usage.prompt_tokens, output_tokens=resp.usage.completion_tokens, notes=parsed.get('rationale', ''))
    return {'suggested_verdict': parsed['suggested_verdict'], 'confidence': parsed['confidence'], 'rationale': parsed.get('rationale', '')}

def prelabel_verify_item(item: dict, from_name: str, to_name: str) -> dict:
    prompt = VERIFY_PROMPT.format(from_name=from_name, relation_type=item['type'], to_name=to_name, page=item.get('page'), span=item.get('source_text_span', ''))
    return _call(prompt, item['item_id'], 'prelabel_verify')

def prelabel_judge_item(item: dict, from_name: str, to_name: str, from_def: dict, to_def: dict) -> dict:
    prompt = JUDGE_PROMPT.format(from_name=from_name, relation_type=item['type'], to_name=to_name, rationale=item.get('rationale', ''), from_page=from_def.get('page', '?'), from_def=from_def.get('span', '(no definition on file)'), to_page=to_def.get('page', '?'), to_def=to_def.get('span', '(no definition on file)'))
    return _call(prompt, item['item_id'], 'prelabel_judge')
