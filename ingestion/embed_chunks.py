"""
STEP 3 (embeddings) - Embed every chunk in data/chunks_pilot.jsonl with
EMBEDDING_MODEL (.env, default text-embedding-3-small - matches the 1536-dim
vector index placeholder already in graph/schema.cypher).

Needs OPENAI_API_KEY in .env. NOT yet run in this repo (no key set) - this
is a real, working script waiting on that key, not a stub.

Stores vectors in a local store (not Neo4j) per the Phase 2 plan's "Neo4j
vector index OR local store" option - keeps embedding iteration cheap
(re-embed without touching the graph) until Step 9 loads validated Concept
nodes, which get their OWN embeddings at load time.

Writes:
    data/embeddings/chunks_pilot.npy       - float32 array, shape (N, dim)
    data/embeddings/chunks_pilot_ids.json  - chunk_id list, same order as rows

Usage:
    python ingestion/embed_chunks.py
"""
import json
import os
import sys
import time
from pathlib import Path
import numpy as np
from dotenv import load_dotenv
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
load_dotenv(REPO_ROOT / '.env')
from eval.cost_ledger import log_run
CHUNKS_JSONL = REPO_ROOT / 'data' / 'chunks_pilot.jsonl'
OUT_DIR = REPO_ROOT / 'data' / 'embeddings'
BATCH_SIZE = 100

def main():
    api_key = os.environ.get('OPENAI_API_KEY', '').strip()
    if not api_key:
        raise SystemExit('OPENAI_API_KEY is not set in .env - required for embeddings.')
    from openai import OpenAI
    client = OpenAI(api_key=api_key)
    model = os.environ.get('EMBEDDING_MODEL', 'text-embedding-3-small')
    chunks = [json.loads(line) for line in CHUNKS_JSONL.read_text(encoding='utf-8').splitlines()]
    ids = [c['chunk_id'] for c in chunks]
    texts = [c['text'] for c in chunks]
    vectors = []
    for i in range(0, len(texts), BATCH_SIZE):
        batch = texts[i:i + BATCH_SIZE]
        t0 = time.monotonic()
        resp = client.embeddings.create(model=model, input=batch)
        vectors.extend([d.embedding for d in resp.data])
        log_run(category='KG Construction', provider='openai', model=model, step='embed_chunks', ref_id=f'batch_{i // BATCH_SIZE:03d}', input_tokens=resp.usage.total_tokens, output_tokens=0, notes=f'chunks {i}-{i + len(batch) - 1}')
        print(f'embedded {i + len(batch)}/{len(texts)} ({time.monotonic() - t0:.1f}s)')
    arr = np.array(vectors, dtype=np.float32)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    np.save(OUT_DIR / 'chunks_pilot.npy', arr)
    (OUT_DIR / 'chunks_pilot_ids.json').write_text(json.dumps(ids, indent=2), encoding='utf-8')
    print(f"Wrote {OUT_DIR / 'chunks_pilot.npy'} shape={arr.shape}")
    print(f"Wrote {OUT_DIR / 'chunks_pilot_ids.json'}")
if __name__ == '__main__':
    main()
