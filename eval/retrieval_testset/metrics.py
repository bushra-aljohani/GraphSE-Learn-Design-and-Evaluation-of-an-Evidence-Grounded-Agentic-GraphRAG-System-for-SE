"""ranx ranking metrics with query-level, stratified bootstrap uncertainty."""
from collections import defaultdict
import numpy as np
from .core import SYSTEMS, known_gold
from .ranking import checked_ranking

def write_qrels(path, gold):
    """Standard four-column TREC qrels; empty qrels remain in the manifest."""
    with open(path, 'w', encoding='utf-8') as f:
        for qid in sorted(gold):
            for cid, label in sorted(gold[qid].items()):
                if any((c.isspace() for c in qid + cid)) or label not in (0, 1):
                    raise ValueError('Invalid binary TREC qrel')
                f.write(f'{qid} 0 {cid} {label}\n')

def read_qrels(path):
    gold = {}
    with open(path, encoding='utf-8') as f:
        for line in f:
            if not line.strip():
                continue
            qid, iteration, cid, value = line.split()
            if iteration != '0' or value not in ('0', '1') or cid in gold.get(qid, {}):
                raise ValueError('Invalid/duplicate binary TREC qrel')
            gold.setdefault(qid, {})[cid] = int(value)
    return gold

def metric_values(qrels, runs, metrics):
    """Return ranx per-query values. Empty retrieved lists count as misses.

    Rank order is the recorded system order; strictly descending synthetic scores
    prevent ranx from reordering engine ties rounded to four decimal places.
    ranx uses zero for nDCG when the ideal DCG is zero; report that convention.
    """
    from ranx import Qrels, Run, evaluate
    if set(qrels) - set(runs):
        raise ValueError('Missing run is a failure, not an empty result')
    if not qrels:
        return {m: {} for m in metrics}
    used = {c for rels in qrels.values() for c in rels} | {c for rows in runs.values() for c, _ in rows}
    sentinel = '__retrieval_testset_empty__'
    while sentinel in used:
        sentinel += '_'
    ranked, gold = ({}, {})
    for qid in sorted(qrels):
        rows = checked_ranking(runs[qid])
        ranked[qid] = {c: float(len(rows) - i) for i, (c, _) in enumerate(rows)} or {sentinel: 1.0}
        gold[qid] = qrels[qid] or {sentinel + '_gold': 0}
    run = Run(ranked)
    evaluate(Qrels(gold), run, metrics, make_comparable=False, threads=1)
    return {m: {qid: float(value) for qid, value in run.scores[m].items()} for m in metrics}

def bootstrap(values, queries, seed, repetitions=2000):
    if not values:
        return dict(mean=None, ci95=None, n=0, reason='no_eligible_queries')
    groups = defaultdict(list)
    for q in queries:
        if q['query_id'] in values:
            groups[q['ka'], q['type']].append(values[q['query_id']])
    rng = np.random.default_rng(seed)
    draws = np.zeros(repetitions)
    count = 0
    for key in sorted(groups):
        data = np.asarray(groups[key], dtype=float)
        draws += rng.choice(data, size=(repetitions, len(data)), replace=True).sum(axis=1)
        count += len(data)
    draws /= count
    return dict(mean=float(np.mean(list(values.values()))), ci95=[float(x) for x in np.quantile(draws, [0.025, 0.975])], n=count, bootstrap='query resampling within KA/type; percentile; small cells may give degenerate CIs')

def report(queries, runs, panel, seed=20261018, repetitions=2000):
    if set(runs) != set(SYSTEMS):
        raise ValueError('All systems required')
    expected = {q['query_id'] for q in queries}
    if any((set(r) != expected for r in runs.values())):
        raise ValueError('Incomplete or extra query runs')
    known = known_gold(queries)
    panel_gold = {qid: {} for qid in expected}
    for p in panel:
        if p['query_id'] not in expected or p['concept_id'] in panel_gold[p['query_id']]:
            raise ValueError('Unexpected/duplicate panel pair')
        panel_gold[p['query_id']][p['concept_id']] = p['label']
    for system_runs in runs.values():
        for qid, rows in system_runs.items():
            if any((cid not in panel_gold[qid] for cid, _ in rows[:10])):
                raise ValueError('Incomplete judgments for evaluated top ten')
    output = []
    for system in SYSTEMS:
        values = metric_values(known, runs[system], ['mrr', 'recall@5'])
        values.update(metric_values(panel_gold, runs[system], ['ndcg@10']))
        values.update(metric_values(panel_gold, runs[system], ['precision@5']))
        values['correct_no_match_rate'] = {q['query_id']: float(not runs[system][q['query_id']]) for q in queries if not q['in_scope']} if system != 'bm25' else {}
        for split in ('development', 'heldout'):
            selected = [q for q in queries if q['split'] == split]
            for kind in ['ALL', *sorted({q['type'] for q in selected})]:
                group = [q for q in selected if kind == 'ALL' or q['type'] == kind]
                if not group:
                    continue
                ids = {q['query_id'] for q in group}
                for metric, per_query in values.items():
                    summary = bootstrap({q: v for q, v in per_query.items() if q in ids}, group, seed, repetitions)
                    if metric == 'correct_no_match_rate' and system == 'bm25':
                        summary['reason'] = 'not applicable (no native abstention)'
                    output.append(dict(system=system, split=split, type=kind, metric=metric, **summary))
    return dict(rows=output, per_query_panel_gold=panel_gold, ndcg_policy='ranx convention: zero when ideal DCG is zero; all panel queries retained.', zero_relevant_panel_queries=sorted((qid for qid, rels in panel_gold.items() if not any(rels.values()))), known_gold_policy='In-scope lineage only; T3 has two relevant concepts; MRR uses first hit.', oos_with_panel_relevance=sorted((q['query_id'] for q in queries if not q['in_scope'] and any(panel_gold[q['query_id']].values()))), ci_repetitions=repetitions, seed=seed)
