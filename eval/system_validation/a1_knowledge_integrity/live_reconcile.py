"""Read-only reconciliation of the live Neo4j graph with frozen local artifacts."""
from __future__ import annotations
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse
from dotenv import dotenv_values
from neo4j import GraphDatabase, READ_ACCESS

def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]

def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

def expected(repo: Path) -> dict:
    approved_path = repo / 'data/approved_for_neo4j.jsonl'
    structural_path = repo / 'data/structural_edges.jsonl'
    approved = read_jsonl(approved_path)
    nodes = [r for r in approved if 'canonical_id' in r and 'from_canonical_id' not in r]
    ids = {r['canonical_id'] for r in nodes}
    provenance_ids = {f"{r['canonical_id']}::prov{i:02d}" for r in nodes for i, _ in enumerate(r.get('provenance', []))}
    semantic = {(r['type'].upper(), r['from_canonical_id'], r['to_canonical_id'], r.get('page'), r.get('source_text_span')) for r in approved if 'from_canonical_id' in r and r['from_canonical_id'] in ids and (r['to_canonical_id'] in ids)}
    structural_rows = read_jsonl(structural_path)
    structural = {(r['type'], r['from_canonical_id'], r['to_canonical_id'], r.get('granularity')) for r in structural_rows}
    return {'node_ids': ids, 'provenance_ids': provenance_ids, 'semantic_keys': semantic, 'structural_keys': structural, 'input_hashes': {'data/approved_for_neo4j.jsonl': sha256(approved_path), 'data/structural_edges.jsonl': sha256(structural_path)}}

def compare_sets(expected_values: set, actual_values: set) -> dict:
    missing = sorted(expected_values - actual_values, key=str)
    unexpected = sorted(actual_values - expected_values, key=str)
    return {'expected': len(expected_values), 'actual': len(actual_values), 'matched': len(expected_values & actual_values), 'missing_count': len(missing), 'unexpected_count': len(unexpected), 'missing_sample': missing[:10], 'unexpected_sample': unexpected[:10], 'exact': not missing and (not unexpected)}

def query_live(config: dict[str, str]) -> dict:
    uri = config['NEO4J_URI']
    auth = (config['NEO4J_USER'], config['NEO4J_PASSWORD'])
    database = config.get('NEO4J_DATABASE') or None
    driver = GraphDatabase.driver(uri, auth=auth)
    driver.verify_connectivity()
    try:
        with driver.session(database=database, default_access_mode=READ_ACCESS) as session:

            def data(query: str, **params):
                return session.run(query, **params).data()
            node_rows = data('MATCH (n) UNWIND labels(n) AS label RETURN label, count(*) AS n ORDER BY label')
            rel_rows = data('MATCH ()-[r]->() RETURN type(r) AS type, count(*) AS n ORDER BY type')
            domain_ids = {r['id'] for r in data("MATCH (n) WHERE n.id STARTS WITH 'CONCEPT::' RETURN n.id AS id")}
            provenance_ids = {r['id'] for r in data('MATCH (p:Provenance) RETURN p.id AS id')}
            semantic_keys = {(r['type'], r['from_id'], r['to_id'], r.get('page'), r.get('span')) for r in data("MATCH (a)-[r]->(b) WHERE type(r) IN ['RELATED_TO','IMPROVES'] RETURN type(r) AS type, a.id AS from_id, b.id AS to_id, r.page AS page, r.source_text_span AS span")}
            structural_keys = {(r['type'], r['from_id'], r['to_id'], r.get('granularity')) for r in data("MATCH (a)-[r]->(b) WHERE type(r) IN ['CO_LOCATED','SEQUENCE_PRECEDES'] RETURN type(r) AS type, a.id AS from_id, b.id AS to_id, r.granularity AS granularity")}
            missing_provenance = data("MATCH (n) WHERE n.id STARTS WITH 'CONCEPT::' AND NOT (n)-[:HAS_PROVENANCE]->(:Provenance) RETURN count(n) AS n")[0]['n']
            indexes = data('SHOW VECTOR INDEXES YIELD name, state, populationPercent, labelsOrTypes, properties, options RETURN name, state, populationPercent, labelsOrTypes, properties, options')
            return {'node_labels': {r['label']: r['n'] for r in node_rows}, 'relationship_types': {r['type']: r['n'] for r in rel_rows}, 'domain_ids': domain_ids, 'provenance_ids': provenance_ids, 'semantic_keys': semantic_keys, 'structural_keys': structural_keys, 'domain_nodes_without_provenance': missing_provenance, 'vector_indexes': indexes, 'server_agent': driver.get_server_info().agent}
    finally:
        driver.close()

def serializable(value):
    if isinstance(value, dict):
        return {str(k): serializable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [serializable(v) for v in value]
    return value

def reconcile(repo: Path, env_file: Path) -> dict:
    config = {k: str(v) for k, v in dotenv_values(env_file).items() if v is not None}
    required = ['NEO4J_URI', 'NEO4J_USER', 'NEO4J_PASSWORD']
    missing = [key for key in required if not config.get(key)]
    if missing:
        raise RuntimeError(f'Missing Neo4j settings in {env_file}: {missing}')
    exp = expected(repo)
    live = query_live(config)
    comparison = {'nodes': compare_sets(exp['node_ids'], live['domain_ids']), 'provenance': compare_sets(exp['provenance_ids'], live['provenance_ids']), 'semantic_relations': compare_sets(exp['semantic_keys'], live['semantic_keys']), 'structural_relations': compare_sets(exp['structural_keys'], live['structural_keys'])}
    vector_indexes = []
    for index in live['vector_indexes']:
        options = index.get('options') or {}
        config_block = options.get('indexConfig') or {}
        vector_indexes.append({'name': index.get('name'), 'state': index.get('state'), 'population_percent': index.get('populationPercent'), 'labels_or_types': index.get('labelsOrTypes'), 'properties': index.get('properties'), 'dimensions': config_block.get('vector.dimensions'), 'similarity': config_block.get('vector.similarity_function')})
    parsed = urlparse(config['NEO4J_URI'])
    return {'reconciliation_version': 'a1-live-readonly-v1', 'access_mode': 'READ_ACCESS', 'target': {'scheme': parsed.scheme, 'host': parsed.hostname, 'database': config.get('NEO4J_DATABASE') or 'default'}, 'server_agent': live['server_agent'], 'local_input_hashes': exp['input_hashes'], 'comparison': comparison, 'live_counts': {'node_labels': live['node_labels'], 'relationship_types': live['relationship_types'], 'domain_nodes_without_provenance': live['domain_nodes_without_provenance']}, 'vector_indexes': vector_indexes, 'exact_frozen_match': all((item['exact'] for item in comparison.values())), 'credentials_recorded': False}

def render(result: dict) -> str:
    rows = []
    for name, item in result['comparison'].items():
        rows.append(f"| {name.replace('_', ' ').title()} | {item['expected']} | {item['actual']} | {item['missing_count']} | {item['unexpected_count']} | {('Yes' if item['exact'] else 'No')} |")
    rels = result['live_counts']['relationship_types']
    indexes = result['vector_indexes']
    index_text = '\n'.join((f"- `{i['name']}`: state={i['state']}, population={i['population_percent']}%, dimensions={i['dimensions']}, similarity={i['similarity']}" for i in indexes)) or '- No vector indexes reported.'
    return f"# Live Neo4j Read-Only Reconciliation\n\nTarget: `{result['target']['scheme']}://{result['target']['host']}`  \nAccess mode: `{result['access_mode']}`\n\n| Artifact | Expected | Live | Missing | Unexpected | Exact |\n|---|---:|---:|---:|---:|---|\n{chr(10).join(rows)}\n\nOverall exact frozen match: **{('yes' if result['exact_frozen_match'] else 'no')}**.\n\nThe live database has **{result['live_counts']['domain_nodes_without_provenance']}**\nLayer-B domain nodes without a `HAS_PROVENANCE` edge.\n\n## Live relationship counts\n\n{chr(10).join((f'- `{name}`: {count}' for name, count in sorted(rels.items())))}\n\n## Vector indexes\n\n{index_text}\n\nNo credentials were written to the artifacts, and every database session used\nNeo4j `READ_ACCESS`.\n"

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument('--env-file', type=Path, default=Path('.env.render-staging'))
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parent / 'artifacts')
    args = parser.parse_args()
    result = reconcile(args.repo.resolve(), (args.repo / args.env_file).resolve() if not args.env_file.is_absolute() else args.env_file)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / 'live_reconciliation.json').write_text(json.dumps(serializable(result), indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    (args.output / 'LIVE_RECONCILIATION.md').write_text(render(result), encoding='utf-8')
    print(json.dumps({'exact_frozen_match': result['exact_frozen_match'], 'comparison': result['comparison'], 'target': result['target']}, indent=2, default=str))
if __name__ == '__main__':
    main()
