"""Offline import of researcher labels and development-only retrieval analysis."""
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
import re
import numpy as np
from .audit import COLUMNS, cohen_kappa, import_audit
from .metrics import report, write_qrels
SOURCE_COLUMNS = ['Row', 'Query', 'Retrieved Concept', 'Provenance Text', 'User Label (Original)', 'User Note (Original)']
CONCEPT_ID = re.compile('\\[(CONCEPT::[^\\]]+)\\]\\s*$')
LABELS = {'relevant': '1', 'not_relevant': '0'}

def concept_id(display):
    match = CONCEPT_ID.search(display or '')
    if not match:
        raise ValueError(f'Concept display lacks a stable ID: {display!r}')
    return match.group(1)

def read_csv(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as handle:
        reader = csv.DictReader(handle)
        columns = reader.fieldnames
        rows = list(reader)
    return (columns, rows)

def match_labels(source_path, audit_path):
    """Validate all labels and match by exact query text plus concept ID."""
    source_columns, source = read_csv(source_path)
    audit_columns, audit = read_csv(audit_path)
    if source_columns != SOURCE_COLUMNS or audit_columns != COLUMNS:
        raise ValueError('Source or frozen audit CSV columns differ from the expected contract')
    by_key = {}
    for row in source:
        key = (row['Query'], concept_id(row['Retrieved Concept']))
        label = (row['User Label (Original)'] or '').strip().lower()
        if key in by_key:
            raise ValueError(f'Duplicate researcher-labeled query/concept pair: {key!r}')
        if label not in LABELS:
            raise ValueError(f'Missing or invalid label for query/concept pair: {key!r}')
        by_key[key] = row
    audit_keys = [(row['query'], concept_id(row['concept'])) for row in audit]
    if len(set(audit_keys)) != len(audit_keys):
        raise ValueError('Frozen audit contains duplicate query/concept pairs')
    missing = sorted(set(audit_keys) - set(by_key))
    extra = sorted(set(by_key) - set(audit_keys))
    if missing or extra or len(source) != len(audit):
        raise ValueError(f'Labeled/audit row match failed: missing={missing}, extra={extra}, source_n={len(source)}, audit_n={len(audit)}')
    adapted = []
    provenance_differences = 0
    for row, key in zip(audit, audit_keys):
        label_row = by_key[key]
        provenance_differences += label_row['Provenance Text'] != row['provenance text']
        note = label_row['User Note (Original)'] or ''
        adapted.append({**row, 'relevant': LABELS[label_row['User Label (Original)'].strip().lower()], 'note': '' if note.strip().lower() == 'none' else note})
    return (adapted, dict(rows=len(adapted), source_sha256=hashlib.sha256(Path(source_path).read_bytes()).hexdigest(), provenance_text_differences=provenance_differences, match_rule='exact query text plus stable concept ID; row order ignored'))

def kappa_cluster_ci(human_records, seed, repetitions=2000):
    """Percentile CI by audited-query cluster, conditional on audit selection."""
    groups = defaultdict(list)
    for row in human_records:
        if row['panel_label_before'] is not None:
            groups[row['query_id']].append((row['panel_label_before'], row['human_label']))
    if not groups:
        return dict(ci95=None, valid_replicates=0, repetitions=repetitions, reason='no paired binary labels')
    query_ids = sorted(groups)
    rng = np.random.default_rng(seed)
    values = []
    for _ in range(repetitions):
        sampled = rng.choice(len(query_ids), size=len(query_ids), replace=True)
        pairs = [pair for index in sampled for pair in groups[query_ids[int(index)]]]
        value = cohen_kappa([p[0] for p in pairs], [p[1] for p in pairs])['value']
        if value is not None:
            values.append(value)
    return dict(ci95=[float(x) for x in np.quantile(values, [0.025, 0.975])] if values else None, valid_replicates=len(values), repetitions=repetitions, n_query_clusters=len(query_ids), method='seeded query-cluster bootstrap over the selected audit pairs; percentile', scope='conditional on enriched audit sample, not a population agreement interval')

def grouped_metrics(queries, runs, panel, seed):
    scopes = {'all': queries, 'low_overlap': [q for q in queries if q['overlap_half'] == 'low'], 'high_overlap': [q for q in queries if q['overlap_half'] == 'high']}
    output = {}
    for name, subset in scopes.items():
        ids = {q['query_id'] for q in subset}
        output[name] = report(subset, {system: {qid: ranking for qid, ranking in per_system.items() if qid in ids} for system, per_system in runs.items()}, [pair for pair in panel if pair['query_id'] in ids], seed)
    return output

def judge_activity(trace_rows, model_ids):
    output = {}
    for model in model_ids:
        repairs = [r for r in trace_rows if r.get('model_id') == model and r['event'] == 'judge_repair_started']
        successful = [r for r in trace_rows if r.get('model_id') == model and r['event'] == 'judge_repair_succeeded']
        failed_provider = [r for r in trace_rows if r.get('model_id') == model and r['event'] == 'judge_repair_provider_failed']
        failed_verdict = [r for r in trace_rows if r.get('model_id') == model and r['event'] == 'judge_repair_failed']
        retries = [r for r in trace_rows if r.get('model_id') == model and r['event'] in ('network_retry', 'http_retry')]
        output[model] = dict(repair_attempts=len(repairs), successful_repairs=len(successful), interrupted_repair_calls=len(failed_provider), invalid_repair_verdicts=len(failed_verdict), network_retries=sum((r['event'] == 'network_retry' for r in retries)), http_retries=sum((r['event'] == 'http_retry' for r in retries)), affected_queries=sorted({r['query_id'] for r in repairs}), retry_queries=sorted({r['parent_id'] for r in retries}))
    return output

def write_labeled_csv(path, rows):
    with Path(path).open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

def analyze(source_path, directory, root, *, validate_only=False):
    """No output is written until all 55 identity and label gates pass."""
    from .stage_b import load_frozen, MODELS, SEED
    directory, root = (Path(directory), Path(root))
    if not directory.resolve().is_relative_to((root / 'eval/retrieval_testset').resolve()):
        raise ValueError('Development analysis must stay under retrieval_testset')
    adapted, matching = match_labels(source_path, directory / 'development_audit.csv')
    if len(adapted) != 55:
        raise ValueError(f'Expected exactly 55 researcher-labeled audit rows, got {len(adapted)}')
    if validate_only:
        return dict(status='validated_no_outputs', matching=matching)
    targets = {name: directory / name for name in ('development_audit_labeled_import.v1.csv', 'development_human_audit.v1.json', 'development_qrels_revised.v1.qrels', 'development_metrics.v1.json', 'development_analysis.v1.json')}
    if any((path.exists() for path in targets.values())):
        raise FileExistsError('A version-1 development audit output already exists')
    manifest = json.loads((directory / 'audit_identity_internal.json').read_text(encoding='utf-8'))
    panel = [json.loads(line) for line in (directory / 'panel_internal.jsonl').read_text(encoding='utf-8').splitlines()]
    _, queries = load_frozen(root)
    if len(queries) != 16 or {q['split'] for q in queries} != {'development'}:
        raise ValueError('Development-only query boundary changed')
    runs = json.loads((directory / 'development_runs_internal.json').read_text(encoding='utf-8'))
    if any((set(system_runs) != {q['query_id'] for q in queries} for system_runs in runs.values())):
        raise ValueError('Development run IDs are incomplete or contain held-out queries')
    trace = [json.loads(line) for line in (directory / 'stage_b_trace.jsonl').read_text(encoding='utf-8').splitlines()]
    if not any((r['event'] == 'stage_b_complete' and r.get('metrics_computed') is False for r in trace)):
        raise ValueError('Stage B was not completed under the no-metrics gate')
    adapted_path = targets['development_audit_labeled_import.v1.csv']
    write_labeled_csv(adapted_path, adapted)
    try:
        audited = import_audit(adapted_path, manifest, panel)
        ci = kappa_cluster_ci(audited['human_records'], SEED)
        audited['kappa']['ci95'] = ci
        metrics = grouped_metrics(queries, runs, audited['panel'], SEED)
        qrels = metrics['all']['per_query_panel_gold']
        if set(qrels) != {q['query_id'] for q in queries}:
            raise ValueError('Revised qrels are not development-only and complete')
        activities = judge_activity(trace, [MODELS[name].model_id for name in ('deepseek', 'kimi', 'llama')])
        analysis = dict(status='development_audited', matching=matching, kappa=audited['kappa'], audit_scope=audited['scope'], split_vote_overrides=sum((r['overrides'] for r in audited['human_records'])), unanimous_disagreements=audited['unanimous_disagreements'], judge_activity=activities, development_query_count=len(queries), overlap_counts={half: sum((q['overlap_half'] == half for q in queries)) for half in ('low', 'high')}, metrics_computed_for='development only', heldout_evaluated=False)
    except Exception:
        adapted_path.unlink(missing_ok=True)
        raise
    targets['development_human_audit.v1.json'].write_text(json.dumps(audited, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    write_qrels(targets['development_qrels_revised.v1.qrels'], qrels)
    targets['development_metrics.v1.json'].write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    targets['development_analysis.v1.json'].write_text(json.dumps(analysis, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return analysis
