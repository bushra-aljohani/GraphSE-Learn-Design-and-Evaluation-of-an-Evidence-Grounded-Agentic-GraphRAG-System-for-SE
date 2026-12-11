"""
PHASE 4c - resolves an item's endpoint concepts (name, labels, own
definition span + page, home KA/topic breadcrumb) directly from Neo4j,
reusing the same HAS_PROVENANCE -> FROM_NODE pattern
retrieval/engine.py's stage4/stage5 already use. This sidesteps parsing
each item's own source_chunk_id/basis_leaf_id format (which differs
between the per-chunk, topic-level, and expert-queue-seed passes) - every
endpoint already exists as a canonical node with its own provenance, so
that's a more robust and richer source of review context than the
relation's own origin.

Read-only. Never modifies retrieval, the gate, or the graph.
"""
from __future__ import annotations
import os
from dotenv import load_dotenv
from pathlib import Path
REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / '.env')

def _get_driver():
    from neo4j import GraphDatabase
    return GraphDatabase.driver(os.environ['NEO4J_URI'], auth=(os.environ['NEO4J_USER'], os.environ['NEO4J_PASSWORD']))

def resolve_endpoints(canonical_ids: list[str], driver=None) -> dict[str, dict]:
    """{canonical_id: {name, labels, def: {span, page}, breadcrumb, ka_id}}
    - "def" is the endpoint's own first provenance span (its own
    definition/description in SWEBOK), not the relation's span."""
    own_driver = driver is None
    driver = driver or _get_driver()
    try:
        with driver.session() as session:
            rows = session.run('\n                MATCH (n) WHERE n.id IN $ids\n                OPTIONAL MATCH (n)-[:HAS_PROVENANCE]->(prov:Provenance)-[:FROM_NODE]->(layerA)\n                WHERE layerA:Topic OR layerA:Subtopic\n                WITH n, prov, layerA\n                ORDER BY prov.page\n                RETURN n.id AS id, n.name AS name, labels(n) AS labels,\n                       collect({span: prov.source_text_span, page: prov.page,\n                                breadcrumb: layerA.breadcrumb, ka_id: layerA.ka_id})[0] AS first_prov\n                ', ids=canonical_ids).data()
        out = {}
        for r in rows:
            fp = r['first_prov'] or {}
            out[r['id']] = {'id': r['id'], 'name': r['name'], 'labels': r['labels'], 'def': {'span': fp.get('span'), 'page': fp.get('page')}, 'breadcrumb': fp.get('breadcrumb'), 'ka_id': fp.get('ka_id')}
        return out
    finally:
        if own_driver:
            driver.close()
