"""
PHASE 4c - loads ONE accepted item into Neo4j as a real edge, derivation=
"expert_validated". Called only on an "accept" verdict (see api/main.py's
/admin/review/submit) - reject/edit never call this, per the spec ("log
only, never auto-load").

Relation type naming follows the same lowercase-type -> UPPERCASE_CYPHER
convention scripts/generate_layer_b_cypher.py already uses
(related_to -> RELATED_TO, improves -> IMPROVES): prerequisite_of ->
PREREQUISITE_OF, contrasts_with -> CONTRASTS_WITH, assessed_by ->
ASSESSED_BY. These are new relationship types, not previously loaded by
any earlier phase - retrieval/engine.py's traversal is untouched by this
phase and does NOT include them yet, per the "keep retrieval untouched"
instruction; wiring them into retrieval is a future, separate decision.

MERGE-based and idempotent: if both reviewers accept the same item, the
second call is a safe no-op on the edge itself (properties get overwritten
with the second reviewer's values, which is fine - review_results.jsonl
keeps the full history of both verdicts regardless of what's on the edge).
"""
from __future__ import annotations
import os
from dotenv import load_dotenv
from pathlib import Path
REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / '.env')
REL_TYPE_CYPHER = {'prerequisite_of': 'PREREQUISITE_OF', 'contrasts_with': 'CONTRASTS_WITH', 'assessed_by': 'ASSESSED_BY'}

def _get_driver():
    from neo4j import GraphDatabase
    return GraphDatabase.driver(os.environ['NEO4J_URI'], auth=(os.environ['NEO4J_USER'], os.environ['NEO4J_PASSWORD']))

def load_accepted_edge(item: dict, reviewer_id: str, driver=None) -> dict:
    rel_type = REL_TYPE_CYPHER.get(item['type'])
    if rel_type is None:
        raise ValueError(f"No Cypher relation type mapped for {item['type']!r}")
    from_id, to_id = (item.get('from_canonical_id'), item.get('to_canonical_id'))
    if not from_id or not to_id:
        raise ValueError(f"Item {item.get('item_id')} is missing a canonical id endpoint - cannot load")
    own_driver = driver is None
    driver = driver or _get_driver()
    try:
        with driver.session() as session:
            existing = {r['id'] for r in session.run('MATCH (n) WHERE n.id IN $ids RETURN n.id AS id', ids=[from_id, to_id]).data()}
            missing = [i for i in (from_id, to_id) if i not in existing]
            if missing:
                raise ValueError(f"Cannot load {item.get('item_id')}: endpoint id(s) {missing} do not exist in Neo4j (likely judge-rejected during Phase 2 extraction - canonicalized but never loaded)")
            session.run(f"\n                MATCH (a {{id: $from_id}}), (b {{id: $to_id}})\n                MERGE (a)-[r:{rel_type}]->(b)\n                SET r.derivation = 'expert_validated',\n                    r.reviewer_id = $reviewer_id,\n                    r.source_text_span = $span,\n                    r.page = $page,\n                    r.rationale = $rationale,\n                    r.original_confidence = $confidence,\n                    r.item_id = $item_id\n                ", from_id=from_id, to_id=to_id, reviewer_id=reviewer_id, span=item.get('source_text_span'), page=item.get('page'), rationale=item.get('rationale'), confidence=item.get('confidence'), item_id=item.get('item_id'))
        return {'loaded': True, 'rel_type': rel_type, 'from_id': from_id, 'to_id': to_id}
    finally:
        if own_driver:
            driver.close()
