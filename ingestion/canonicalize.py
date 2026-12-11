"""
STEP 6 - Canonicalize + dedupe. Merges node items from data/gate_passed.jsonl
that name the same real-world concept across different chunks/KAs (e.g.
"coupling" mentioned in both KA03 Design and KA04 Construction), using exact
normalized-name match first, then OpenAI embedding cosine similarity above
CANON_SIM_THRESHOLD (.env, default 0.87) within the same node `type` only
(never merges e.g. a Concept with a Technique of a similar name).

Every provenance span from every merged item is KEPT on the canonical node
(list, not overwritten) - merging must never drop provenance.

NOT yet run in this repo (OPENAI_API_KEY not set, and depends on
gate_passed.jsonl which depends on the extraction step) - this is a real,
working script waiting on that key, not a stub.

Writes:
    data/canonical_nodes.jsonl   - one canonical node per line:
        canonical_id, name, type, aliases[], provenance[] (each entry keeps
        source_chunk_id, page, source_text_span, support_status, confidence)
    Relations pass through untouched to data/canonical_relations.jsonl,
    with from/to rewritten to canonical_id where a rewrite applies.

Usage:
    python ingestion/canonicalize.py
"""
import json
import os
import re
import sys
from pathlib import Path
import numpy as np
from dotenv import load_dotenv
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
load_dotenv(REPO_ROOT / '.env')
from eval.cost_ledger import log_run
GATE_PASSED = REPO_ROOT / 'data' / 'gate_passed.jsonl'
OUT_NODES = REPO_ROOT / 'data' / 'canonical_nodes.jsonl'
OUT_RELATIONS = REPO_ROOT / 'data' / 'canonical_relations.jsonl'
SIM_THRESHOLD = float(os.environ.get('CANON_SIM_THRESHOLD', '0.87'))

def normalize_name(name: str) -> str:
    name = name.strip().lower()
    name = re.sub('[^\\w\\s]', '', name)
    return re.sub('\\s+', ' ', name)

def embed_names(names: list[str], client, model: str, node_type: str) -> np.ndarray:
    resp = client.embeddings.create(model=model, input=names)
    log_run(category='KG Construction', provider='openai', model=model, step='canonicalize_embed', ref_id=node_type, input_tokens=resp.usage.total_tokens, output_tokens=0, notes=f'{len(names)} candidate names')
    return np.array([d.embedding for d in resp.data], dtype=np.float32)

def cosine_sim_matrix(vecs: np.ndarray) -> np.ndarray:
    norm = vecs / np.linalg.norm(vecs, axis=1, keepdims=True)
    return norm @ norm.T

def main():
    api_key = os.environ.get('OPENAI_API_KEY', '').strip()
    if not api_key:
        raise SystemExit('OPENAI_API_KEY is not set in .env - required for canonicalization embeddings.')
    if not GATE_PASSED.exists():
        raise SystemExit(f'{GATE_PASSED} does not exist - run ingestion/provenance_gate.py first.')
    from openai import OpenAI
    client = OpenAI(api_key=api_key)
    embed_model = os.environ.get('EMBEDDING_MODEL', 'text-embedding-3-small')
    items = [json.loads(line) for line in GATE_PASSED.read_text(encoding='utf-8').splitlines()]
    nodes = [i for i in items if i['_kind'] == 'node']
    relations = [i for i in items if i['_kind'] == 'relation']
    clusters_by_type: dict[str, list[list[dict]]] = {}
    for node_type in sorted({n['type'] for n in nodes}):
        type_nodes = [n for n in nodes if n['type'] == node_type]
        norm_names = [normalize_name(n['name']) for n in type_nodes]
        exact_groups: dict[str, list[int]] = {}
        for idx, nn in enumerate(norm_names):
            exact_groups.setdefault(nn, []).append(idx)
        exact_reps = list(exact_groups.keys())
        if len(exact_reps) > 1:
            vecs = embed_names(exact_reps, client, embed_model, node_type)
            sims = cosine_sim_matrix(vecs)
        else:
            sims = None
        merged_rep_groups: list[list[str]] = []
        assigned = set()
        for i, rep in enumerate(exact_reps):
            if rep in assigned:
                continue
            group = [rep]
            assigned.add(rep)
            if sims is not None:
                for j in range(i + 1, len(exact_reps)):
                    other = exact_reps[j]
                    if other in assigned:
                        continue
                    if sims[i, j] >= SIM_THRESHOLD:
                        group.append(other)
                        assigned.add(other)
            merged_rep_groups.append(group)
        clusters = []
        for group in merged_rep_groups:
            idxs = [idx for rep in group for idx in exact_groups[rep]]
            clusters.append([type_nodes[i] for i in idxs])
        clusters_by_type[node_type] = clusters
    canonical_nodes = []
    name_to_canonical_id: dict[str, str] = {}
    counter = 0
    for node_type, clusters in clusters_by_type.items():
        for cluster in clusters:
            counter += 1
            canonical_id = f'CONCEPT::{node_type}::{counter:04d}'
            explicit = [n for n in cluster if n['support_status'] == 'EXPLICIT']
            best = max(explicit or cluster, key=lambda n: n['confidence'])
            canonical_nodes.append({'canonical_id': canonical_id, 'name': best['name'], 'type': node_type, 'aliases': sorted({n['name'] for n in cluster if n['name'] != best['name']}), 'provenance': [{'source_chunk_id': n['source_chunk_id'], 'page': n['page'], 'source_text_span': n['source_text_span'], 'support_status': n['support_status'], 'confidence': n['confidence']} for n in cluster]})
            for n in cluster:
                name_to_canonical_id[n['name'].strip().lower()] = canonical_id
    with OUT_NODES.open('w', encoding='utf-8') as f:
        for cn in canonical_nodes:
            f.write(json.dumps(cn) + '\n')
    with OUT_RELATIONS.open('w', encoding='utf-8') as f:
        for rel in relations:
            rel_out = {**rel, 'from_canonical_id': name_to_canonical_id.get(rel['from'].strip().lower()), 'to_canonical_id': name_to_canonical_id.get(rel['to'].strip().lower())}
            f.write(json.dumps(rel_out) + '\n')
    print(f'{len(nodes)} node items -> {len(canonical_nodes)} canonical nodes')
    print(f'{len(relations)} relations -> {OUT_RELATIONS}')
    print(f'Wrote {OUT_NODES}')
if __name__ == '__main__':
    main()
