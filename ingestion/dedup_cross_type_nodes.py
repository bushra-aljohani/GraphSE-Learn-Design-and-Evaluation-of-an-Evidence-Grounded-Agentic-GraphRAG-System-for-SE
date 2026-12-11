"""
PHASE 2b, Task 3 - Cross-type dedup. ingestion/canonicalize.py deliberately
clusters within the same node `type` only (a Concept is never merged with a
Technique of a similar name there) - but that means a term extracted once
as e.g. "Unit Testing" (Concept) and again as "Unit Testing" (Definition)
survives as TWO separate graph nodes with the same name, fragmenting
retrieval (a query for "Unit Testing" only finds whichever node it happened
to match, missing the other's provenance/relations).

Scanning the loaded pilot graph found 34 such exact-name groups spanning
2-3 types each (e.g. Concept+Definition, Concept+Technique). This script
merges each group into ONE node carrying ALL the group's types as Neo4j
labels (multi-label nodes - Neo4j supports this natively) and ALL its
provenance spans, then rewrites relation endpoints through an id-remap so
nothing dangles.

Only exact normalized-name matches are merged (same discipline as
canonicalize.py's exact-match pass) - no fuzzy/embedding merging here,
to keep this auditable and avoid conflating genuinely different concepts
that just share a word.

Reads + overwrites data/approved_for_neo4j.jsonl in place (the routed
output is the "final decision" layer - upstream audit trails in
gate_passed.jsonl/judge_passed.jsonl/canonical_nodes.jsonl are untouched).

Usage:
    python ingestion/dedup_cross_type_nodes.py
"""
import json
import re
import sys
from pathlib import Path
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
APPROVED_JSONL = REPO_ROOT / 'data' / 'approved_for_neo4j.jsonl'
OUT_REPORT = REPO_ROOT / 'data' / 'dedup_report.md'
TYPE_PRIORITY = ['Concept', 'Definition', 'Principle', 'Technique', 'Artifact', 'IndustrialScenario']

def normalize_name(name: str) -> str:
    name = name.strip().lower()
    name = re.sub('[^\\w\\s]', '', name)
    return re.sub('\\s+', ' ', name)

def main():
    items = [json.loads(line) for line in APPROVED_JSONL.read_text(encoding='utf-8').splitlines()]
    nodes = [i for i in items if 'canonical_id' in i]
    relations = [i for i in items if 'canonical_id' not in i]
    groups: dict[str, list[dict]] = {}
    for n in nodes:
        groups.setdefault(normalize_name(n['name']), []).append(n)
    id_remap: dict[str, str] = {}
    merged_nodes = []
    merge_log = []
    for norm_name, group in groups.items():
        if len(group) == 1:
            n = group[0]
            merged_nodes.append({**n, 'types': [n['type']]})
            continue
        types_present = sorted({n['type'] for n in group}, key=lambda t: (TYPE_PRIORITY.index(t) if t in TYPE_PRIORITY else 99, t))
        primary = group[[n['type'] for n in group].index(types_present[0])]
        all_provenance = []
        seen_spans = set()
        for n in group:
            for p in n['provenance']:
                key = (p['source_chunk_id'], p['source_text_span'])
                if key not in seen_spans:
                    seen_spans.add(key)
                    all_provenance.append(p)
        merged_id = primary['canonical_id']
        for n in group:
            id_remap[n['canonical_id']] = merged_id
        merged_nodes.append({'canonical_id': merged_id, 'name': primary['name'], 'type': types_present[0], 'types': types_present, 'aliases': sorted({a for n in group for a in n.get('aliases', [])} | {n['name'] for n in group if n['name'] != primary['name']}), 'provenance': all_provenance})
        merge_log.append(f"- **{primary['name']}** ({' + '.join(types_present)}) -> `{merged_id}` ({len(group)} nodes, {len(all_provenance)} provenance spans kept, IDs merged: {', '.join((n['canonical_id'] for n in group))})")
    remapped_relations = []
    dropped_relations = 0
    for r in relations:
        from_id = id_remap.get(r.get('from_canonical_id'), r.get('from_canonical_id'))
        to_id = id_remap.get(r.get('to_canonical_id'), r.get('to_canonical_id'))
        remapped_relations.append({**r, 'from_canonical_id': from_id, 'to_canonical_id': to_id})
    with APPROVED_JSONL.open('w', encoding='utf-8') as f:
        for n in merged_nodes:
            f.write(json.dumps(n) + '\n')
        for r in remapped_relations:
            f.write(json.dumps(r) + '\n')
    report = ['# Cross-Type Node Dedup Report (Phase 2b, Task 3)', '', f'{len(nodes)} routed nodes -> {len(merged_nodes)} after merging {len(merge_log)} exact-name groups spanning multiple types.', '', '## Merged groups', ''] + merge_log
    OUT_REPORT.write_text('\n'.join(report) + '\n', encoding='utf-8')
    print(f'{len(nodes)} nodes -> {len(merged_nodes)} nodes ({len(merge_log)} cross-type groups merged)')
    print(f'{len(relations)} relations rewritten through id-remap ({len(id_remap) - len(merge_log)} ids remapped)')
    print(f'Wrote {APPROVED_JSONL}')
    print(f'Wrote {OUT_REPORT}')
if __name__ == '__main__':
    main()
