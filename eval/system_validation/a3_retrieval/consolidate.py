"""Offline consolidation of frozen GraphSE-Learn retrieval evidence."""
from __future__ import annotations
import csv
import hashlib
import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any
ROOT = Path(__file__).resolve().parents[3]
V1_FREEZE = ROOT / 'eval/retrieval_testset/artifacts/stage_a_v121_49_replacements_live/freeze'
V1_STAGE_C = ROOT / 'eval/retrieval_testset/artifacts/stage_c_heldout_33_live_20261021'
A8 = ROOT / 'eval/retrieval_testset/artifacts/v2_a8_offline'
A9 = ROOT / 'eval/retrieval_testset/artifacts/v2_a9_screening'
A10 = ROOT / 'eval/retrieval_testset/artifacts/v2_a10_pilot'
OUT = Path(__file__).resolve().parent / 'artifacts'

def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding='utf-8'))

def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]

def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()

def iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace('Z', '+00:00'))

def rank_ids(rows: list[Any]) -> list[str]:
    ids = []
    for row in rows:
        if isinstance(row, (list, tuple)):
            ids.append(str(row[0]))
        elif isinstance(row, dict):
            ids.append(str(row.get('concept_id') or row.get('id')))
        else:
            ids.append(str(row))
    return ids

def known_item_metrics(queries: list[dict[str, Any]], run: dict[str, list[Any]]) -> dict[str, float]:
    reciprocal_ranks: list[float] = []
    recalls: list[float] = []
    for query in queries:
        qid = query['query_id']
        if qid not in run:
            raise AssertionError(f'missing ranking for {qid}')
        gold = list(query['concept_ids'])
        if not gold:
            raise AssertionError(f'missing gold for {qid}')
        ids = rank_ids(run[qid])
        found = [ids.index(item) + 1 for item in gold if item in ids]
        reciprocal_ranks.append(1.0 / min(found) if found else 0.0)
        recalls.append(sum((item in ids[:5] for item in gold)) / len(gold))
    n = len(queries)
    if n == 0:
        raise AssertionError('empty metric query set')
    return {'n': n, 'mrr': sum(reciprocal_ranks) / n, 'recall_at_5': sum(recalls) / n, 'top5_hits': sum((value > 0 for value in recalls))}

def metric_value(rows: list[dict[str, Any]], system: str, metric: str) -> float:
    matches = [r for r in rows if r['system'] == system and r.get('type', r.get('group')) == 'ALL' and (r['metric'] == metric)]
    if len(matches) != 1:
        raise AssertionError(f'expected one {system}/{metric} row, got {len(matches)}')
    return float(matches[0]['mean'])

def assert_close(actual: float, expected: float, label: str) -> None:
    if not math.isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-12):
        raise AssertionError(f'{label}: {actual} != {expected}')

def validate_completed_manifest(folder: Path) -> int:
    manifest = load_json(folder / 'completed_manifest.json')
    checked = 0
    for relative, expected in manifest.items():
        path = folder / relative
        if sha256(path) != expected:
            raise AssertionError(f'manifest mismatch: {path}')
        checked += 1
    return checked

def first_query_time(trace_path: Path) -> datetime:
    for event in load_jsonl(trace_path):
        if event.get('event') == 'query_started':
            return iso(event['utc'])
    raise AssertionError(f'no query_started event in {trace_path}')

def detectable_paired_difference(n: int, discordance: float=0.3) -> float:
    """Normal approximation used in the preregistration: sqrt((zα+zβ)^2*d/n)."""
    return math.sqrt((1.96 + 0.84) ** 2 * discordance / n)

def _cost_total(costs: dict[str, Any]) -> float:
    total = 0.0
    for value in costs.values():
        if isinstance(value, dict):
            cost = value.get('usage_priced_usd', value.get('known_usage_cost_usd'))
            if cost is not None:
                total += float(cost)
    return total

def consolidate() -> dict[str, Any]:
    freeze = load_json(V1_FREEZE / 'freeze.json')
    v1_queries = load_jsonl(V1_FREEZE / 'queries_internal.jsonl')
    v1_config = load_json(V1_STAGE_C / 'config.json')
    v1_runs = load_json(V1_STAGE_C / 'heldout_runs_internal.json')
    v1_rows = load_json(V1_STAGE_C / 'heldout_metrics.json')['rows']
    v1_start = load_json(V1_STAGE_C / 'heldout.started.json')
    if len(v1_queries) != 49 or freeze['query_count'] != 49:
        raise AssertionError('v1 frozen query count changed')
    if freeze['query_set_sha256'] != v1_config['query_set_sha256'] != v1_start['query_set_sha256']:
        raise AssertionError('v1 query-set identity mismatch')
    heldout = [q for q in v1_queries if q['split'] == 'heldout']
    in_scope = [q for q in heldout if q['in_scope']]
    out_scope = [q for q in heldout if not q['in_scope']]
    if (len(heldout), len(in_scope), len(out_scope)) != (33, 29, 4):
        raise AssertionError('v1 partition changed')
    if set(v1_config['heldout_query_ids']) != {q['query_id'] for q in heldout}:
        raise AssertionError('v1 configured IDs do not match freeze')
    v1_recomputed = {}
    for system in ('hybrid', 'embedding', 'bm25'):
        if set(v1_runs[system]) != {q['query_id'] for q in heldout}:
            raise AssertionError(f'{system} run is incomplete')
        values = known_item_metrics(in_scope, v1_runs[system])
        assert_close(values['mrr'], metric_value(v1_rows, system, 'mrr'), f'v1 {system} MRR')
        assert_close(values['recall_at_5'], metric_value(v1_rows, system, 'recall@5'), f'v1 {system} R@5')
        v1_recomputed[system] = values
    if not iso(v1_start['utc']) < first_query_time(V1_STAGE_C / 'stage_c_trace.jsonl'):
        raise AssertionError('v1 start marker does not precede first query')
    a10_manifest_files = validate_completed_manifest(A10)
    a10_queries = load_json(A10 / 'queries.json')
    a10_runs = load_json(A10 / 'runs.json')
    a10_results = load_json(A10 / 'results.json')['rows']
    a10_config = load_json(A10 / 'frozen_config.json')
    a10_start = load_json(A10 / 'heldout.started.json')
    if len(a10_queries) != 27 or len([q for q in a10_queries if q['in_scope']]) != 24:
        raise AssertionError('A-10 query count changed')
    if set(a10_config['selected_ids']) != {q['query_id'] for q in a10_queries}:
        raise AssertionError('A-10 selection IDs changed')
    if not iso(a10_start['utc']) < first_query_time(A10 / 'trace.jsonl'):
        raise AssertionError('A-10 start marker does not precede first query')
    a10_in_scope = [q for q in a10_queries if q['in_scope']]
    a10_recomputed = {}
    for system in ('hybrid', 'embedding', 'bm25', 'rrf'):
        if set(a10_runs[system]) != {q['query_id'] for q in a10_queries}:
            raise AssertionError(f'A-10 {system} run is incomplete')
        values = known_item_metrics(a10_in_scope, a10_runs[system])
        assert_close(values['mrr'], metric_value(a10_results, system, 'mrr'), f'A-10 {system} MRR')
        assert_close(values['recall_at_5'], metric_value(a10_results, system, 'recall@5'), f'A-10 {system} R@5')
        a10_recomputed[system] = values
    selection = load_json(A10 / 'development_selection.json')
    best = max(selection['grid_results'], key=lambda r: (r['recall_at_5'], r['mrr'], -r['depth'], r['k']))
    if {'depth': best['depth'], 'k': best['k']} != selection['selected']:
        raise AssertionError('A-10 selected RRF setting violates frozen rule')
    a8_summary = load_json(A8 / 'summary.json')
    a9_report = load_json(A9 / 'calibration_report.json')
    v1_agreement = load_json(V1_STAGE_C / 'heldout_agreement.json')
    v1_costs = load_json(V1_STAGE_C / 'costs.json')
    a10_costs = load_json(A10 / 'costs.json')
    result = {'component': 'A3 retrieval', 'status': 'verified_offline', 'checks': {'v1_metrics_recomputed': 6, 'a10_metrics_recomputed': 8, 'a10_manifest_files_verified': a10_manifest_files, 'v1_start_precedes_first_query': True, 'a10_start_precedes_first_query': True, 'a10_rrf_selection_rule_replayed': True}, 'deployed_heldout': {'query_set_sha256': freeze['query_set_sha256'], 'freeze_sha256': freeze['freeze_sha256'], 'snapshot': v1_config['snapshot'], 'total_heldout': 33, 'in_scope_n': 29, 'out_of_scope_n': 4, 'metrics': v1_recomputed, 'interjudge': {'fleiss_kappa': v1_agreement['value'], 'gwet_ac1': v1_agreement['gwet_ac1'], 'raw_agreement': v1_agreement['observed_agreement'], 'unanimous_share': v1_agreement['unanimous_share']}, 'oos_abstention': {'hybrid': '0/4', 'embedding': '0/4', 'bm25': 'not_applicable'}, 'detectable_recall_difference_approx': detectable_paired_difference(29), 'cost_usd': _cost_total(v1_costs)}, 'rrf_pilot': {'query_set_sha256': a10_config['query_set_sha256'], 'total_queries': 27, 'in_scope_n': 24, 'out_of_scope_n': 3, 'selected': selection['selected'], 'metrics': a10_recomputed, 'detectable_recall_difference_approx': detectable_paired_difference(24), 'cost_usd': float(a10_costs['known_usage_cost_usd']), 'limitations': ['human-approved selected sample', 'no T3 queries', 'pilot, not deployed-system evidence']}, 'v2_parent_gate': {'queries': 278, 'human_review_passed': a8_summary['review_counts']['passed'], 'human_review_total': a8_summary['review_counts']['total'], 'distinct_failed': a8_summary['review_counts']['total'] - a8_summary['review_counts']['passed'], 'screener_raw_agreement': a9_report['metrics']['pass']['raw_agreement'], 'screener_kappa': a9_report['metrics']['pass']['cohen_kappa'], 'screener_ac1': a9_report['metrics']['pass']['gwet_ac1'], 'invalid_sensitivity': a9_report['metrics']['pass']['invalid_detection_sensitivity'], 'decision': 'exclude from retrieval-effectiveness claims'}, 'source_files': {}}
    source_paths = [V1_FREEZE / 'freeze.json', V1_FREEZE / 'queries_internal.jsonl', V1_STAGE_C / 'config.json', V1_STAGE_C / 'heldout_runs_internal.json', V1_STAGE_C / 'heldout_metrics.json', V1_STAGE_C / 'heldout_agreement.json', A8 / 'summary.json', A9 / 'calibration_report.json', A10 / 'frozen_config.json', A10 / 'queries.json', A10 / 'runs.json', A10 / 'results.json', A10 / 'development_selection.json', A10 / 'completed_manifest.json']
    result['source_files'] = {str(p.relative_to(ROOT)).replace('\\', '/'): sha256(p) for p in source_paths}
    return result

def write_report(result: dict[str, Any]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'a3_results.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    d = result['deployed_heldout']
    p = result['rrf_pilot']
    lines = ['# A3 Retrieval Validation Report', '', '## Decision', '', 'The frozen evidence supports the deployed retriever as a working baseline, but does not show that it outperforms embedding-only or BM25. A separate, research-only RRF pilot produced a large improvement on a small human-approved sample. The RRF result is promising enough to motivate a larger confirmation study; it must not be described as deployed performance.', '', '## Deployed embedding-and-graph retriever', '', 'The once-run held-out partition contained 29 in-scope and four out-of-scope queries. Primary metrics use lineage-derived known-item gold.', '', '| System | MRR | Recall@5 | Queries with >=1 gold in top 5 |', '|---|---:|---:|---:|']
    for system in ('hybrid', 'embedding', 'bm25'):
        m = d['metrics'][system]
        lines.append(f"| {system} | {m['mrr']:.3f} | {m['recall_at_5']:.3f} | {m['top5_hits']}/29 |")
    lines += ['', 'Hybrid-minus-embedding and hybrid-minus-BM25 Recall@5 differences were both 0.000. The saved exploratory paired intervals included zero. Therefore, the defensible conclusion is comparability on this sample, not superiority.', '', 'Out-of-scope abstention failed: hybrid and embedding abstained correctly on 0/4 queries. BM25 has no native abstention. This is a concrete limitation of the deployed retrieval policy.', '', f"With n=29 and assumed paired discordance 0.30, the approximate detectable Recall@5 difference was {d['detectable_recall_difference_approx']:.3f}. The study was underpowered for moderate differences.", '', "Panel-based nDCG@10 and P@5 remain advisory. Although held-out interjudge agreement was substantial (Fleiss' kappa 0.599; AC1 0.857; raw agreement 0.895), development panel-human Cohen's kappa was only 0.093 on the enriched audit sample. Agreement among models does not establish label correctness.", '', '## Research-only lexical-semantic RRF pilot', '', 'RRF combines BM25 and embedding rankings by reciprocal rank. Its depth=20, k=10 setting was selected on the old 49-query development collection before the new pilot run.', '', '| System | MRR | Recall@5 | Queries with >=1 gold in top 5 |', '|---|---:|---:|---:|']
    for system in ('hybrid', 'embedding', 'bm25', 'rrf'):
        m = p['metrics'][system]
        lines.append(f"| {system} | {m['mrr']:.3f} | {m['recall_at_5']:.3f} | {m['top5_hits']}/24 |")
    lines += ['', 'On these 24 human-approved in-scope queries, RRF improved Recall@5 from 0.500 to 0.875 and MRR from 0.318 to 0.596 relative to the existing deployed retriever. It gained nine top-five hits and lost none (exact two-sided McNemar p=0.0039). The paired 95% intervals saved by the original study excluded zero for both measures.', '', f"This is a small quality-selected pilot with no T3 questions. Its approximate detectable Recall@5 difference was {p['detectable_recall_difference_approx']:.3f}; the observed 0.375 difference exceeded it, but generalizability remains unestablished.", '', 'Recommended term: **hybrid lexical-semantic retrieval using reciprocal-rank fusion (RRF)**. Keep **deployed embedding-and-graph retriever** for the current production method. The pilot does not isolate a causal contribution from graph traversal.', '', '## Failed large benchmark gate', '', 'The 278-query v2 parent collection cannot be used as effectiveness evidence. Only 27/40 human-audited queries passed; 13 had one or more answerability, leakage, or gold-validity defects. The proposed DeepSeek screener achieved 0.700 raw agreement, kappa 0.146, AC1 0.559, and detected only 2/13 invalid cases. It failed its predeclared 0.85 agreement gate, so retrieval was correctly blocked.', '', 'This failure concerns benchmark validity, not retriever effectiveness. It explains why the intended larger confirmation result is unavailable.', '', '## Integrity checks', '', f'- Independently recomputed 14 primary aggregate values from saved gold IDs and rankings.', f"- Verified {result['checks']['a10_manifest_files_verified']} A-10 completed-manifest file hashes.", '- Verified both start markers preceded their first query traces.', '- Replayed the declared RRF selection rule and recovered depth=20, k=10.', f"- Held-out execution cost in the saved Stage C ledger: ${d['cost_usd']:.6f}.", f"- A-10 embedding execution cost: ${p['cost_usd']:.8f}.", '', '## Publication claims', '', 'Supported: the deployed retriever retrieved the lineage gold in the top five for 56.9% of the 29 held-out in-scope queries and performed comparably to its two baselines. The RRF pilot retrieved 87.5% on 24 separately reviewed queries and motivates confirmation.', '', 'Unsupported: the deployed hybrid is superior; the RRF gain generalizes to the full query population; the 278-query parent set is leakage-free or valid; the model-judge qrels constitute human ground truth; or retrieval performance demonstrates learning effectiveness.', '', '## Component verdict', '', '**Evaluated with limitations.** The component has reproducible frozen evidence and a credible improvement candidate. Publication should present the 29-query study as the deployed-system evaluation, the 24-query RRF result as a pilot, and the failed large benchmark gate as a transparent validity limitation.', '']
    (OUT / 'A3_REPORT.md').write_text('\n'.join(lines), encoding='utf-8')
    table = OUT / 'PUBLICATION_TABLE.csv'
    with table.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['study', 'system', 'n', 'mrr', 'recall_at_5', 'top5_hits', 'evidence_role'])
        for system, values in d['metrics'].items():
            writer.writerow(['deployed held-out', system, 29, values['mrr'], values['recall_at_5'], values['top5_hits'], 'confirmatory deployed-system evidence'])
        for system, values in p['metrics'].items():
            writer.writerow(['RRF pilot', system, 24, values['mrr'], values['recall_at_5'], values['top5_hits'], 'exploratory research-candidate pilot'])
if __name__ == '__main__':
    write_report(consolidate())
