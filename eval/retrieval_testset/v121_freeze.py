"""Freeze the researcher-reviewed Stage A collection before any retrieval."""
import csv
import hashlib
import json
from pathlib import Path
from .core import canonical, digest, overlap_report, validate_plan
from .v11 import STOPWORDS
from .v121 import GATE_VERSION, overlap_partition
REPLACED_IDS = ('Q-KA05-T1-4', 'Q-KA05-T2-4', 'Q-KA05-T1-3', 'Q-KA03-T1-3', 'Q-OOS-KA14-2')

def _file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def freeze_final(directory, plan, queries, *, original_queries_sha256, replacement_trace_sha256, review_reasons):
    validate_plan(plan)
    if len(plan['slots']) != 49 or len(queries) != 49:
        raise ValueError('Final freeze requires 49 planned and accepted queries')
    by_id = {q['query_id']: q for q in queries}
    if len(by_id) != 49 or set(by_id) != {s['query_id'] for s in plan['slots']}:
        raise ValueError('Final query IDs differ from the 49-slot plan')
    if {q['query_id'] for q in queries if q.get('replaced')} != set(REPLACED_IDS):
        raise ValueError('Exactly the five approved replacement rows are required')
    for slot in plan['slots']:
        q = by_id[slot['query_id']]
        if q['plan_sha256'] != plan['plan_sha256'] or any((q[k] != slot[k] for k in ('ka', 'type', 'split', 'in_scope'))) or q['source_id'] not in slot['candidate_queue']:
            raise ValueError('Final query provenance or allocation mismatch')
    ordered = [by_id[slot['query_id']] for slot in plan['slots']]
    rows, overlap = overlap_partition(ordered)
    if sum((q['split'] == 'development' for q in rows)) != 16 or sum((q['split'] == 'heldout' for q in rows)) != 33:
        raise ValueError('Expected fixed 16/33 split')
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=False)
    internal = root / 'queries_internal.jsonl'
    with internal.open('x', encoding='utf-8') as f:
        for row in rows:
            f.write(canonical(row) + '\n')
    columns = ['query_id', 'KA', 'type', 'split', 'query', 'source sentence', 'gold concept name(s)', 'replaced', 'content_word_overlap', 'longest_verbatim_run', 'overlap_half', 'keep', 'flag', 'reason']
    review = root / 'queries_for_review.csv'
    with review.open('x', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for q in rows:
            writer.writerow({'query_id': q['query_id'], 'KA': q['ka'], 'type': q['type'], 'split': q['split'], 'query': q['query'], 'source sentence': q['source_sentence'], 'gold concept name(s)': ' | '.join((plan['v11_gold_names'][cid] for cid in q['concept_ids'])), 'replaced': 'yes' if q.get('replaced') else 'no', 'content_word_overlap': f"{q['content_word_overlap']:.8f}", 'longest_verbatim_run': q['longest_verbatim_run'], 'overlap_half': q['overlap_half'], 'keep': '', 'flag': '', 'reason': ''})
    manifest = dict(stage='A-v1.2.1', plan_sha256=plan['plan_sha256'], seed=plan['seed'], query_count=49, development_count=16, heldout_count=33, review_shortfall=plan['review_shortfall'], structural_shortfall=plan['structural_shortfall'], replacement_gate_version=GATE_VERSION, replaced_query_ids=list(REPLACED_IDS), replacement_review_reasons=review_reasons, original_queries_sha256=original_queries_sha256, replacement_trace_sha256=replacement_trace_sha256, query_set_sha256=digest(rows), internal_jsonl_sha256=_file_sha256(internal), review_csv_sha256=_file_sha256(review), overlap_median=overlap['median'], overlap_protocol=overlap, low_overlap_ids=sorted((q['query_id'] for q in rows if q['overlap_half'] == 'low')), high_overlap_ids=sorted((q['query_id'] for q in rows if q['overlap_half'] == 'high')), development_heldout_overlap=overlap_report(rows), mcq_excluded_concepts_sha256=digest(plan['excluded_concepts']), stopwords_sha256=digest(sorted(STOPWORDS)), source_plan_parent_sha256=plan['v12_parent_plan_sha256'], stage_b_gate='researcher confirmation required; 16 development queries only')
    manifest['freeze_sha256'] = digest(manifest)
    (root / 'freeze.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    return manifest
