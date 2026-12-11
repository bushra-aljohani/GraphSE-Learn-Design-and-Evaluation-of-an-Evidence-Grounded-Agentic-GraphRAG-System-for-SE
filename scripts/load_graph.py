"""
Load the SWEBOK v4 structural graph into Neo4j.

Runs graph/schema.cypher then graph/structure.cypher (in that order) using
credentials from .env, then runs the Phase-1 acceptance sanity queries and
prints + records node/edge counts.

Usage:
    python scripts/load_graph.py
"""
import os
import sys
from pathlib import Path
REPO_ROOT = Path(__file__).resolve().parent.parent
try:
    from dotenv import load_dotenv
    load_dotenv(REPO_ROOT / '.env')
except ImportError:
    print('NOTE: python-dotenv not installed; reading env vars directly.', file=sys.stderr)
try:
    from neo4j import GraphDatabase
except ImportError:
    print("ERROR: the 'neo4j' package is not installed. Run: pip install neo4j", file=sys.stderr)
    sys.exit(1)

def split_statements(cypher_text: str):
    """Split a .cypher file into individual statements. Our generator always
    terminates a statement with ';' at end-of-line, so splitting on ';\\n' is
    safe even though string literals in the data may contain other
    punctuation."""
    statements = []
    for chunk in cypher_text.split(';\n'):
        chunk = chunk.strip()
        if not chunk:
            continue
        lines = [ln for ln in chunk.splitlines() if not ln.strip().startswith('//')]
        stmt = '\n'.join(lines).strip()
        if stmt:
            statements.append(stmt)
    return statements

def run_cypher_file(session, path: Path, label: str):
    text = path.read_text(encoding='utf-8')
    statements = split_statements(text)
    print(f'--- {label}: {len(statements)} statements from {path.name} ---')
    for i, stmt in enumerate(statements, start=1):
        try:
            session.run(stmt).consume()
        except Exception as exc:
            print(f'FAILED statement {i}/{len(statements)} in {path.name}:', file=sys.stderr)
            print(stmt[:500], file=sys.stderr)
            raise exc
    print(f'--- {label}: done ---')

def main():
    uri = os.environ.get('NEO4J_URI')
    user = os.environ.get('NEO4J_USER')
    password = os.environ.get('NEO4J_PASSWORD')
    if not all([uri, user, password]):
        print('ERROR: NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD must be set (see .env.example).', file=sys.stderr)
        sys.exit(1)
    schema_path = REPO_ROOT / 'graph' / 'schema.cypher'
    structure_path = REPO_ROOT / 'graph' / 'structure.cypher'
    if not schema_path.exists() or not structure_path.exists():
        print('ERROR: graph/schema.cypher and graph/structure.cypher must exist. Run ingestion/parse_swebok.py then scripts/generate_cypher.py first.', file=sys.stderr)
        sys.exit(1)
    try:
        driver = GraphDatabase.driver(uri, auth=(user, password))
        driver.verify_connectivity()
    except Exception as exc:
        print(f'ERROR: could not connect to Neo4j at {uri}: {exc}', file=sys.stderr)
        sys.exit(1)
    with driver.session() as session:
        run_cypher_file(session, schema_path, 'schema')
        run_cypher_file(session, structure_path, 'structure')
        print('\n=== Verification: node/edge counts ===')
        counts = {}
        for label in ['KnowledgeArea', 'Topic', 'Subtopic', 'Source']:
            result = session.run(f'MATCH (n:{label}) RETURN count(n) AS c')
            counts[label] = result.single()['c']
        for rel in ['HAS_TOPIC', 'HAS_SUBTOPIC', 'PRECEDES', 'REFERENCES', 'CROSS_REF']:
            result = session.run(f'MATCH ()-[r:{rel}]->() RETURN count(r) AS c')
            counts[rel] = result.single()['c']
        for k, v in counts.items():
            print(f'{k}: {v}')
        print('\n=== Sanity query: Software Testing KA subtree ===')
        sanity = session.run("\n            MATCH (ka:KnowledgeArea {name: 'Software Testing'})-[:HAS_TOPIC]->(t:Topic)\n            OPTIONAL MATCH (t)-[:HAS_SUBTOPIC]->(s:Subtopic)\n            RETURN t.number AS topic_number, t.title AS topic, collect(s.title) AS subtopics\n            ORDER BY toInteger(t.number)\n            ")
        sanity_rows = []
        for record in sanity:
            row = dict(record)
            sanity_rows.append(row)
            print(f"{row['topic_number']}. {row['topic']}: {len(row['subtopics'])} subtopics")
    driver.close()
    status_path = REPO_ROOT / 'PROJECT_STATUS.md'
    if status_path.exists():
        content = status_path.read_text(encoding='utf-8')
        marker_start = '<!-- LOAD_GRAPH_COUNTS_START -->'
        marker_end = '<!-- LOAD_GRAPH_COUNTS_END -->'
        counts_block = [marker_start, '', '### Live Neo4j counts (from scripts/load_graph.py)', '']
        for k, v in counts.items():
            counts_block.append(f'- {k}: {v}')
        counts_block.append('')
        counts_block.append('Software Testing KA subtree (sanity query):')
        for row in sanity_rows:
            counts_block.append(f"- {row['topic_number']}. {row['topic']}: {len(row['subtopics'])} subtopics")
        counts_block.append('')
        counts_block.append(marker_end)
        new_block = '\n'.join(counts_block)
        if marker_start in content and marker_end in content:
            pre = content.split(marker_start)[0]
            post = content.split(marker_end)[1]
            content = pre + new_block + post
        else:
            content = content.rstrip() + '\n\n' + new_block + '\n'
        status_path.write_text(content, encoding='utf-8')
        print(f'\nUpdated {status_path} with live Neo4j counts.')
if __name__ == '__main__':
    main()
