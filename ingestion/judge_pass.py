"""
STEP 7 - Judge pass, on whatever survived STEP 5's deterministic gate and
STEP 6's canonicalization. The judge is DeepSeek (JUDGE_MODEL, .env, default
deepseek-chat) - a DIFFERENT model family than the OpenAI extractor, per the
Phase 2 plan's principle that the judge is a fact-checker, not a second
extractor. DeepSeek's API is OpenAI-compatible, so this reuses the `openai`
client pointed at DeepSeek's base_url.

For each canonical node (one call per provenance span - a node merged from
3 chunks gets 3 independent judge calls, since each span is an independent
factual claim) and each relation, the judge answers yes/no: does this exact
span truly support this item? Anything the judge says no to is dropped and
logged with its reason - it is not sent to STEP 8 routing at all.

NOT yet run in this repo (DEEPSEEK_API_KEY not set, and depends on
canonicalize.py's output) - this is a real, working script waiting on that
key, not a stub.

Writes:
    data/judge_passed.jsonl    - items the judge confirmed (unchanged + "_judge": "yes")
    data/judge_rejected.jsonl  - items the judge rejected, + "_judge_reason"

Usage:
    python ingestion/judge_pass.py
"""
import json
import os
import sys
from pathlib import Path
from dotenv import load_dotenv
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
load_dotenv(REPO_ROOT / '.env')
from eval.cost_ledger import log_run
CANONICAL_NODES = REPO_ROOT / 'data' / 'canonical_nodes.jsonl'
CANONICAL_RELATIONS = REPO_ROOT / 'data' / 'canonical_relations.jsonl'
OUT_PASSED = REPO_ROOT / 'data' / 'judge_passed.jsonl'
OUT_REJECTED = REPO_ROOT / 'data' / 'judge_rejected.jsonl'
PROMPT = 'You are fact-checking a claim extracted from a Software Engineering\ntextbook (SWEBOK v4). You are NOT extracting - only verifying.\n\nCLAIM: a "{item_type}" named "{name}" is supported by this exact span.\n\nSPAN (verbatim, from page {page}):\n"""{span}"""\n\nDoes the span truly and directly support the claim as stated (not just\nloosely related)? Answer strictly based on the span text given - do not use\noutside knowledge of the topic.\n\nRespond with ONLY a JSON object, no other text, in exactly this shape:\n{{"supported": true or false, "reason": "one short sentence"}}\n'

def judge_one(client, model, item_type, name, page, span):
    resp = client.chat.completions.create(model=model, messages=[{'role': 'user', 'content': PROMPT.format(item_type=item_type, name=name, page=page, span=span)}], response_format={'type': 'json_object'})
    raw = resp.choices[0].message.content
    try:
        verdict = json.loads(raw)
        assert isinstance(verdict.get('supported'), bool)
    except Exception:
        verdict = {'supported': False, 'reason': f'unparseable judge response, treated as rejected: {raw[:200]!r}'}
    return (verdict, resp.usage.prompt_tokens, resp.usage.completion_tokens)

def main():
    api_key = os.environ.get('DEEPSEEK_API_KEY', '').strip()
    if not api_key:
        raise SystemExit('DEEPSEEK_API_KEY is not set in .env - required for the judge pass.')
    if not CANONICAL_NODES.exists():
        raise SystemExit(f'{CANONICAL_NODES} does not exist - run ingestion/canonicalize.py first.')
    from openai import OpenAI
    client = OpenAI(api_key=api_key, base_url='https://api.deepseek.com')
    model = os.environ.get('JUDGE_MODEL', 'deepseek-chat')
    nodes = [json.loads(line) for line in CANONICAL_NODES.read_text(encoding='utf-8').splitlines()]
    relations = [json.loads(line) for line in CANONICAL_RELATIONS.read_text(encoding='utf-8').splitlines()] if CANONICAL_RELATIONS.exists() else []
    passed, rejected = ([], [])
    for node in nodes:
        kept_provenance = []
        for prov in node['provenance']:
            verdict, in_tok, out_tok = judge_one(client, model, node['type'], node['name'], prov['page'], prov['source_text_span'])
            log_run(category='KG Construction', provider='deepseek', model=model, step='judge', ref_id=f"{node['canonical_id']}::{prov['source_chunk_id']}", input_tokens=in_tok, output_tokens=out_tok, notes=verdict['reason'], response=verdict)
            if verdict['supported']:
                kept_provenance.append(prov)
            else:
                rejected.append({**node, 'provenance': [prov], '_judge_reason': verdict['reason']})
        if kept_provenance:
            passed.append({**node, 'provenance': kept_provenance, '_judge': 'yes'})
    for rel in relations:
        verdict, in_tok, out_tok = judge_one(client, model, rel['type'], f"{rel['from']} -> {rel['to']}", rel['page'], rel['source_text_span'])
        ref_id = f"{rel['from']}::{rel['type']}::{rel['to']}::{rel['source_chunk_id']}"
        log_run(category='KG Construction', provider='deepseek', model=model, step='judge', ref_id=ref_id, input_tokens=in_tok, output_tokens=out_tok, notes=verdict['reason'], response=verdict)
        if verdict['supported']:
            passed.append({**rel, '_judge': 'yes'})
        else:
            rejected.append({**rel, '_judge_reason': verdict['reason']})
    with OUT_PASSED.open('w', encoding='utf-8') as f:
        for r in passed:
            f.write(json.dumps(r) + '\n')
    with OUT_REJECTED.open('w', encoding='utf-8') as f:
        for r in rejected:
            f.write(json.dumps(r) + '\n')
    print(f'{len(nodes)} nodes + {len(relations)} relations judged -> {len(passed)} passed, {len(rejected)} rejected')
    print(f'Wrote {OUT_PASSED}')
    print(f'Wrote {OUT_REJECTED}')
if __name__ == '__main__':
    main()
