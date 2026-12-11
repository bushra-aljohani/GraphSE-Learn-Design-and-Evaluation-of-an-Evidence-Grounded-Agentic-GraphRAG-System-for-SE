"""
STEP 4 - Extraction. Feeds ONLY graph/se_kg_schema.json (cached once, not
per-request) plus each chunk's text to the extractor LLM (EXTRACTOR_MODEL,
.env, default OpenAI gpt-4o-2024-08-06 - see PROJECT_STATUS.md for why
OpenAI was chosen over DeepSeek: DeepSeek is the judge instead, a different
model family per the Phase 2 plan).

Uses OpenAI structured outputs (response_format=json_schema, strict) so the
model MUST return well-typed nodes/relations - it cannot free-text its way
around the schema. The schema's source_chunk_id enum is built per-request
from whichever chunk_ids are in that request, so every emitted item is
mechanically tied to a real chunk (STEP 5 then re-verifies the span itself
actually occurs in that chunk's text - this step only enforces shape).

Short chunks (<120 tokens) are batched together (several chunks in one
request, per PROJECT_STATUS.md STEP 3 note) up to BATCH_TOKEN_BUDGET, purely
as a cost optimization - each item's source_chunk_id still names its own
originating chunk, so node_id + source boundaries never blur across chunks.

NOT yet run in this repo (OPENAI_API_KEY not set) - this is a real, working
script waiting on that key, not a stub.

Writes:
    data/extracted_raw.jsonl   - one line per extracted node OR relation,
                                  tagged with "_kind": "node" | "relation"
                                  and "_batch_id" for traceability
Logs every API call to runs.db + data/cost_ledger.csv via eval/cost_ledger.py.

Usage:
    python ingestion/extract_concepts.py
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
CHUNKS_JSONL = REPO_ROOT / 'data' / 'chunks_pilot.jsonl'
SCHEMA_JSON = REPO_ROOT / 'graph' / 'se_kg_schema.json'
OUT_JSONL = REPO_ROOT / 'data' / 'extracted_raw.jsonl'
SHORT_CHUNK_TOKENS = 120
BATCH_TOKEN_BUDGET = 2000

def load_chunks():
    return [json.loads(line) for line in CHUNKS_JSONL.read_text(encoding='utf-8').splitlines()]

def make_batches(chunks):
    """One batch per long chunk; short chunks (<120 tok) grouped up to
    BATCH_TOKEN_BUDGET total tokens. Order preserved for reproducibility."""
    batches, current, current_tokens = ([], [], 0)
    for c in chunks:
        if c['token_count'] >= SHORT_CHUNK_TOKENS:
            if current:
                batches.append(current)
                current, current_tokens = ([], 0)
            batches.append([c])
            continue
        if current_tokens + c['token_count'] > BATCH_TOKEN_BUDGET and current:
            batches.append(current)
            current, current_tokens = ([], 0)
        current.append(c)
        current_tokens += c['token_count']
    if current:
        batches.append(current)
    return batches

def build_response_schema(chunk_ids: list[str], schema: dict) -> dict:
    node_types = list(schema['node_types'].keys())
    relation_types = list(schema['relation_types'].keys())
    item = {'type': 'object', 'properties': {'name': {'type': 'string'}, 'type': {'type': 'string', 'enum': node_types}, 'support_status': {'type': 'string', 'enum': ['EXPLICIT', 'INFERRED_CANDIDATE']}, 'source_chunk_id': {'type': 'string', 'enum': chunk_ids}, 'page': {'type': 'integer'}, 'source_text_span': {'type': 'string'}, 'confidence': {'type': 'number'}}, 'required': ['name', 'type', 'support_status', 'source_chunk_id', 'page', 'source_text_span', 'confidence'], 'additionalProperties': False}
    relation = {'type': 'object', 'properties': {'type': {'type': 'string', 'enum': relation_types}, 'from': {'type': 'string'}, 'to': {'type': 'string'}, 'support_status': {'type': 'string', 'enum': ['EXPLICIT', 'INFERRED_CANDIDATE']}, 'source_chunk_id': {'type': 'string', 'enum': chunk_ids}, 'page': {'type': 'integer'}, 'source_text_span': {'type': 'string'}, 'confidence': {'type': 'number'}}, 'required': ['type', 'from', 'to', 'support_status', 'source_chunk_id', 'page', 'source_text_span', 'confidence'], 'additionalProperties': False}
    return {'type': 'object', 'properties': {'nodes': {'type': 'array', 'items': item}, 'relations': {'type': 'array', 'items': relation}}, 'required': ['nodes', 'relations'], 'additionalProperties': False}
PROMPT_TEMPLATE = "You are extracting a Software Engineering knowledge graph from SWEBOK v4 text.\n\nFollow graph/se_kg_schema.json exactly (embedded below). Emit ONLY items whose\nexistence and field values are supported by the given chunk text. Do not\ninvent nodes/relations. Do not force coverage of every node type - only\nemit what the text actually supports. Every source_text_span must be a\nVERBATIM substring of its chunk's text (copy-paste, no paraphrasing) -\nitems whose span is not literally present will be rejected downstream.\n\nSE-KG SCHEMA:\n{schema_json}\n\nCHUNKS (extract from ALL of them; tag every item with the correct source_chunk_id):\n{chunks_block}\n"

def build_prompt(batch: list[dict], schema: dict) -> str:
    chunks_block = '\n\n'.join((f"--- chunk_id={c['chunk_id']} ka={c['ka_id']} breadcrumb={c['breadcrumb']!r} page_start={c['page_start']} page_end={c['page_end']} ---\n{c['text']}" for c in batch))
    return PROMPT_TEMPLATE.format(schema_json=json.dumps(schema, indent=2), chunks_block=chunks_block)

def main():
    api_key = os.environ.get('OPENAI_API_KEY', '').strip()
    if not api_key:
        raise SystemExit('OPENAI_API_KEY is not set in .env - required for extraction.')
    from openai import OpenAI
    client = OpenAI(api_key=api_key)
    model = os.environ.get('EXTRACTOR_MODEL', 'gpt-4o-2024-08-06')
    schema = json.loads(SCHEMA_JSON.read_text(encoding='utf-8'))
    chunks = load_chunks()
    batches = make_batches(chunks)
    print(f'{len(chunks)} chunks -> {len(batches)} extraction requests')
    out_records = []
    for i, batch in enumerate(batches, start=1):
        chunk_ids = [c['chunk_id'] for c in batch]
        batch_id = f'batch_{i:04d}'
        response_schema = build_response_schema(chunk_ids, schema)
        prompt = build_prompt(batch, schema)
        resp = client.chat.completions.create(model=model, messages=[{'role': 'user', 'content': prompt}], response_format={'type': 'json_schema', 'json_schema': {'name': 'se_kg_extraction', 'strict': True, 'schema': response_schema}})
        payload = json.loads(resp.choices[0].message.content)
        log_run(category='KG Construction', provider='openai', model=model, step='extract', ref_id=batch_id, input_tokens=resp.usage.prompt_tokens, output_tokens=resp.usage.completion_tokens, notes=f"chunks={','.join(chunk_ids)}", response=payload)
        for node in payload.get('nodes', []):
            out_records.append({**node, '_kind': 'node', '_batch_id': batch_id})
        for rel in payload.get('relations', []):
            out_records.append({**rel, '_kind': 'relation', '_batch_id': batch_id})
        print(f"{batch_id}: {len(payload.get('nodes', []))} nodes, {len(payload.get('relations', []))} relations")
    with OUT_JSONL.open('w', encoding='utf-8') as f:
        for r in out_records:
            f.write(json.dumps(r) + '\n')
    print(f'Wrote {len(out_records)} raw items -> {OUT_JSONL}')
if __name__ == '__main__':
    main()
