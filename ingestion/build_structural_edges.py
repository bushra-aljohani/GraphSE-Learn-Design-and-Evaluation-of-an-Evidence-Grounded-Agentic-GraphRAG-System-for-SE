"""
PHASE 2c, Task 1 - Structural co-location edges. SWEBOK's prose states few
concept-concept relations explicitly (Phase 2b found this directly: the
Design Principles subtopic lists Coupling, Cohesion, Modularization etc. as
independent bullets with no cross-referencing sentence between them - there
is no verbatim span to extract there, so text-supported RELATED_TO can
never connect them). That sparsity is a real property of the source, not a
pipeline gap - so connectivity for cases like this has to come from
STRUCTURE, not a looser extraction prompt (never loosening the verbatim
gate - see ingestion/provenance_gate.py, untouched by this script).

CO_LOCATED: an edge between two Layer-B nodes whose provenance traces back
to the SAME Layer-A leaf (Subtopic) - "tighter: same Subtopic" per the
Phase 2c brief, chosen over topic-level pairing specifically to avoid a
combinatorial near-clique inside large topics (some pilot topics have 40-70
candidate nodes; C(70,2) topic-wide pairs would be noise, not signal).
Every edge carries derivation="structural" and a basis (the shared leaf's
node_id + breadcrumb) - this is provenance via graph structure, explicitly
NOT a claim that SWEBOK's text states a relationship, and is written as
its OWN relationship type so it can never be confused with text-supported
RELATED_TO/IMPROVES.

SEQUENCE_PRECEDES (optional, implemented): a weak curriculum-order prior
between nodes whose leaves are ADJACENT in Layer-A's own PRECEDES sibling
order (reuses the PRECEDES edges Phase 1 already built - not a fresh
inference, just following an edge that already exists).

Writes:
    data/structural_edges.jsonl - one record per edge: type, from_canonical_id,
        to_canonical_id, derivation="structural", granularity, basis_leaf_ids,
        basis_breadcrumbs

Usage:
    python ingestion/build_structural_edges.py
"""
import json
import sys
from itertools import combinations
from pathlib import Path
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
APPROVED_JSONL = REPO_ROOT / 'data' / 'approved_for_neo4j.jsonl'
CHUNKS_JSONL = REPO_ROOT / 'data' / 'chunks_pilot.jsonl'
STRUCTURE_JSON = REPO_ROOT / 'data' / 'swebok_structure.json'
OUT_JSONL = REPO_ROOT / 'data' / 'structural_edges.jsonl'
OUT_REPORT = REPO_ROOT / 'data' / 'structural_edges_report.md'
PILOT_KAS = ['KA03', 'KA04', 'KA05']

def collect_leaf_id_breadcrumbs():
    """node_id (leaf) -> breadcrumb, for every leaf in the pilot KAs (any depth)."""
    data = json.loads(STRUCTURE_JSON.read_text(encoding='utf-8'))
    kas = {ka['id']: ka for ka in data['knowledge_areas']}
    out = {}

    def walk(node):
        children = node.get('children', [])
        if not children:
            out[node['id']] = node['breadcrumb']
            return
        for c in children:
            walk(c)
    for ka_id in PILOT_KAS:
        for topic in kas[ka_id]['topics']:
            walk(topic)
    return out

def collect_precedes_pairs():
    """(leaf_a, leaf_b) for every PRECEDES edge between LEAF nodes (both depth>=2,
    i.e. actual Subtopics, not Topic->Subtopic edges) in the pilot KAs."""
    data = json.loads(STRUCTURE_JSON.read_text(encoding='utf-8'))
    kas = {ka['id']: ka for ka in data['knowledge_areas']}
    pairs = []

    def walk_topic(topic):
        depth2 = topic.get('children', [])
        for a, b in zip(depth2, depth2[1:]):
            if not a.get('children') and (not b.get('children')):
                pairs.append((a['id'], b['id']))
        for node in depth2:
            depth3 = node.get('children', [])
            for a, b in zip(depth3, depth3[1:]):
                pairs.append((a['id'], b['id']))
    for ka_id in PILOT_KAS:
        for topic in kas[ka_id]['topics']:
            walk_topic(topic)
    return pairs

def load_nodes():
    return [json.loads(line) for line in APPROVED_JSONL.read_text(encoding='utf-8').splitlines() if 'canonical_id' in json.loads(line)]

def build_leaf_to_nodes(nodes) -> dict:
    """leaf_id -> [canonical_id, ...] - which loaded nodes trace back to each leaf."""
    chunks_by_id = {c['chunk_id']: c for c in (json.loads(l) for l in CHUNKS_JSONL.read_text(encoding='utf-8').splitlines())}
    leaf_to_nodes: dict[str, list[str]] = {}
    for n in nodes:
        leaf_ids = set()
        for p in n['provenance']:
            chunk = chunks_by_id.get(p['source_chunk_id'])
            if chunk:
                leaf_ids.add(chunk['logical_leaf_id'])
        for lid in leaf_ids:
            leaf_to_nodes.setdefault(lid, []).append(n['canonical_id'])
    return leaf_to_nodes

def main():
    nodes = load_nodes()
    breadcrumbs = collect_leaf_id_breadcrumbs()
    leaf_to_nodes = build_leaf_to_nodes(nodes)
    pair_basis: dict[tuple[str, str], set[str]] = {}
    for leaf_id, node_ids in leaf_to_nodes.items():
        unique_ids = sorted(set(node_ids))
        for a, b in combinations(unique_ids, 2):
            pair_basis.setdefault((a, b), set()).add(leaf_id)
    co_located_edges = []
    for (a, b), basis_leaves in pair_basis.items():
        co_located_edges.append({'type': 'CO_LOCATED', 'from_canonical_id': a, 'to_canonical_id': b, 'derivation': 'structural', 'granularity': 'subtopic', 'basis_leaf_ids': sorted(basis_leaves), 'basis_breadcrumbs': sorted({breadcrumbs.get(lid, lid) for lid in basis_leaves})})
    precedes_pairs = collect_precedes_pairs()
    seq_edges = []
    seen_seq = set()
    for leaf_a, leaf_b in precedes_pairs:
        for na in leaf_to_nodes.get(leaf_a, []):
            for nb in leaf_to_nodes.get(leaf_b, []):
                if na == nb:
                    continue
                key = (na, nb)
                if key in seen_seq:
                    continue
                seen_seq.add(key)
                seq_edges.append({'type': 'SEQUENCE_PRECEDES', 'from_canonical_id': na, 'to_canonical_id': nb, 'derivation': 'structural', 'granularity': 'adjacent_sibling_leaves', 'basis_leaf_ids': [leaf_a, leaf_b], 'basis_breadcrumbs': [breadcrumbs.get(leaf_a, leaf_a), breadcrumbs.get(leaf_b, leaf_b)]})
    with OUT_JSONL.open('w', encoding='utf-8') as f:
        for e in co_located_edges + seq_edges:
            f.write(json.dumps(e) + '\n')
    leaf_group_sizes = sorted((len(v) for v in leaf_to_nodes.values() if len(v) > 1), reverse=True)
    report = ['# Structural Edges Report (Phase 2c, Task 1)', '', f'CO_LOCATED: {len(co_located_edges)} edges from {sum((1 for v in leaf_to_nodes.values() if len(v) > 1))} leaves with 2+ nodes (out of {len(leaf_to_nodes)} leaves touched by loaded nodes total).', f'Largest co-located groups (node count per leaf): {leaf_group_sizes[:10]}', '', f'SEQUENCE_PRECEDES: {len(seq_edges)} edges from {len(precedes_pairs)} adjacent-sibling-leaf pairs.']
    OUT_REPORT.write_text('\n'.join(report) + '\n', encoding='utf-8')
    print(f'CO_LOCATED: {len(co_located_edges)} edges')
    print(f'SEQUENCE_PRECEDES: {len(seq_edges)} edges')
    print(f'Wrote {OUT_JSONL}')
    print(f'Wrote {OUT_REPORT}')
if __name__ == '__main__':
    main()
