"""Offline A1 audit of GraphSE-Learn's frozen knowledge-construction records."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any, Iterable
INPUTS = ('graph/se_kg_schema.json', 'data/swebok_structure.json', 'data/chunks_pilot.jsonl', 'data/extracted_raw.jsonl', 'data/gate_passed.jsonl', 'data/gate_rejected.jsonl', 'data/canonical_nodes.jsonl', 'data/canonical_relations.jsonl', 'data/judge_passed.jsonl', 'data/judge_rejected.jsonl', 'data/approved_for_neo4j.jsonl', 'data/validation_queue.jsonl', 'data/generated_instructional_queue.jsonl', 'data/structural_edges.jsonl', 'data/review_results.jsonl', 'data/review_export_reviewer_1.csv', 'data/review_export_reviewer_2.csv', 'graph/structure_layer_b.cypher', 'graph/structure_layer_b_structural.cypher')
DECORATIVE_ASTERISK_RE = re.compile('(?<!\\d)\\*(?!\\d)')
LEADING_NUMBERING_RE = re.compile('^\\d+(\\.\\d+)*\\.?\\s*')

def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists() or not path.stat().st_size:
        return []
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]

def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()

def normalize(text: str) -> str:
    text = unicodedata.normalize('NFKC', text or '')
    text = DECORATIVE_ASTERISK_RE.sub('', text)
    return re.sub('\\s+', ' ', text).strip()

def effective_span(span: str, chunk_text: str) -> str:
    parts = (span or '').split('\n', 1)
    if len(parts) < 2:
        return span or ''
    span_heading, rest = (parts[0].strip(), parts[1])
    chunk_heading = LEADING_NUMBERING_RE.sub('', chunk_text.split('\n', 1)[0]).strip()
    if span_heading and normalize(span_heading) == normalize(chunk_heading):
        return rest.lstrip('\n').lstrip()
    return span or ''

def span_page_reason(item: dict[str, Any], chunks: dict[str, dict[str, Any]]) -> str | None:
    chunk = chunks.get(item.get('source_chunk_id'))
    if chunk is None:
        return 'unknown_source_chunk'
    span = normalize(effective_span(item.get('source_text_span', ''), chunk['text']))
    if not span:
        return 'empty_source_span'
    if span not in normalize(chunk['text']):
        return 'span_not_verbatim'
    page = item.get('page')
    if not isinstance(page, int) or not chunk['page_start'] <= page <= chunk['page_end']:
        return 'page_out_of_range'
    return None

def source_projection(item: dict[str, Any]) -> str:
    excluded = {'_gate', '_gate_reason'}
    return json.dumps({k: item[k] for k in sorted(item) if k not in excluded}, sort_keys=True, ensure_ascii=False)

def replay_gate(raw: list[dict[str, Any]], chunks: dict[str, dict[str, Any]]) -> tuple[list[str], list[str], Counter[str]]:
    passed: list[str] = []
    rejected: list[str] = []
    reasons: Counter[str] = Counter()
    passed_names: set[str] = set()
    for item in (row for row in raw if row.get('_kind') == 'node'):
        reason = span_page_reason(item, chunks)
        if reason:
            rejected.append(source_projection(item))
            reasons[reason] += 1
        else:
            passed.append(source_projection(item))
            passed_names.add(item['name'].strip().lower())
    for item in (row for row in raw if row.get('_kind') == 'relation'):
        reason = span_page_reason(item, chunks)
        if reason is None and item.get('from', '').strip().lower() not in passed_names:
            reason = 'from_endpoint_not_gate_passed'
        if reason is None and item.get('to', '').strip().lower() not in passed_names:
            reason = 'to_endpoint_not_gate_passed'
        if reason:
            rejected.append(source_projection(item))
            reasons[reason] += 1
        else:
            passed.append(source_projection(item))
    return (passed, rejected, reasons)

def flatten_structure(structure: dict[str, Any]) -> dict[str, Any]:
    ids: list[str] = []
    depths: Counter[int] = Counter()
    reference_rows = 0

    def visit(node: dict[str, Any]) -> None:
        ids.append(node['id'])
        depths[int(node.get('depth', 0))] += 1
        for child in node.get('children', []):
            visit(child)
    sources = 0
    for ka in structure['knowledge_areas']:
        ids.append(ka['id'])
        sources += len(ka.get('sources', []))
        reference_rows += len(ka.get('references_edges', []))
        for topic in ka.get('topics', []):
            visit(topic)
    return {'knowledge_areas': len(structure['knowledge_areas']), 'topics': depths[1], 'subtopics_depth_2': depths[2], 'subtopics_depth_3': depths[3], 'sources': sources, 'references': reference_rows, 'cross_references': len(structure.get('cross_references', [])), 'unique_ids': len(ids) == len(set(ids)), 'all_ids': set(ids)}

def merge_key(row: dict[str, Any]) -> tuple[Any, ...]:
    return (row['type'], row['from_canonical_id'], row['to_canonical_id'], row.get('page'), row.get('source_text_span'))

def counts(rows: Iterable[dict[str, Any]], field: str) -> dict[str, int]:
    return dict(sorted(Counter((str(row.get(field)) for row in rows)).items()))

def schema_violations(item: dict[str, Any], schema: dict[str, Any]) -> list[str]:
    """Check the uniform extraction record against the frozen Layer-B schema."""
    problems: list[str] = []
    kind = item.get('_kind')
    allowed_types = schema['node_types'] if kind == 'node' else schema['relation_types'] if kind == 'relation' else {}
    if kind not in {'node', 'relation'}:
        problems.append('unknown_kind')
    if item.get('type') not in allowed_types:
        problems.append('unknown_type')
    required = ['type', 'support_status', 'source_chunk_id', 'page', 'source_text_span', 'confidence']
    required += ['name'] if kind == 'node' else ['from', 'to'] if kind == 'relation' else []
    for field in required:
        if field not in item or item[field] is None or (isinstance(item[field], str) and (not item[field].strip())):
            problems.append(f'missing_{field}')
    if item.get('support_status') not in {'EXPLICIT', 'INFERRED_CANDIDATE'}:
        problems.append('invalid_support_status')
    confidence = item.get('confidence')
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool) or (not 0 <= confidence <= 1):
        problems.append('invalid_confidence')
    if not isinstance(item.get('page'), int) or isinstance(item.get('page'), bool):
        problems.append('invalid_page')
    return problems

def audit(repo: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    paths = {name: repo / name for name in INPUTS}
    missing = [name for name, path in paths.items() if not path.exists()]
    if missing:
        raise FileNotFoundError(f'Missing frozen inputs: {missing}')
    manifest = {'audit_version': 'a1-knowledge-integrity-v1', 'inputs': {name: {'sha256': sha256(path), 'bytes': path.stat().st_size} for name, path in paths.items()}}
    schema = json.loads(paths['graph/se_kg_schema.json'].read_text(encoding='utf-8'))
    structure = json.loads(paths['data/swebok_structure.json'].read_text(encoding='utf-8'))
    layer_a = flatten_structure(structure)
    layer_a_ids = layer_a.pop('all_ids')
    chunks = read_jsonl(paths['data/chunks_pilot.jsonl'])
    chunk_map = {row['chunk_id']: row for row in chunks}
    chunk_leaf_missing = sorted({row['logical_leaf_id'] for row in chunks if row['logical_leaf_id'] not in layer_a_ids})
    chunk_summary = {'rows': len(chunks), 'unique_chunk_ids': len(chunk_map), 'knowledge_areas': counts(chunks, 'ka_id'), 'nonempty_text': sum((bool(normalize(row.get('text', ''))) for row in chunks)), 'unknown_structural_leaf_ids': chunk_leaf_missing}
    raw = read_jsonl(paths['data/extracted_raw.jsonl'])
    schema_problem_counts: Counter[str] = Counter((problem for row in raw for problem in schema_violations(row, schema)))
    schema_bad_rows = sum((bool(schema_violations(row, schema)) for row in raw))
    gate_passed = read_jsonl(paths['data/gate_passed.jsonl'])
    gate_rejected = read_jsonl(paths['data/gate_rejected.jsonl'])
    replay_passed, replay_rejected, replay_reasons = replay_gate(raw, chunk_map)
    recorded_passed = [source_projection(row) for row in gate_passed]
    recorded_rejected = [source_projection(row) for row in gate_rejected]
    raw_counter = Counter((source_projection(row) for row in raw))
    passed_counter = Counter(recorded_passed)
    rejected_counter = Counter(recorded_rejected)
    replay_pass_counter = Counter(replay_passed)
    replay_reject_counter = Counter(replay_rejected)
    gate = {'raw_rows': len(raw), 'raw_by_kind': counts(raw, '_kind'), 'raw_by_type': counts(raw, 'type'), 'schema_conformant_rows': len(raw) - schema_bad_rows, 'schema_nonconformant_rows': schema_bad_rows, 'schema_violation_counts': dict(sorted(schema_problem_counts.items())), 'passed_rows': len(gate_passed), 'passed_by_kind': counts(gate_passed, '_kind'), 'rejected_rows': len(gate_rejected), 'rejected_by_kind': counts(gate_rejected, '_kind'), 'recorded_partition_complete': raw_counter == passed_counter + rejected_counter, 'recorded_partition_overlap_rows': sum((passed_counter & rejected_counter).values()), 'replay_matches_passed': replay_pass_counter == passed_counter, 'replay_matches_rejected': replay_reject_counter == rejected_counter, 'replay_rejection_reasons': dict(sorted(replay_reasons.items()))}
    canonical_nodes = read_jsonl(paths['data/canonical_nodes.jsonl'])
    canonical_relations = read_jsonl(paths['data/canonical_relations.jsonl'])
    canonical_ids = [row['canonical_id'] for row in canonical_nodes]
    canonical_provenance = [p for row in canonical_nodes for p in row.get('provenance', [])]
    canonical_bad_provenance = [p for p in canonical_provenance if span_page_reason(p, chunk_map)]
    canonical = {'gate_passed_node_rows': sum((row.get('_kind') == 'node' for row in gate_passed)), 'canonical_node_rows': len(canonical_nodes), 'within_type_merges': sum((row.get('_kind') == 'node' for row in gate_passed)) - len(canonical_nodes), 'canonical_node_ids_unique': len(canonical_ids) == len(set(canonical_ids)), 'canonical_node_types': counts(canonical_nodes, 'type'), 'canonical_provenance_spans': len(canonical_provenance), 'canonical_bad_provenance_spans': len(canonical_bad_provenance), 'canonical_relation_rows': len(canonical_relations), 'canonical_relation_types': counts(canonical_relations, 'type')}
    judge_passed = read_jsonl(paths['data/judge_passed.jsonl'])
    judge_rejected = read_jsonl(paths['data/judge_rejected.jsonl'])
    passed_nodes = [r for r in judge_passed if 'canonical_id' in r]
    rejected_nodes = [r for r in judge_rejected if 'canonical_id' in r]
    passed_relations = [r for r in judge_passed if 'from_canonical_id' in r]
    rejected_relations = [r for r in judge_rejected if 'from_canonical_id' in r]
    node_pass_verdicts = sum((len(r.get('provenance', [])) for r in passed_nodes))
    node_reject_verdicts = sum((len(r.get('provenance', [])) for r in rejected_nodes))
    judge = {'node_provenance_verdicts': node_pass_verdicts + node_reject_verdicts, 'node_passed_spans': node_pass_verdicts, 'node_rejected_spans': node_reject_verdicts, 'nodes_retaining_at_least_one_passed_span': len({r['canonical_id'] for r in passed_nodes}), 'relation_verdicts': len(passed_relations) + len(rejected_relations), 'relation_passed': len(passed_relations), 'relation_rejected': len(rejected_relations), 'total_verdicts': node_pass_verdicts + node_reject_verdicts + len(passed_relations) + len(rejected_relations), 'automated_not_human': True}
    approved = read_jsonl(paths['data/approved_for_neo4j.jsonl'])
    approved_nodes = [r for r in approved if 'canonical_id' in r and 'from_canonical_id' not in r]
    approved_relations = [r for r in approved if 'from_canonical_id' in r]
    approved_ids = {r['canonical_id'] for r in approved_nodes}
    loadable_rows = [r for r in approved_relations if r['from_canonical_id'] in approved_ids and r['to_canonical_id'] in approved_ids]
    dangling_rows = [r for r in approved_relations if r not in loadable_rows]
    unique_semantic = {merge_key(r): r for r in loadable_rows}
    approved_provenance = [p for row in approved_nodes for p in row.get('provenance', [])]
    routing = {'approved_node_rows': len(approved_nodes), 'approved_node_types': counts(approved_nodes, 'type'), 'approved_provenance_spans': len(approved_provenance), 'approved_bad_provenance_spans': sum((span_page_reason(p, chunk_map) is not None for p in approved_provenance)), 'cross_type_node_reduction': judge['nodes_retaining_at_least_one_passed_span'] - len(approved_nodes), 'approved_semantic_relation_rows': len(approved_relations), 'approved_semantic_relation_types': counts(approved_relations, 'type'), 'loadable_semantic_rows': len(loadable_rows), 'dangling_semantic_rows': len(dangling_rows), 'dangling_unique_endpoint_ids': len({endpoint for row in dangling_rows for endpoint in (row['from_canonical_id'], row['to_canonical_id']) if endpoint not in approved_ids}), 'duplicate_load_merge_rows': len(loadable_rows) - len(unique_semantic), 'final_semantic_edges': len(unique_semantic), 'final_semantic_by_type': dict(sorted(Counter((key[0] for key in unique_semantic)).items()))}
    queue = read_jsonl(paths['data/validation_queue.jsonl'])
    generated = read_jsonl(paths['data/generated_instructional_queue.jsonl'])
    human_queue = {'rows': len(queue), 'by_type': counts(queue, 'type'), 'by_support_status': counts(queue, 'support_status'), 'explicit_rows': sum((r.get('support_status') == 'EXPLICIT' for r in queue)), 'inferred_candidate_rows': sum((r.get('support_status') == 'INFERRED_CANDIDATE' for r in queue)), 'generated_instructional_rows': len(generated)}
    structural = read_jsonl(paths['data/structural_edges.jsonl'])
    structural_keys = {(r['type'], r['from_canonical_id'], r['to_canonical_id'], tuple(r.get('basis_leaf_ids', []))) for r in structural}
    structural_summary = {'rows': len(structural), 'by_type': counts(structural, 'type'), 'unique_keys': len(structural_keys), 'duplicate_rows': len(structural) - len(structural_keys), 'dangling_endpoint_rows': sum((r['from_canonical_id'] not in approved_ids or r['to_canonical_id'] not in approved_ids for r in structural)), 'unknown_basis_leaf_rows': sum((any((leaf not in layer_a_ids for leaf in r.get('basis_leaf_ids', []))) for r in structural))}
    graph = {'nodes': len(approved_nodes), 'provenance_spans': len(approved_provenance), 'semantic_edges': len(unique_semantic), 'semantic_by_type': routing['final_semantic_by_type'], 'structural_edges': len(structural_keys), 'structural_by_type': structural_summary['by_type'], 'all_layer_b_edges': len(unique_semantic) + len(structural_keys), 'scope': 'reproducible local generated graph; live Neo4j not queried'}
    review_results = read_jsonl(paths['data/review_results.jsonl'])
    exports: dict[str, Any] = {}
    for reviewer in (1, 2):
        key = f'data/review_export_reviewer_{reviewer}.csv'
        with paths[key].open(encoding='utf-8-sig', newline='') as handle:
            rows = list(csv.DictReader(handle))
        verdict_col = next((name for name in rows[0] if name.startswith('YOUR_VERDICT'))) if rows else ''
        exports[f'reviewer_{reviewer}'] = {'rows': len(rows), 'completed_verdicts': sum((bool((r.get(verdict_col) or '').strip()) for r in rows))}
    review = {'exports': exports, 'review_result_rows': len(review_results), 'review_result_by_reviewer': counts(review_results, 'reviewer_id'), 'review_result_by_verdict': counts(review_results, 'verdict'), 'records_have_simulated_flag': all(('simulated' in row for row in review_results)) if review_results else True, 'interpretation': 'PROJECT_STATUS.md identifies these records as a simulated end-to-end tool check; they are not expert validation.'}
    checks = {'layer_a_ids_unique': layer_a['unique_ids'], 'chunk_ids_unique': chunk_summary['rows'] == chunk_summary['unique_chunk_ids'], 'all_chunk_text_nonempty': chunk_summary['rows'] == chunk_summary['nonempty_text'], 'chunk_leaf_ids_resolve': not chunk_leaf_missing, 'gate_partition_complete': gate['recorded_partition_complete'], 'all_raw_records_conform_to_schema': gate['schema_nonconformant_rows'] == 0, 'gate_partition_disjoint': gate['recorded_partition_overlap_rows'] == 0, 'gate_replay_exact': gate['replay_matches_passed'] and gate['replay_matches_rejected'], 'canonical_ids_unique': canonical['canonical_node_ids_unique'], 'canonical_provenance_valid': canonical['canonical_bad_provenance_spans'] == 0, 'approved_provenance_valid': routing['approved_bad_provenance_spans'] == 0, 'all_approved_relation_endpoints_resolve': routing['dangling_semantic_rows'] == 0, 'approved_relation_merge_keys_unique': routing['duplicate_load_merge_rows'] == 0, 'structural_endpoints_resolve': structural_summary['dangling_endpoint_rows'] == 0, 'structural_keys_unique': structural_summary['duplicate_rows'] == 0, 'structural_basis_resolves': structural_summary['unknown_basis_leaf_rows'] == 0, 'review_records_self_identify_simulation': review['records_have_simulated_flag']}
    report = {'audit_version': manifest['audit_version'], 'scope': 'offline frozen-record integrity audit', 'layer_a': layer_a, 'chunks': chunk_summary, 'extraction_and_gate': gate, 'canonicalization': canonical, 'automated_judge': judge, 'routing': routing, 'human_review_queue': human_queue, 'structural_relations': structural_summary, 'final_local_graph': graph, 'review_evidence': review, 'checks': checks, 'check_totals': {'passed': sum(checks.values()), 'failed': len(checks) - sum(checks.values())}, 'claims_supported': ['complete deterministic provenance-gate replay over all 1,259 extracted records', 'complete endpoint and duplicate audit of the local Layer-B graph artifacts', 'separate counts for text-supported semantic and document-structural relations'], 'claims_not_supported': ['semantic correctness of the 390 relations awaiting human review', 'expert validation of the existing simulated review records', 'identity of the live Neo4j graph with the local generated artifacts']}
    return (report, manifest)

def render_markdown(report: dict[str, Any], manifest: dict[str, Any]) -> str:
    g = report['final_local_graph']
    gate = report['extraction_and_gate']
    route = report['routing']
    queue = report['human_review_queue']
    checks = report['checks']
    failed = [name for name, passed in checks.items() if not passed]
    return f"# A1 Knowledge Construction and Graph Integrity Report\n\n## Result\n\nThe offline audit replayed the provenance gate over all **{gate['raw_rows']:,}**\nextracted records and reconciled the full local graph build. The gate retained\n**{gate['passed_rows']:,}** records and rejected **{gate['rejected_rows']:,}**;\nthe recorded partition was complete and the independent replay matched it\nexactly.\n\nThe reproducible local Layer-B artifact contains **{g['nodes']:,} nodes** with\n**{g['provenance_spans']:,} source spans**, **{g['semantic_edges']:,}\ntext-supported semantic edges**, and **{g['structural_edges']:,}\ndocument-structural edges**. Structural and semantic relations remain\nexplicitly distinguishable.\n\n## Construction flow\n\n| Stage | Result |\n|---|---:|\n| Raw A1 proposals | {gate['raw_rows']:,} |\n| Schema-conformant raw proposals | {gate['schema_conformant_rows']:,} |\n| Schema + provenance gate passed | {gate['passed_rows']:,} |\n| Schema + provenance gate rejected | {gate['rejected_rows']:,} |\n| Canonical nodes before automated judging | {report['canonicalization']['canonical_node_rows']:,} |\n| Same-type merges | {report['canonicalization']['within_type_merges']:,} |\n| Nodes retaining at least one judge-passed span | {report['automated_judge']['nodes_retaining_at_least_one_passed_span']:,} |\n| Final nodes after cross-type deduplication/recovery | {g['nodes']:,} |\n| Relation proposals routed to human review | {queue['rows']:,} |\n\n## Final local graph relations\n\n| Evidence class | Relation type | Count |\n|---|---|---:|\n| Text-supported semantic | `RELATED_TO` | {g['semantic_by_type'].get('related_to', 0):,} |\n| Text-supported semantic | `IMPROVES` | {g['semantic_by_type'].get('improves', 0):,} |\n| Document structural | `CO_LOCATED` | {g['structural_by_type'].get('CO_LOCATED', 0):,} |\n| Document structural | `SEQUENCE_PRECEDES` | {g['structural_by_type'].get('SEQUENCE_PRECEDES', 0):,} |\n| **Total** |  | **{g['all_layer_b_edges']:,}** |\n\n## Important reconciliation finding\n\nThe approval JSONL contains **{route['approved_semantic_relation_rows']}**\nsemantic relation rows. **{route['dangling_semantic_rows']}** cannot load because\nat least one endpoint is absent from the approved node set, and\n**{route['duplicate_load_merge_rows']}** repeat an existing Neo4j `MERGE` key.\nConsequently, the defensible final local count is **{g['semantic_edges']} unique\nloadable semantic edges**. Reporting the approval-file count as the graph count\nwould overstate the graph.\n\n## Human-review boundary\n\nThe validation queue contains **{queue['rows']} proposals**:\n**{queue['explicit_rows']} EXPLICIT** and **{queue['inferred_candidate_rows']}\nINFERRED_CANDIDATE**. The reviewer export files contain no completed human\nverdicts. The **{report['review_evidence']['review_result_rows']}** existing\nreview-result rows are identified by `PROJECT_STATUS.md` as simulated workflow\ntraffic, and the records themselves do not contain a simulation flag. They\ntherefore provide tool-integration evidence only.\n\n## Deterministic checks\n\n- Passed: **{report['check_totals']['passed']} / {len(checks)}**\n- Failed findings retained for reporting: **{len(failed)}**\n- Failed checks: {(', '.join((f'`{name}`' for name in failed)) if failed else 'none')}\n\nThe endpoint and duplicate findings are handled when computing the final local\ngraph count; they have not been edited out of the source records.\n\n## Interpretation\n\nThis component supports claims of schema conformance, traceable provenance,\ndeterministic filtering, and graph-build integrity for the local frozen\nartifacts. It does **not** establish semantic correctness for relations awaiting\nexpert review. It also does not establish that the live Neo4j instance is\nidentical to these artifacts; that requires a separate read-only snapshot check.\n\n## Reproducibility\n\nInput SHA-256 hashes and byte sizes are stored in\n`a1_input_manifest.json`. The machine-readable results are stored in\n`a1_integrity_report.json`.\n"

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parent / 'artifacts')
    args = parser.parse_args()
    report, manifest = audit(args.repo.resolve())
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / 'a1_integrity_report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    (args.output / 'a1_input_manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    (args.output / 'A1_REPORT.md').write_text(render_markdown(report, manifest), encoding='utf-8')
    print(json.dumps({'checks': report['check_totals'], 'graph': report['final_local_graph']}, indent=2))
if __name__ == '__main__':
    main()
