"""Evidence parity check (read-only, no model calls): for every held-out evaluation concept (the 57
evaluation + 20 supplementary concepts of heldout-partition-v1), compare the excerpts the held-out
legacy_baseline arm used (assessment.ecd_pipeline.legacy_citations, rebuilt from the hashed local
graph export) with what the deployed generator uses (RetrievalEngine.citations_for_node, the live
Neo4j graph): the same excerpts in the same order.

Run with a placeholder OPENAI_API_KEY - the engine only builds a client; citations_for_node
queries Neo4j and never embeds:

    OPENAI_API_KEY=disabled-parity-check python -m scripts.check_evidence_parity
"""
from __future__ import annotations
import json
import re
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
PARTITION = ROOT / 'assessment/ecd_research/partition/heldout-partition-v1.json'
OUT = ROOT / 'eval/evidence_parity/heldout_v1_parity.json'

def _norm(text) -> str:
    return re.sub('\\s+', ' ', str(text or '')).strip()

def compare(export: list[dict], live: list[dict]) -> dict:
    """Same excerpts (normalised source text) in the same order; pages reported alongside."""
    e = [_norm(c.get('source_text_span')) for c in export]
    l = [_norm(c.get('source_text_span')) for c in live]
    first_diff = next((i for i, (a, b) in enumerate(zip(e, l)) if a != b), None)
    if first_diff is None and len(e) != len(l):
        first_diff = min(len(e), len(l))
    return {'match': e == l, 'export_n': len(e), 'live_n': len(l), 'first_difference_at': first_diff, 'same_set': sorted(e) == sorted(l), 'pages_match': [c.get('page') for c in export] == [c.get('page') for c in live], 'only_in_export': len(set(e) - set(l)), 'only_in_live': len(set(l) - set(e))}

def main() -> dict:
    from assessment.ecd_evidence import SourceIndex
    from assessment.ecd_pipeline import legacy_citations
    from retrieval.engine import RetrievalEngine
    partition = json.loads(PARTITION.read_text(encoding='utf-8'))
    concepts = partition['evaluation_sample'] + partition['supplementary_sample']['concepts']
    index = SourceIndex.from_root(ROOT)
    engine = RetrievalEngine()
    rows = []
    for c in concepts:
        cid = c['concept_id']
        result = compare(legacy_citations(index, cid), engine.citations_for_node(cid))
        rows.append({'concept_id': cid, 'name': c.get('name'), 'ka_id': c.get('ka_id'), **result})
    summary = {'concepts': len(rows), 'exact_match': sum((r['match'] for r in rows)), 'same_set_different_order': sum((not r['match'] and r['same_set'] for r in rows)), 'different_excerpts': sum((not r['same_set'] for r in rows)), 'pages_mismatch_when_text_matches': sum((r['match'] and (not r['pages_match']) for r in rows))}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({'summary': summary, 'rows': rows}, indent=1, ensure_ascii=False), encoding='utf-8')
    return {'summary': summary, 'mismatches': [r for r in rows if not r['match']]}
if __name__ == '__main__':
    result = main()
    print(json.dumps(result['summary'], indent=1))
    for r in result['mismatches']:
        print(f"- {r['concept_id']} ({r['name']}, {r['ka_id']}): export {r['export_n']} vs live {r['live_n']}, first difference at {r['first_difference_at']}, same set {r['same_set']}, only in export {r['only_in_export']}, only in live {r['only_in_live']}")
