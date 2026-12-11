"""A-10: offline RRF selection, frozen human-approved pilot, read-only retrieval."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
from statistics import median
import time
import numpy as np
from .core import digest, known_gold, normalized
from .metrics import metric_values
from .providers import Budget, Journal
from .ranking import checked_ranking, BM25, engine_rankings
from .stage_b import MeteredEmbeddings
from .v121 import content_overlap
from .v2_screening import load_inputs
SEED = 20261024
SYSTEMS = ('hybrid', 'embedding', 'bm25', 'rrf')
GRID = [dict(depth=d, k=k) for d in (20, 50, 100) for k in (10, 20, 40, 60, 100)]
BASE = Path(__file__).resolve().parent
ROOT = BASE.parents[1]
OUT = BASE / 'artifacts/v2_a10_pilot'
DEV49 = BASE / 'artifacts/stage_a_v121_49_replacements_live/freeze/queries_internal.jsonl'
BFILE = BASE / 'artifacts/stage_b_dev_16_live_kimi_20261019/development_runs_internal.json'
CFILE = BASE / 'artifacts/stage_c_heldout_33_live_20261021/heldout_runs_internal.json'

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def save(path, value, exclusive=False):
    encoded = json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
    if path.exists() and (not exclusive):
        if json.loads(path.read_text(encoding='utf8')) != value:
            raise ValueError('Refuse to overwrite an existing scientific artifact: ' + path.name)
        return
    with path.open('x' if exclusive else 'w', encoding='utf8') as f:
        f.write(encoded)
        f.flush()
        os.fsync(f.fileno())

def rrf(embedding, bm25, depth, k):
    scores = {}
    for ranking in (embedding, bm25):
        for rank, (cid, _) in enumerate(checked_ranking(ranking)[:depth], 1):
            scores[cid] = scores.get(cid, 0) + 1 / (k + rank)
    return sorted(scores.items(), key=lambda r: (-r[1], r[0]))

def interval(values, repetitions=10000):
    a = np.asarray(values, dtype=float)
    if not len(a):
        return dict(mean=None, ci95=None, n=0)
    rng = np.random.default_rng(SEED)
    samples = rng.choice(a, size=(repetitions, len(a)), replace=True).mean(axis=1)
    return dict(mean=float(a.mean()), ci95=np.quantile(samples, [0.025, 0.975]).tolist(), n=len(a))

def select_rrf(queries, runs):
    gold = known_gold(queries)
    rows = []
    for config in GRID:
        fused = {qid: rrf(runs['embedding'][qid], runs['bm25'][qid], **config) for qid in gold}
        values = metric_values(gold, fused, ['mrr', 'recall@5'])
        rows.append(dict(**config, mrr=float(np.mean(list(values['mrr'].values()))), recall_at_5=float(np.mean(list(values['recall@5'].values())))))
    ordered = sorted(rows, key=lambda r: (-r['recall_at_5'], -r['mrr'], r['depth'], -r['k']))
    return dict(grid_results=rows, selected={k: ordered[0][k] for k in ['depth', 'k']}, criterion='maximize Recall@5, then MRR; smaller depth then larger k', in_scope_n=len(gold), selected_development_scores=ordered[0])

def prepare():
    OUT.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault('NUMBA_CACHE_DIR', str(OUT / 'numba_cache'))
    queries, labels, replay = load_inputs(BASE)
    kept_ids = {r['query_id'] for r in labels if r['pass'] == 'yes'}
    kept = sorted([q for q in queries if q['query_id'] in kept_ids], key=lambda q: q['query_id'])
    if len(kept) != 27 or sum((q['in_scope'] for q in kept)) != 24:
        raise ValueError('Approved sample changed')
    if any((replay[q['query_id']]['any_gate_failed'] for q in kept)):
        raise ValueError('Human-approved query fails deterministic gate')
    dev = [json.loads(x) for x in DEV49.read_text(encoding='utf8').splitlines()]
    if digest(dev) != 'fea28082a54fdc43f6f9a588d71b3dabb63deed382f55ab4957503c2765f5760':
        raise ValueError('Development query freeze changed')
    for field in ['source_sentence', 'query']:
        if {normalized(q[field]) for q in kept} & {normalized(q[field]) for q in dev}:
            raise ValueError('Development/heldout exact normalized overlap')
    values = {q['query_id']: content_overlap(q['query'], q['source_sentence']) for q in kept}
    low = set(sorted(values, key=lambda qid: (values[qid], qid))[:13])
    kept = [dict(q, content_word_overlap=values[q['query_id']], overlap_half='low' if q['query_id'] in low else 'high') for q in kept]
    before = dict(stage='A-10', seed=SEED, grid=GRID, query_set_sha256=digest(kept), selected_ids=sorted(kept_ids), selection='original human pass=yes; no screen/rank-based inclusion', input_hashes={str(p.relative_to(ROOT)): sha(p) for p in [DEV49, BFILE, CFILE, BASE / 'artifacts/v2_a8_offline/review_sample_40_completed.csv']}, developer_source_sha256=sha(__file__), engine_source_sha256=sha(ROOT / 'retrieval/engine.py'), primary=['mrr', 'recall@5'], overlap_median=median(values.values()), overlap_rule='sorted overlap/query_id; first 13 low; last 14 high', cap_usd={'OpenAI': 0.02}, reranker=False, panel=False, human_review=False)
    save(OUT / 'preselection_contract.json', before)
    save(OUT / 'queries.json', kept)
    runs = {s: {} for s in SYSTEMS[:3]}
    for file in [BFILE, CFILE]:
        data = json.loads(file.read_text(encoding='utf8'))
        for system in runs:
            if set(runs[system]) & set(data[system]):
                raise ValueError('Duplicate cached query')
            runs[system].update(data[system])
    if any((set(r) != {q['query_id'] for q in dev} for r in runs.values())):
        raise ValueError('Cached development coverage mismatch')
    selection = select_rrf(dev, runs)
    baseline = {}
    for s in runs:
        v = metric_values(known_gold(dev), runs[s], ['mrr', 'recall@5'])
        baseline[s] = {k: float(np.mean(list(a.values()))) for k, a in v.items()}
    selection['baseline_development_scores'] = baseline
    save(OUT / 'development_selection.json', selection)
    frozen = dict(**before, rrf=selection['selected'], development_selection_sha256=digest(selection))
    save(OUT / 'frozen_config.json', frozen)
    print(json.dumps(dict(pilot_n=27, in_scope=24, oos=3, selection=selection), indent=2), flush=True)
    return (kept, frozen)

def execute():
    from scripts.retrieval_testset_stage_b_snapshot import check
    from .sources import load_g2
    from .stage_c import exclusive_json
    from retrieval.engine import RetrievalEngine
    from openai import OpenAI
    from dotenv import dotenv_values
    if (OUT / 'heldout.started.json').exists():
        raise ValueError('Pilot already started; no automatic rerun')
    queries, config = prepare()
    snapshot = check()
    expected = json.loads((BASE / 'artifacts/stage_c_heldout_33_live_20261021/snapshot.json').read_text(encoding='utf8'))
    if snapshot != expected:
        raise ValueError('Snapshot changed from cached development rankings')
    _, documents, source = load_g2(ROOT)
    if source != {k: snapshot[k] for k in ('chunks_sha256', 'graph_sha256')}:
        raise ValueError('Source snapshot mismatch')
    save(OUT / 'snapshot.json', snapshot)
    save(OUT / 'documents.json', documents)
    secret = os.environ.get('OPENAI_API_KEY') or dotenv_values(ROOT / '.env').get('OPENAI_API_KEY')
    if not secret:
        raise ValueError('OpenAI key missing')
    engine = RetrievalEngine()
    journal = Journal(OUT / 'trace.jsonl')
    budget = Budget(journal, {'OpenAI': 0.02})
    engine.openai = MeteredEmbeddings(OpenAI(api_key=secret, max_retries=0, timeout=60), journal, budget)
    np.save(OUT / 'node_embeddings.npy', engine.embedding_matrix, allow_pickle=False)
    save(OUT / 'node_embedding_ids.json', engine.node_ids)
    save(OUT / 'embedding_manifest.json', dict(matrix_sha256=sha(OUT / 'node_embeddings.npy'), ids_sha256=sha(OUT / 'node_embedding_ids.json'), model=engine.embed_model, shape=list(engine.embedding_matrix.shape), historical_vector_model_provenance='not stored'))
    bm25 = BM25(documents)
    runs = {s: {} for s in SYSTEMS}
    exclusive_json(OUT / 'heldout.started.json', dict(config_sha256=digest(config), utc=datetime.now(timezone.utc).isoformat(), query_ids=[q['query_id'] for q in queries]))
    try:
        for i, q in enumerate(queries, 1):
            qid = q['query_id']
            engine.openai.query_id = qid
            journal.append('query_started', query_id=qid)
            start = time.perf_counter()
            ranking, trace = engine_rankings(engine, q['query'], bm25)
            ranking['rrf'] = rrf(ranking['embedding'], ranking['bm25'], **config['rrf'])
            for s in SYSTEMS:
                runs[s][qid] = ranking[s]
            journal.append('retrieval_finished', query_id=qid, runs=ranking, trace=trace, latency_ms=1000 * (time.perf_counter() - start))
            journal.append('query_complete', query_id=qid)
            print(f'Pilot {i}/27 completed', flush=True)
        save(OUT / 'runs.json', runs)
        journal.append('pilot_complete', queries=27, runs_sha256=digest(runs))
    except BaseException as exc:
        journal.append('pilot_stopped', error_type=type(exc).__name__, completed_queries=len(runs['hybrid']))
        raise
    finally:
        engine.close()
        records = journal.records()
        receipts = [r for r in records if r['event'] == 'call_finished']
        save(OUT / 'costs.json', dict(provider='OpenAI', completed_calls=len(receipts), known_usage_cost_usd=sum((r['cost_usd'] for r in receipts if r.get('cost_usd') is not None)), unknown_cost_calls=sum((r['event'] == 'call_failed' for r in records)), reserved_usd=sum((r['reserved_usd'] for r in records if r['event'] == 'budget_reserved')), cap_usd=0.02))
    analyze()

def analyze():
    from scipy.stats import binomtest
    queries = json.loads((OUT / 'queries.json').read_text(encoding='utf8'))
    runs = json.loads((OUT / 'runs.json').read_text(encoding='utf8'))
    known = known_gold(queries)
    if any((set(runs[s]) != {q['query_id'] for q in queries} for s in SYSTEMS)):
        raise ValueError('Incomplete pilot results')
    per_query = {s: metric_values(known, runs[s], ['mrr', 'recall@5']) for s in SYSTEMS}
    groups = {'ALL': list(known)}
    for field in ['ka', 'type', 'overlap_half']:
        for value in sorted({q[field] for q in queries if q['in_scope']}):
            groups[field + ':' + value] = [q['query_id'] for q in queries if q['in_scope'] and q[field] == value]
    rows = []
    for s in SYSTEMS:
        for group, ids in groups.items():
            for metric in ['mrr', 'recall@5']:
                rows.append(dict(system=s, group=group, metric=metric, **interval([per_query[s][metric][qid] for qid in ids])))
    ids = sorted(known)
    differences = {m: interval([per_query['rrf'][m][q] - per_query['hybrid'][m][q] for q in ids]) for m in ['mrr', 'recall@5']}
    wins = sum((per_query['rrf']['recall@5'][q] > per_query['hybrid']['recall@5'][q] for q in ids))
    losses = sum((per_query['rrf']['recall@5'][q] < per_query['hybrid']['recall@5'][q] for q in ids))
    oos = {s: dict(n=3, correct=sum((not runs[s][q['query_id']] for q in queries if not q['in_scope']))) if s in ('hybrid', 'embedding') else dict(n=3, reason='not applicable: no native abstention') for s in SYSTEMS}
    diagnostics = []
    for q in queries:
        if not q['in_scope']:
            continue
        qid = q['query_id']
        gold = set(q['concept_ids'])
        ranks = {s: next((i for i, (cid, _) in enumerate(runs[s][qid], 1) if cid in gold), None) for s in SYSTEMS}
        diagnostics.append(dict(query_id=qid, query=q['query'], gold_names=q['gold_names'], gold_ranks=ranks, embedding_candidate_present=ranks['embedding'] is not None, hybrid_candidate_present=ranks['hybrid'] is not None, failure_interpretation='candidate absent' if ranks['hybrid'] is None else 'rank below 5' if ranks['hybrid'] > 5 else 'top5 hit'))
    result = dict(rows=rows, per_query=per_query, paired_rrf_minus_hybrid=differences, recall_discordance=dict(rrf_wins=wins, hybrid_wins=losses, exact_mcnemar_p=binomtest(wins, wins + losses, 0.5).pvalue if wins + losses else 1.0), out_of_scope=oos, diagnostics=diagnostics, bootstrap_seed=SEED, bootstrap_repetitions=10000, scope='human-approved selected pilot, not large confirmatory evaluation')
    save(OUT / 'results.json', result)
    print(json.dumps(dict(overall=[r for r in rows if r['group'] == 'ALL'], paired=differences, discordance=result['recall_discordance'], out_of_scope=oos), indent=2))
if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--analyze', action='store_true')
    args = parser.parse_args()
    if args.run:
        execute()
    elif args.analyze:
        analyze()
    else:
        prepare()
