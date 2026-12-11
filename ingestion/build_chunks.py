"""
STEP 3 - One logical chunk per leaf subtopic (from data/leaf_alignment.json,
Step 2's matched leaves only - unmatched leaves are skipped, not guessed).
Splits any leaf whose text exceeds CHUNK_MAX_TOKENS (.env, default 3000)
into ordered parts (KA05_1.2.1__part_01, __part_02, ...), splitting on
paragraph boundaries where possible so a part never starts mid-sentence
unless the paragraph itself is too long.

Per PROJECT_STATUS.md Phase 2 plan: never merge a short sibling into one
chunk - even a 10-token leaf gets its own chunk record with its own
node_id + source boundaries (STEP 4 may still batch several short chunks
into one LLM call for efficiency, but that's a request-batching decision,
not a chunk-identity decision, so it's out of scope for this file).

Writes:
    data/chunks_pilot.jsonl   - one JSON object per line, fields:
        chunk_id, logical_leaf_id, part_index, part_count, ka_id, node_id,
        breadcrumb, page_start, page_end, text, parser, parser_model,
        source_boxes, token_count
    data/chunks_pilot_stats.json - token histogram + totals

Usage:
    python ingestion/build_chunks.py
"""
import json
import os
import sys
from pathlib import Path
import tiktoken
from dotenv import load_dotenv
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
load_dotenv(REPO_ROOT / '.env')
LEAF_ALIGNMENT_JSON = REPO_ROOT / 'data' / 'leaf_alignment.json'
MANIFEST_JSON = REPO_ROOT / 'data' / 'parser_manifest.json'
OUT_JSONL = REPO_ROOT / 'data' / 'chunks_pilot.jsonl'
OUT_STATS = REPO_ROOT / 'data' / 'chunks_pilot_stats.json'
CHUNK_MAX_TOKENS = int(os.environ.get('CHUNK_MAX_TOKENS', '3000'))
ENCODING = tiktoken.get_encoding('o200k_base')

def n_tokens(text: str) -> int:
    return len(ENCODING.encode(text))

def split_into_parts(text: str, max_tokens: int) -> list[str]:
    if n_tokens(text) <= max_tokens:
        return [text]
    paragraphs = text.split('\n\n')
    parts, current, current_tokens = ([], [], 0)
    for para in paragraphs:
        pt = n_tokens(para)
        if pt > max_tokens:
            if current:
                parts.append('\n\n'.join(current))
                current, current_tokens = ([], 0)
            enc = ENCODING.encode(para)
            for i in range(0, len(enc), max_tokens):
                parts.append(ENCODING.decode(enc[i:i + max_tokens]))
            continue
        if current_tokens + pt > max_tokens and current:
            parts.append('\n\n'.join(current))
            current, current_tokens = ([], 0)
        current.append(para)
        current_tokens += pt
    if current:
        parts.append('\n\n'.join(current))
    return parts

def main():
    leaves = json.loads(LEAF_ALIGNMENT_JSON.read_text(encoding='utf-8'))
    manifest = json.loads(MANIFEST_JSON.read_text(encoding='utf-8')) if MANIFEST_JSON.exists() else {}
    parser = manifest.get('parser', 'unknown')
    parser_model = manifest.get('parser_model', 'unknown')
    chunks = []
    for leaf in leaves:
        parts = split_into_parts(leaf['text'], CHUNK_MAX_TOKENS)
        base_id = leaf['node_id'].replace('::', '_')
        for i, part_text in enumerate(parts, start=1):
            chunks.append({'chunk_id': f'{base_id}__part_{i:02d}' if len(parts) > 1 else base_id, 'logical_leaf_id': leaf['node_id'], 'part_index': i, 'part_count': len(parts), 'ka_id': leaf['ka_id'], 'node_id': leaf['node_id'], 'breadcrumb': leaf['breadcrumb'], 'page_start': leaf['page_start'], 'page_end': leaf['page_end'], 'text': part_text, 'parser': parser, 'parser_model': parser_model, 'source_boxes': [], 'token_count': n_tokens(part_text)})
    with OUT_JSONL.open('w', encoding='utf-8') as f:
        for c in chunks:
            f.write(json.dumps(c) + '\n')
    counts = [c['token_count'] for c in chunks]
    buckets = {'0-119': 0, '120-499': 0, '500-999': 0, '1000-1999': 0, '2000-3000': 0, '3000+': 0}
    for t in counts:
        if t < 120:
            buckets['0-119'] += 1
        elif t < 500:
            buckets['120-499'] += 1
        elif t < 1000:
            buckets['500-999'] += 1
        elif t < 2000:
            buckets['1000-1999'] += 1
        elif t <= 3000:
            buckets['2000-3000'] += 1
        else:
            buckets['3000+'] += 1
    stats = {'total_chunks': len(chunks), 'total_leaves': len(leaves), 'leaves_split_into_multiple_parts': sum((1 for l in leaves if n_tokens(l['text']) > CHUNK_MAX_TOKENS)), 'chunk_max_tokens': CHUNK_MAX_TOKENS, 'token_histogram': buckets, 'total_tokens': sum(counts), 'min_tokens': min(counts) if counts else 0, 'max_tokens': max(counts) if counts else 0}
    OUT_STATS.write_text(json.dumps(stats, indent=2), encoding='utf-8')
    print(f'{len(chunks)} chunks from {len(leaves)} leaves -> {OUT_JSONL}')
    print('Token histogram:')
    for bucket, n in buckets.items():
        print(f'  {bucket}: {n}')
    print(f'Wrote {OUT_STATS}')
if __name__ == '__main__':
    main()
