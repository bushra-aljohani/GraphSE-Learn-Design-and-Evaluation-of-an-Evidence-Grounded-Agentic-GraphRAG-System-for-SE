"""Frozen inputs and one-shot held-out evaluation, usable with injected mocks."""
from pathlib import Path
import json
import time
from .core import VERSION, SYSTEMS, canonical, digest, validate_plan, name_leaks
from .generation import SYSTEM as GENERATOR_PROMPT
from .judging import SYSTEM as JUDGE_PROMPT, judge_query, fleiss_kappa
from .providers import Journal, MODELS
from .ranking import pool_union, checked_ranking

def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')

def write_jsonl(path, values):
    with Path(path).open('w', encoding='utf-8') as f:
        for value in values:
            f.write(canonical({'schema_version': VERSION, **value}) + '\n')

def freeze(directory, plan, queries, documents, config, *, mock):
    validate_plan(plan)
    expected = len(plan['slots'])
    if len(queries) != expected or {q['query_id'] for q in queries} != {s['query_id'] for s in plan['slots']}:
        raise ValueError(f'Freeze requires all {expected} complete queries')
    slots = {s['query_id']: s for s in plan['slots']}
    for q in queries:
        if q['query_id'] not in slots or any((q[k] != slots[q['query_id']][k] for k in ('ka', 'type', 'split', 'in_scope'))):
            raise ValueError('Query stratum changed after allocation')
        if q['plan_sha256'] != plan['plan_sha256'] or bool(q['mock']) != mock:
            raise ValueError('Query plan/mode mismatch')
        if name_leaks(q['query'], q['source_names']):
            raise ValueError('Name leakage at freeze')
    if not mock:
        raise PermissionError('Real freeze is blocked pending approved paid-generation preflight')
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    code = {p.name: digest(p.read_text(encoding='utf-8')) for p in Path(__file__).parent.glob('*.py')}
    manifest = dict(schema_version=VERSION, mock=mock, plan_sha256=plan['plan_sha256'], queries_sha256=digest(queries), corpus_sha256=digest(documents), config=config, generator_prompt_sha256=digest(GENERATOR_PROMPT), judge_prompt_sha256=digest(JUDGE_PROMPT), code_sha256=code, seed=plan['seed'], judge_models=config.get('models', [MODELS[k].model_id for k in ('deepseek', 'qwen', 'llama')]))
    manifest['freeze_sha256'] = digest(manifest)
    with (root / 'freeze.json').open('x', encoding='utf-8') as f:
        f.write(canonical(manifest))
    write_json(root / 'split.json', plan)
    write_json(root / 'documents.json', documents)
    write_jsonl(root / 'queries.jsonl', queries)
    return manifest

def seal_heldout(directory, manifest):
    """Stage C gate: development must be complete before one held-out run."""
    root = Path(directory)
    if json.loads((root / 'freeze.json').read_text(encoding='utf-8')) != manifest:
        raise ValueError('Collection manifest changed')
    journal = Journal(root / 'development.jsonl')
    if not any((r['event'] == 'split_complete' and r['split'] == 'development' for r in journal.records())):
        raise ValueError('Development run is incomplete')
    runs_path, panel_path = (root / 'development.runs.json', root / 'development.panel.jsonl')
    if not runs_path.exists() or not panel_path.exists():
        raise ValueError('Development outputs are missing')
    seal = dict(freeze_sha256=manifest['freeze_sha256'], development_runs_sha256=digest(runs_path.read_text(encoding='utf-8')), development_panel_sha256=digest(panel_path.read_text(encoding='utf-8')), judge_models=manifest['judge_models'], seed=manifest['seed'], mock=manifest['mock'])
    seal['seal_sha256'] = digest(seal)
    with (root / 'heldout.sealed.json').open('x', encoding='utf-8') as f:
        f.write(canonical(seal))
    return seal

def run_split(directory, manifest, queries, documents, retriever, clients, split, seed):
    if split not in ('development', 'heldout'):
        raise ValueError('Unknown split')
    if seed != manifest['seed']:
        raise ValueError('Run seed differs from frozen allocation')
    if digest(queries) != manifest['queries_sha256'] or digest(documents) != manifest['corpus_sha256']:
        raise ValueError('Frozen inputs changed')
    if not manifest['mock'] or any((not c.mock for c in clients)):
        raise PermissionError('Offline execution only')
    if [c.model.model_id for c in clients] != manifest['judge_models']:
        raise ValueError('Judge models changed after freeze')
    root = Path(directory)
    disk_manifest = json.loads((root / 'freeze.json').read_text(encoding='utf-8'))
    if disk_manifest != manifest:
        raise ValueError('Freeze mismatch')
    if digest({k: v for k, v in manifest.items() if k != 'freeze_sha256'}) != manifest['freeze_sha256']:
        raise ValueError('Invalid freeze integrity hash')
    current_code = {p.name: digest(p.read_text(encoding='utf-8')) for p in Path(__file__).parent.glob('*.py')}
    if current_code != manifest['code_sha256']:
        raise ValueError('Code changed after freeze')
    if split == 'heldout':
        seal = json.loads((root / 'heldout.sealed.json').read_text(encoding='utf-8')) if (root / 'heldout.sealed.json').exists() else None
        if not seal or seal['freeze_sha256'] != manifest['freeze_sha256'] or digest({k: v for k, v in seal.items() if k != 'seal_sha256'}) != seal['seal_sha256']:
            raise ValueError('Held-out stage is not sealed after complete development')
        if seal['development_runs_sha256'] != digest((root / 'development.runs.json').read_text(encoding='utf-8')):
            raise ValueError('Development outputs changed after held-out seal')
        if seal['development_panel_sha256'] != digest((root / 'development.panel.jsonl').read_text(encoding='utf-8')):
            raise ValueError('Development judgments changed after held-out seal')
    with (root / f'{split}.started.json').open('x', encoding='utf-8') as f:
        f.write(canonical({'freeze_sha256': manifest['freeze_sha256'], 'state': 'started'}))
    journal = Journal(root / f'{split}.jsonl')
    runs, panel = ({s: {} for s in SYSTEMS}, [])
    for query in [q for q in queries if q['split'] == split]:
        qid = query['query_id']
        journal.append('retrieval_started', query_id=qid)
        started = time.perf_counter()
        try:
            ranked, trace = retriever(query['query'])
            pool = pool_union(ranked)
            if any((cid not in documents for rows in ranked.values() for cid, _ in rows)):
                raise ValueError('Ranked node missing from frozen corpus')
            journal.append('retrieval_finished', query_id=qid, runs=ranked, trace=trace, pool=pool, latency_ms=1000 * (time.perf_counter() - started))
            votes = judge_query(query, pool, documents, clients, seed)
        except Exception as exc:
            journal.append('query_failed', query_id=qid, error_type=type(exc).__name__)
            raise
        for system in SYSTEMS:
            runs[system][qid] = checked_ranking(ranked[system])
        for p in votes:
            journal.append('panel_pair', **p)
        panel.extend(votes)
        journal.append('query_complete', query_id=qid, pool_size=len(pool))
    write_json(root / f'{split}.runs.json', runs)
    write_jsonl(root / f'{split}.panel.jsonl', panel)
    journal.append('split_complete', split=split, agreement=fleiss_kappa([p['votes'] for p in panel]))
    return (runs, panel)
