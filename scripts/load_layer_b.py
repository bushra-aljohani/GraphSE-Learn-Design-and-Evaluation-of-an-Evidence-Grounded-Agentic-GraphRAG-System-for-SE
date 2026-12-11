"""
STEP 9 (part 2) - Load the Layer-B semantic graph (graph/schema.cypher's
Layer-B section + graph/structure_layer_b.cypher) into Neo4j, embed every
Concept node (OPENAI_API_KEY, EMBEDDING_MODEL), then verify: counts per
node/edge type, PLUS the acceptance sanity query - Concept "coupling" ->
its definition, SWEBOK page(s), and related concepts.

Reuses scripts/load_graph.py's split_statements/run_cypher_file so the two
loaders stay consistent (same statement-splitting rules).

Usage:
    python scripts/load_layer_b.py
"""
import os
import sys
from pathlib import Path
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
from dotenv import load_dotenv
load_dotenv(REPO_ROOT / '.env')
from neo4j import GraphDatabase
from scripts.load_graph import run_cypher_file
LAYER_B_NODE_LABELS = ['Concept', 'Definition', 'Principle', 'Technique', 'Artifact', 'CodeExample', 'UMLExample', 'IndustrialScenario']
LAYER_B_REL_TYPES = ['HAS_PROVENANCE', 'FROM_NODE', 'RELATED_TO', 'IMPROVES']
STRUCTURAL_REL_TYPES = ['CO_LOCATED', 'SEQUENCE_PRECEDES']

def embed_concepts(driver, embed_model: str, api_key: str):
    """Embeds every domain node (Concept/Definition/Principle/Technique/
    Artifact), not just :Concept-labeled ones - Phase 3a's retrieval engine
    needs to entity-link against ALL of them (e.g. "Coupling" is loaded as
    a pure :Principle with no :Concept label - a :Concept-only embed pass
    would leave it permanently unmatchable by query embedding)."""
    from openai import OpenAI
    client = OpenAI(api_key=api_key)
    with driver.session() as session:
        rows = session.run('\n            MATCH (c) WHERE (c:Concept OR c:Definition OR c:Principle OR c:Technique OR c:Artifact)\n                  AND c.embedding IS NULL\n            RETURN c.id AS id, c.name AS name\n            ').data()
        if not rows:
            print('No domain nodes need embedding.')
            return
        names = [r['name'] for r in rows]
        resp = client.embeddings.create(model=embed_model, input=names)
        for row, d in zip(rows, resp.data):
            session.run('MATCH (c {id: $id}) SET c.embedding = $emb', id=row['id'], emb=d.embedding)
        print(f'Embedded {len(rows)} domain nodes with {embed_model}.')

def main():
    uri = os.environ.get('NEO4J_URI')
    user = os.environ.get('NEO4J_USER')
    password = os.environ.get('NEO4J_PASSWORD')
    if not all([uri, user, password]):
        raise SystemExit('NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD must be set (see .env.example).')
    schema_path = REPO_ROOT / 'graph' / 'schema.cypher'
    layer_b_path = REPO_ROOT / 'graph' / 'structure_layer_b.cypher'
    structural_path = REPO_ROOT / 'graph' / 'structure_layer_b_structural.cypher'
    if not layer_b_path.exists():
        raise SystemExit(f'{layer_b_path} does not exist - run scripts/generate_layer_b_cypher.py first.')
    driver = GraphDatabase.driver(uri, auth=(user, password))
    driver.verify_connectivity()
    with driver.session() as session:
        run_cypher_file(session, schema_path, 'schema (includes Layer-B constraints/vector index)')
        run_cypher_file(session, layer_b_path, 'structure_layer_b')
        if structural_path.exists():
            run_cypher_file(session, structural_path, 'structure_layer_b_structural')
    api_key = os.environ.get('OPENAI_API_KEY', '').strip()
    if api_key:
        embed_concepts(driver, os.environ.get('EMBEDDING_MODEL', 'text-embedding-3-small'), api_key)
    else:
        print('OPENAI_API_KEY not set - skipping Concept embedding (vector index will stay empty).')
    print('\n=== Verification: Layer-B node/edge counts ===')
    with driver.session() as session:
        for label in LAYER_B_NODE_LABELS:
            c = session.run(f'MATCH (n:{label}) RETURN count(n) AS c').single()['c']
            print(f'{label}: {c}')
        print('(text-supported, verbatim span + gate + judge)')
        for rel in LAYER_B_REL_TYPES:
            c = session.run(f'MATCH ()-[r:{rel}]->() RETURN count(r) AS c').single()['c']
            print(f'{rel}: {c}')
        print("(structural, derivation='structural' - graph-structure provenance, NOT a text claim)")
        for rel in STRUCTURAL_REL_TYPES:
            c = session.run(f'MATCH ()-[r:{rel}]->() RETURN count(r) AS c').single()['c']
            print(f'{rel}: {c}')
        print("\n=== Sanity query: 'coupling' neighbors by edge type ===")
        result = session.run("\n            MATCH (c) WHERE toLower(c.name) = 'coupling' AND\n                  (c:Concept OR c:Definition OR c:Principle OR c:Technique OR c:Artifact)\n            OPTIONAL MATCH (c)-[:HAS_PROVENANCE]->(prov:Provenance)\n            OPTIONAL MATCH (prov)-[:FROM_NODE]->(layerA) WHERE layerA:Topic OR layerA:Subtopic\n            RETURN labels(c) AS labels, c.name AS name,\n                   collect(DISTINCT prov.source_text_span) AS spans,\n                   collect(DISTINCT prov.page) AS pages,\n                   collect(DISTINCT layerA.breadcrumb) AS source_sections\n            ")
        for record in result:
            print(dict(record))
        print('\nNeighbors (edge type shown per neighbor, direction-agnostic):')
        result = session.run("\n            MATCH (c) WHERE toLower(c.name) = 'coupling' AND\n                  (c:Concept OR c:Definition OR c:Principle OR c:Technique OR c:Artifact)\n            MATCH (c)-[r:RELATED_TO|IMPROVES|CO_LOCATED|SEQUENCE_PRECEDES]-(neighbor)\n            RETURN type(r) AS edge_type, neighbor.name AS neighbor, labels(neighbor) AS neighbor_labels\n            ORDER BY edge_type, neighbor\n            ")
        for record in result:
            print(f"  [{record['edge_type']}] {record['neighbor']} {record['neighbor_labels']}")
    driver.close()
if __name__ == '__main__':
    main()
