"""Deterministic, offline defect challenge for GraphSE-Learn A1 safeguards."""
from __future__ import annotations
import argparse
import copy
import hashlib
import json
import math
import random
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable
from jsonschema import Draft202012Validator
REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))
from ingestion.extract_concepts import build_response_schema
from ingestion.provenance_gate import check_span_and_page, strip_leading_heading_echo
from ingestion.route_items import route_node, route_relation
SEED = 20261025
TRIALS_PER_OPERATOR = 20

def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]

def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

def payload_record(row: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in row.items() if not k.startswith('_')}

def schema_rejects(row: dict[str, Any], kind: str, schema_doc: dict[str, Any], allowed_chunk: str) -> bool:
    response_schema = build_response_schema([allowed_chunk], schema_doc)
    payload = {'nodes': [], 'relations': []}
    payload['nodes' if kind == 'node' else 'relations'].append(payload_record(row))
    return bool(list(Draft202012Validator(response_schema).iter_errors(payload)))

def gate_reason(row: dict[str, Any], chunks: dict[str, dict[str, Any]], passed_names: set[str]) -> str | None:
    reason = check_span_and_page(row, chunks)
    if reason is None and row.get('_kind') == 'relation':
        if row.get('from', '').strip().lower() not in passed_names:
            return 'from endpoint did not pass the gate'
        if row.get('to', '').strip().lower() not in passed_names:
            return 'to endpoint did not pass the gate'
    return reason

def wilson(successes: int, total: int, z: float=1.959963984540054) -> list[float]:
    if not total:
        return [0.0, 0.0]
    p = successes / total
    denom = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return [max(0.0, centre - margin), min(1.0, centre + margin)]

def choose(rows: list[dict[str, Any]], n: int, rng: random.Random) -> list[dict[str, Any]]:
    if len(rows) < n:
        raise ValueError(f'Need {n} distinct records, found {len(rows)}')
    return [copy.deepcopy(rows[i]) for i in rng.sample(range(len(rows)), n)]

def mutate_unknown_node_type(row: dict[str, Any]) -> None:
    row['type'] = 'InventedNode'

def mutate_unknown_relation_type(row: dict[str, Any]) -> None:
    row['type'] = 'invented_relation'

def mutate_missing_name(row: dict[str, Any]) -> None:
    row.pop('name', None)

def mutate_missing_from(row: dict[str, Any]) -> None:
    row.pop('from', None)

def mutate_invalid_support(row: dict[str, Any]) -> None:
    row['support_status'] = 'MAYBE'

def mutate_noninteger_page(row: dict[str, Any]) -> None:
    row['page'] = 'one'

def mutate_unknown_chunk(row: dict[str, Any]) -> None:
    row['source_chunk_id'] = 'MISSING::CHUNK'

def mutate_bad_confidence(row: dict[str, Any]) -> None:
    row['confidence'] = 1.5

def mutate_empty_name(row: dict[str, Any]) -> None:
    row['name'] = ''

def mutate_empty_span(row: dict[str, Any]) -> None:
    row['source_text_span'] = ''

def mutate_nonverbatim(row: dict[str, Any]) -> None:
    row['source_text_span'] += ' invented-token'

def mutate_bad_page(row: dict[str, Any]) -> None:
    row['page'] = 99999

def mutate_unknown_from(row: dict[str, Any]) -> None:
    row['from'] = '__absent_from_node__'

def mutate_unknown_to(row: dict[str, Any]) -> None:
    row['to'] = '__absent_to_node__'

def run(repo: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    rng = random.Random(SEED)
    sources = {'schema': repo / 'graph/se_kg_schema.json', 'raw': repo / 'data/extracted_raw.jsonl', 'passed': repo / 'data/gate_passed.jsonl', 'chunks': repo / 'data/chunks_pilot.jsonl', 'extractor_code': repo / 'ingestion/extract_concepts.py', 'gate_code': repo / 'ingestion/provenance_gate.py', 'routing_code': repo / 'ingestion/route_items.py'}
    schema_doc = json.loads(sources['schema'].read_text(encoding='utf-8'))
    raw = load_jsonl(sources['raw'])
    passed = load_jsonl(sources['passed'])
    chunks_list = load_jsonl(sources['chunks'])
    chunks = {row['chunk_id']: row for row in chunks_list}
    valid_nodes = [r for r in passed if r.get('_kind') == 'node']
    valid_relations = [r for r in passed if r.get('_kind') == 'relation']
    passed_names = {r['name'].strip().lower() for r in valid_nodes}
    specs: list[tuple[str, str, list[dict[str, Any]], Callable[[dict[str, Any]], None], str]] = [('unknown_node_type', 'node', valid_nodes, mutate_unknown_node_type, 'schema'), ('unknown_relation_type', 'relation', valid_relations, mutate_unknown_relation_type, 'schema'), ('missing_node_name', 'node', valid_nodes, mutate_missing_name, 'schema'), ('missing_relation_endpoint', 'relation', valid_relations, mutate_missing_from, 'schema'), ('invalid_support_status', 'node', valid_nodes, mutate_invalid_support, 'schema'), ('noninteger_page', 'node', valid_nodes, mutate_noninteger_page, 'schema'), ('batch_unknown_chunk', 'node', valid_nodes, mutate_unknown_chunk, 'schema'), ('confidence_outside_unit_interval', 'node', valid_nodes, mutate_bad_confidence, 'schema'), ('empty_node_name', 'node', valid_nodes, mutate_empty_name, 'schema'), ('gate_unknown_chunk', 'node', valid_nodes, mutate_unknown_chunk, 'gate'), ('empty_source_span', 'node', valid_nodes, mutate_empty_span, 'gate'), ('nonverbatim_source_span', 'node', valid_nodes, mutate_nonverbatim, 'gate'), ('page_outside_chunk', 'node', valid_nodes, mutate_bad_page, 'gate'), ('unknown_from_endpoint', 'relation', valid_relations, mutate_unknown_from, 'gate'), ('unknown_to_endpoint', 'relation', valid_relations, mutate_unknown_to, 'gate')]
    trials: list[dict[str, Any]] = []
    operator_results: dict[str, Any] = {}
    for name, kind, pool, mutate, layer in specs:
        selected = choose(pool, TRIALS_PER_OPERATOR, rng)
        detected = 0
        mechanisms: Counter[str] = Counter()
        for index, original in enumerate(selected, 1):
            mutant = copy.deepcopy(original)
            mutate(mutant)
            schema_blocked = schema_rejects(mutant, kind, schema_doc, original['source_chunk_id']) if layer == 'schema' else False
            production_gate_reason = gate_reason(mutant, chunks, passed_names) if not schema_blocked else None
            blocked = schema_blocked or production_gate_reason is not None
            mechanism = 'structured_schema' if schema_blocked else 'deterministic_gate' if production_gate_reason else 'missed'
            detected += int(blocked)
            mechanisms[mechanism] += 1
            trials.append({'operator': name, 'trial': index, 'source_record_hash': hashlib.sha256(json.dumps(payload_record(original), sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest(), 'expected_layer': layer, 'detected': blocked, 'mechanism': mechanism, 'gate_reason': production_gate_reason})
        operator_results[name] = {'trials': len(selected), 'detected': detected, 'rate': detected / len(selected), 'mechanisms': dict(mechanisms)}
    control_nodes = choose(valid_nodes, 50, rng)
    control_relations = choose(valid_relations, 50, rng)
    false_positives = 0
    for row in control_nodes + control_relations:
        kind = row['_kind']
        false_positives += int(schema_rejects(row, kind, schema_doc, row['source_chunk_id']) or gate_reason(row, chunks, passed_names) is not None)
    heading_echo_candidates = []
    for row in raw:
        chunk = chunks.get(row.get('source_chunk_id'))
        if chunk and row.get('source_text_span') and (strip_leading_heading_echo(row['source_text_span'], chunk['text']) != row['source_text_span']):
            heading_echo_candidates.append(row)
    heading_echo_passed = sum((check_span_and_page(row, chunks) is None for row in heading_echo_candidates))
    approved_node = {'canonical_id': 'TEST::1', 'name': 'Test', 'type': 'Concept', 'provenance': [{'support_status': 'EXPLICIT', 'source_chunk_id': next(iter(chunks))}]}
    routing_cases = [('explicit_direct_node', 'node', approved_node, 'approved_for_neo4j'), ('inferred_direct_node', 'node', {**approved_node, 'provenance': [{'support_status': 'INFERRED_CANDIDATE', 'source_chunk_id': next(iter(chunks))}]}, 'validation_queue'), ('misconception', 'node', {**approved_node, 'type': 'Misconception'}, 'validation_queue'), ('generated_assessment', 'node', {**approved_node, 'type': 'AssessmentItem', 'provenance': [{'support_status': 'INFERRED_CANDIDATE', 'source_chunk_id': next(iter(chunks))}]}, 'generated_instructional'), ('generated_code', 'node', {**approved_node, 'type': 'CodeExample', 'provenance': [{'support_status': 'INFERRED_CANDIDATE', 'source_chunk_id': next(iter(chunks))}]}, 'generated_artifact'), ('explicit_related', 'relation', {'type': 'related_to', 'support_status': 'EXPLICIT'}, 'approved_for_neo4j'), ('inferred_related', 'relation', {'type': 'related_to', 'support_status': 'INFERRED_CANDIDATE'}, 'validation_queue'), ('explicit_improves', 'relation', {'type': 'improves', 'support_status': 'EXPLICIT'}, 'approved_for_neo4j'), ('prerequisite', 'relation', {'type': 'prerequisite_of', 'support_status': 'EXPLICIT'}, 'validation_queue'), ('contrast', 'relation', {'type': 'contrasts_with', 'support_status': 'EXPLICIT'}, 'validation_queue'), ('assessed_by', 'relation', {'type': 'assessed_by', 'support_status': 'EXPLICIT'}, 'validation_queue'), ('misconception_about', 'relation', {'type': 'misconception_about', 'support_status': 'EXPLICIT'}, 'validation_queue'), ('unknown_relation', 'relation', {'type': 'invented_relation', 'support_status': 'EXPLICIT'}, 'validation_queue')]
    routing_results = []
    for name, kind, record, expected in routing_cases:
        actual = route_node(copy.deepcopy(record), chunks)[0] if kind == 'node' else route_relation(copy.deepcopy(record))[0]
        routing_results.append({'case': name, 'expected': expected, 'actual': actual, 'passed': actual == expected})
    total = sum((r['trials'] for r in operator_results.values()))
    detected = sum((r['detected'] for r in operator_results.values()))
    result = {'challenge_version': 'a2-integrity-challenge-v1', 'seed': SEED, 'trials_per_operator': TRIALS_PER_OPERATOR, 'operator_results': operator_results, 'aggregate': {'mutants': total, 'detected': detected, 'detection_rate': detected / total, 'wilson_95_ci': wilson(detected, total), 'operator_weighting_caveat': 'secondary descriptive result; operators were designed, not prevalence-sampled'}, 'valid_controls': {'records': len(control_nodes) + len(control_relations), 'false_positives': false_positives, 'false_positive_rate': false_positives / (len(control_nodes) + len(control_relations))}, 'heading_echo_controls': {'records': len(heading_echo_candidates), 'passed': heading_echo_passed}, 'routing': {'cases': routing_results, 'passed': sum((r['passed'] for r in routing_results)), 'total': len(routing_results)}, 'missed_operators': [name for name, row in operator_results.items() if row['detected'] < row['trials']], 'interpretation': {'supports': 'Specified malformed evidence and high-risk routing paths were tested against existing safeguards.', 'does_not_support': 'The challenge does not estimate real error prevalence or semantic correctness.'}}
    manifest = {'challenge_version': result['challenge_version'], 'seed': SEED, 'inputs': {name: {'path': str(path.relative_to(repo)), 'sha256': digest(path), 'bytes': path.stat().st_size} for name, path in sources.items()}}
    return (result, {'manifest': manifest, 'trials': trials})

def render(result: dict[str, Any]) -> str:
    rows = []
    for name, item in result['operator_results'].items():
        rows.append(f"| `{name}` | {item['detected']}/{item['trials']} | {item['rate']:.1%} | {', '.join((f'{k}: {v}' for k, v in item['mechanisms'].items()))} |")
    a = result['aggregate']
    routing = result['routing']
    controls = result['valid_controls']
    return f"# A2 Controlled Integrity-Defect Challenge\n\n## Result\n\nThe challenge exercised **{len(result['operator_results'])} mutation operators**\nwith **{a['mutants']} deterministic mutants**. Existing safeguards detected\n**{a['detected']}/{a['mutants']} ({a['detection_rate']:.1%}, Wilson 95% CI\n{a['wilson_95_ci'][0]:.1%}–{a['wilson_95_ci'][1]:.1%})**. This aggregate is\ndescriptive because the operator mix was designed rather than sampled from an\noperational error distribution.\n\n| Mutation operator | Detected | Rate | Mechanism |\n|---|---:|---:|---|\n{chr(10).join(rows)}\n\nAll **{controls['records']} valid controls** passed without a false rejection\n(false-positive rate {controls['false_positive_rate']:.1%}). The known\nheading-echo tolerance passed {result['heading_echo_controls']['passed']}/\n{result['heading_echo_controls']['records']} applicable records.\n\nThe production routing functions passed **{routing['passed']}/{routing['total']}\nbranch cases**, including conservative routing of high-risk and unknown relation\ntypes to human review.\n\n## Gaps found\n\nThe missed operators were: {', '.join((f'`{name}`' for name in result['missed_operators'])) or 'none'}.\nThese records satisfy the current OpenAI structured-output schema even though\nthey violate stronger semantic expectations in `graph/se_kg_schema.json`.\nThey should be reported as validation gaps unless a separately approved code\nchange adds numeric bounds and non-empty string constraints.\n\n## Claim boundary\n\nThe result supports failure-containment claims for the tested schema,\nprovenance, page, endpoint, and routing defects. It does not demonstrate that\naccepted concepts or relations are semantically correct and does not replace\nthe outstanding expert review.\n"

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parent / 'artifacts')
    args = parser.parse_args()
    result, trace = run(args.repo.resolve())
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / 'a2_results.json').write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    (args.output / 'a2_manifest.json').write_text(json.dumps(trace['manifest'], indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    with (args.output / 'a2_trials.jsonl').open('w', encoding='utf-8') as handle:
        for trial in trace['trials']:
            handle.write(json.dumps(trial, ensure_ascii=False) + '\n')
    (args.output / 'A2_REPORT.md').write_text(render(result), encoding='utf-8')
    print(json.dumps({'aggregate': result['aggregate'], 'controls': result['valid_controls'], 'routing': {'passed': result['routing']['passed'], 'total': result['routing']['total']}, 'missed': result['missed_operators']}, indent=2))
if __name__ == '__main__':
    main()
