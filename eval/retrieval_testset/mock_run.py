"""Synthetic offline exercise. Outputs are NOT a SWEBOK evaluation dataset."""
from pathlib import Path
import json
from .core import Candidate, KAS, digest, sample_plan, text_hash, overlap_report, known_gold
from .generation import generate, export_stage_a_csv
from .providers import Journal, TracedClient, MODELS
from .workflow import freeze, run_split, seal_heldout, write_json
from .audit import export_audit
from .judging import fleiss_kappa
from .metrics import report, write_qrels

def fixtures():
    candidates, documents = ([], {})
    for ka in [*KAS, 'KA01', 'KA07']:
        for targets in [1, 2] if ka in KAS else [1]:
            for i in range(16):
                ids = tuple((f'{ka}-fixture-{targets}-{i}-{j}' for j in range(targets)))
                names = tuple((f'Synthetic subject {cid}' for cid in ids))
                sentence = f'Evidence case {ka} {targets} {i} explains relationships and their observable consequences.'
                sources = tuple((dict(concept_id=cid, sentence_id=f'{cid}:E1', sentence_sha256=text_hash(sentence), source_kind='synthetic_fixture', section='Offline mock section', pdf_page_start=1, pdf_page_end=1) for cid in ids))
                candidates.append(Candidate(ka, ids, names, sentence, sources))
                if ka in KAS:
                    for cid, name in zip(ids, names):
                        documents[cid] = dict(concept_id=cid, name=name, aliases=[], text=sentence, provenance_text=sentence)
    return (candidates, documents)

def generator_provider(**kwargs):
    payload = json.loads(kwargs['messages'][1]['content'])
    result = {'query': f'How does the described relationship work in example {digest(payload)[:12]}?'}
    if 'out-of-scope source' in kwargs['messages'][0]['content']:
        result['subject'] = 'observable consequences'
    return {'content': json.dumps(result)}

def judge_provider(offset):

    def provider(**kwargs):
        payload = json.loads(kwargs['messages'][1]['content'])
        verdicts = []
        for c in payload['concepts']:
            n = int(digest([payload['query'], c['concept_id']])[:6], 16)
            vote = int(n % 4 == 0 or (n % 4 == 1 and offset < 2))
            verdicts.append(dict(concept_id=c['concept_id'], relevant=vote))
        return {'content': json.dumps({'verdicts': verdicts}), 'provider': 'GMICloud' if offset == 1 else 'Mock Llama provider' if offset == 2 else None, 'usage': {'prompt_tokens': 0, 'completion_tokens': 0, 'completion_tokens_details': {'reasoning_tokens': 0}}}
    return provider

def run_mock(directory, seed=20261018):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    candidates, documents = fixtures()
    plan = sample_plan(candidates, seed)
    journal = Journal(directory / 'calls.jsonl')
    queries = generate(plan, TracedClient(MODELS['generator'], generator_provider, journal))
    export_stage_a_csv(directory / 'stage_a_queries_for_review.csv', queries)
    clients = [TracedClient(MODELS[key], judge_provider(i), journal) for i, key in enumerate(('deepseek', 'qwen', 'llama'))]
    config = {'seed': seed, 'models': [c.model.model_id for c in clients], 'mock': True}
    manifest = freeze(directory, plan, queries, documents, config, mock=True)
    ids = sorted(documents)

    def retriever(query):
        shift = int(digest(query)[:6], 16) % (len(ids) - 30)
        rankings = {s: [(cid, float(20 - j)) for j, cid in enumerate(ids[shift + i:shift + i + 12])] for i, s in enumerate(('hybrid', 'embedding', 'bm25'))}
        return (rankings, {'mock': True, 'defaults_unmodified': True})
    runs, panel = ({s: {} for s in ('hybrid', 'embedding', 'bm25')}, [])
    for split in ('development', 'heldout'):
        if split == 'heldout':
            seal_heldout(directory, manifest)
        part_runs, part_panel = run_split(directory, manifest, queries, documents, retriever, clients, split, seed)
        if split == 'development':
            dev_audit = export_audit(directory / 'stage_b_dev_audit.csv', part_panel, queries, documents, seed)
            write_json(directory / 'stage_b_dev_audit_identity_map.json', dev_audit)
        for s in runs:
            runs[s].update(part_runs[s])
        panel.extend(part_panel)
    audit = export_audit(directory / 'human_audit.csv', panel, queries, documents, seed)
    write_json(directory / 'audit_identity_map.json', audit)
    result = dict(mock=True, disclaimer='Engineering fixture only; no scientific performance claim', queries=len(queries), calls_started=sum((r['event'] == 'call_started' for r in journal.records())), panel_pairs=len(panel), agreement=fleiss_kappa([p['votes'] for p in panel]), overlap=overlap_report(queries), metrics=report(queries, runs, panel, seed), audit_rows=audit['n'])
    write_json(directory / 'mock_report.json', result)
    write_qrels(directory / 'known_item.qrels', known_gold(queries))
    write_qrels(directory / 'panel_raw.qrels', result['metrics']['per_query_panel_gold'])
    return result
