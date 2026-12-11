"""
PHASE 2c, Task 3 - Seed the expert queue with pedagogical INFERENCES, not
facts. For every leaf (Subtopic) with 2+ co-located loaded nodes (the same
grouping ingestion/build_structural_edges.py used for CO_LOCATED), asks the
extractor to PROPOSE prerequisite_of/contrasts_with pairs it thinks make
pedagogical sense among them - explicitly labeled support_status =
"INFERRED_CANDIDATE" (never EXPLICIT - there is no verbatim span backing
these, by design) with a one-sentence rationale.

These are NEVER auto-loaded to Neo4j. They go straight to
data/validation_queue.jsonl for a human to accept/reject - same destination
as every other prerequisite_of/contrasts_with candidate in this project, so
an expert reviewing that queue sees inferences and text-supported-but-still-
expert-gated candidates side by side, clearly labeled by support_status.

No gate, no judge: the deterministic provenance gate checks verbatim span
containment, which does not apply to a labeled inference with no span to
check; the DeepSeek judge checks whether a span supports a claim, same
issue. The only validation here is structural (both endpoints must be
loaded node ids - guaranteed by construction, since candidates come
straight from the leaf-to-nodes grouping) and type validation.

Usage:
    python ingestion/seed_expert_queue.py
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
from ingestion.build_structural_edges import load_nodes, build_leaf_to_nodes, collect_leaf_id_breadcrumbs
VALIDATION_QUEUE = REPO_ROOT / 'data' / 'validation_queue.jsonl'
OUT_REPORT = REPO_ROOT / 'data' / 'expert_queue_seed_report.md'
RELATION_TYPES = ['prerequisite_of', 'contrasts_with']
RESPONSE_SCHEMA_TEMPLATE = lambda candidate_ids: {'type': 'object', 'properties': {'proposals': {'type': 'array', 'items': {'type': 'object', 'properties': {'type': {'type': 'string', 'enum': RELATION_TYPES}, 'from': {'type': 'string', 'enum': candidate_ids}, 'to': {'type': 'string', 'enum': candidate_ids}, 'rationale': {'type': 'string'}, 'confidence': {'type': 'number'}}, 'required': ['type', 'from', 'to', 'rationale', 'confidence'], 'additionalProperties': False}}}, 'required': ['proposals'], 'additionalProperties': False}
PROMPT_TEMPLATE = 'These Software Engineering terms all appear in the same\nSWEBOK v4 subtopic ("{breadcrumb}"), but SWEBOK\'s text does not explicitly\nstate relations between them (sparse cross-referencing is normal in SWEBOK\'s\nprose - this is not an extraction failure).\n\nBased on your general knowledge of software engineering pedagogy (NOT on a\nspecific span from this text - you are inferring, not quoting), propose any\nof these two relation types where they clearly apply:\n  - prerequisite_of: understanding "from" is genuinely necessary before "to"\n    makes sense to a learner\n  - contrasts_with: "from" and "to" are commonly confused or meaningfully\n    opposed, worth explicitly distinguishing for a learner\n\nOnly propose pairs where you\'re reasonably confident - it is fine to propose\nzero. Each proposal needs a one-sentence rationale explaining the pedagogical\nreasoning (not a text citation - there isn\'t one).\n\nTERMS (reference by id in "from"/"to"):\n{candidates_block}\n'

def main():
    api_key = os.environ.get('OPENAI_API_KEY', '').strip()
    if not api_key:
        raise SystemExit('OPENAI_API_KEY is not set in .env.')
    from openai import OpenAI
    client = OpenAI(api_key=api_key)
    model = os.environ.get('EXTRACTOR_MODEL', 'gpt-4o-2024-08-06')
    nodes = load_nodes()
    node_by_id = {n['canonical_id']: n for n in nodes}
    breadcrumbs = collect_leaf_id_breadcrumbs()
    leaf_to_nodes = build_leaf_to_nodes(nodes)
    groups = {lid: sorted(set(ids)) for lid, ids in leaf_to_nodes.items() if len(set(ids)) >= 2}
    print(f'{len(groups)} leaf groups with 2+ co-located nodes')
    all_proposals = []
    report_lines = ['# Expert Queue Seed Report (Phase 2c, Task 3)', '']
    for leaf_id, candidate_ids in sorted(groups.items()):
        candidates_block = '\n'.join((f"- {cid}: {node_by_id[cid]['name']}" for cid in candidate_ids))
        breadcrumb = breadcrumbs.get(leaf_id, leaf_id)
        prompt = PROMPT_TEMPLATE.format(breadcrumb=breadcrumb, candidates_block=candidates_block)
        schema = RESPONSE_SCHEMA_TEMPLATE(candidate_ids)
        resp = client.chat.completions.create(model=model, messages=[{'role': 'user', 'content': prompt}], response_format={'type': 'json_schema', 'json_schema': {'name': 'expert_queue_seed', 'strict': True, 'schema': schema}})
        payload = json.loads(resp.choices[0].message.content)
        proposals = payload.get('proposals', [])
        log_run(category='KG Construction', provider='openai', model=model, step='seed_expert_queue', ref_id=leaf_id, input_tokens=resp.usage.prompt_tokens, output_tokens=resp.usage.completion_tokens, notes=f'{len(candidate_ids)} candidates, {len(proposals)} proposed')
        for p in proposals:
            if p['from'] == p['to'] or p['from'] not in node_by_id or p['to'] not in node_by_id:
                continue
            all_proposals.append({'type': p['type'], 'from_canonical_id': p['from'], 'from_name': node_by_id[p['from']]['name'], 'to_canonical_id': p['to'], 'to_name': node_by_id[p['to']]['name'], 'support_status': 'INFERRED_CANDIDATE', 'rationale': p['rationale'], 'confidence': p['confidence'], 'basis_leaf_id': leaf_id, 'basis_breadcrumb': breadcrumb, '_pass': 'expert_queue_seed'})
        if proposals:
            report_lines.append(f'- **{leaf_id}** ({breadcrumb}): {len(candidate_ids)} candidates -> {len(proposals)} proposals')
    with VALIDATION_QUEUE.open('a', encoding='utf-8') as f:
        for p in all_proposals:
            f.write(json.dumps(p) + '\n')
    from collections import Counter
    type_counts = Counter((p['type'] for p in all_proposals))
    summary = f'\nTotal: {len(all_proposals)} INFERRED_CANDIDATE proposals appended to validation_queue.jsonl ({dict(type_counts)})'
    report_lines.append(summary)
    print(summary)
    OUT_REPORT.write_text('\n'.join(report_lines) + '\n', encoding='utf-8')
    print(f'Wrote {OUT_REPORT}')
if __name__ == '__main__':
    main()
