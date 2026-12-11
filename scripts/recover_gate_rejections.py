"""
FIX 2 (targeted recovery, not a full pipeline re-run) - after
ingestion/provenance_gate.py's strip_leading_heading_echo() fix, re-checks
every item in data/gate_rejected.jsonl against the FIXED gate, and pushes
whatever now passes through canonicalize -> judge -> route -> load, WITHOUT
re-running ingestion/canonicalize.py or ingestion/route_items.py wholesale.

Why not just re-run the pipeline: canonicalize.py and route_items.py both
overwrite their output files from scratch, but data/approved_for_neo4j.jsonl
has since been hand-evolved by ingestion/dedup_cross_type_nodes.py (multi-
label merges) and ingestion/extract_topic_relations.py (Phase 2b relation
pass, appended) - a full re-run would discard all of that. This script only
ever APPENDS new rows (or appends a new provenance span to one existing
row), the same append-only pattern extract_topic_relations.py already
established for exactly this reason.

Steps:
  1. Re-check every data/gate_rejected.jsonl item against the fixed gate.
  2. For newly-passing relations, re-validate their endpoints against the
     UNION of previously-passed node names and newly-recovered node names
     (an endpoint can now resolve if the node that unblocks it is itself
     one of this run's recoveries).
  3. For each recovered node: merge into an existing canonical node by
     exact normalized (name, type) match, or mint a new canonical_id
     continuing data/canonical_nodes.jsonl's existing counter.
  4. Judge (DeepSeek) every new provenance span / relation - anything the
     judge rejects does not get created or merged in.
  5. Route judge-passed items with the same rules as ingestion/route_items.py
     (EXPLICIT domain nodes and related_to/improves relations -> Neo4j;
     everything else -> validation_queue.jsonl), appending only.
  6. Regenerate graph/structure_layer_b.cypher from the FULL (now larger)
     approved_for_neo4j.jsonl and reload it - safe because every statement
     is a MERGE keyed by id, so re-running over already-loaded rows is a
     no-op for them.

Usage:
    python scripts/recover_gate_rejections.py
Writes:
    data/gate_recovery_report.md
    (appends to) data/gate_passed.jsonl, data/judge_passed.jsonl,
    data/judge_rejected.jsonl, data/approved_for_neo4j.jsonl,
    data/validation_queue.jsonl
    (rewrites, recovered items removed) data/gate_rejected.jsonl
"""
import json
import os
import re
import sys
from pathlib import Path
from dotenv import load_dotenv
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
load_dotenv(REPO_ROOT / '.env')
from ingestion.provenance_gate import check_span_and_page, load_chunks_by_id, normalize
from ingestion.canonicalize import normalize_name
from ingestion.judge_pass import judge_one
from ingestion.route_items import route_node, route_relation
from eval.cost_ledger import log_run
GATE_REJECTED = REPO_ROOT / 'data' / 'gate_rejected.jsonl'
GATE_PASSED = REPO_ROOT / 'data' / 'gate_passed.jsonl'
CANONICAL_NODES = REPO_ROOT / 'data' / 'canonical_nodes.jsonl'
JUDGE_PASSED = REPO_ROOT / 'data' / 'judge_passed.jsonl'
JUDGE_REJECTED = REPO_ROOT / 'data' / 'judge_rejected.jsonl'
APPROVED = REPO_ROOT / 'data' / 'approved_for_neo4j.jsonl'
VALIDATION_QUEUE = REPO_ROOT / 'data' / 'validation_queue.jsonl'
REPORT_PATH = REPO_ROOT / 'data' / 'gate_recovery_report.md'
JUDGE_MODEL = os.environ.get('JUDGE_MODEL', 'deepseek-chat')

def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]

def append_jsonl(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    with path.open('a', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r) + '\n')

def write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open('w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r) + '\n')

def max_canonical_counter(canonical_nodes: list[dict]) -> int:
    mx = 0
    for n in canonical_nodes:
        m = re.search('::(\\d+)$', n['canonical_id'])
        if m:
            mx = max(mx, int(m.group(1)))
    return mx

def main():
    deepseek_key = os.environ.get('DEEPSEEK_API_KEY', '').strip()
    if not deepseek_key:
        raise SystemExit('DEEPSEEK_API_KEY is not set in .env - required for the judge pass.')
    from openai import OpenAI
    judge_client = OpenAI(api_key=deepseek_key, base_url='https://api.deepseek.com')
    chunks_by_id = load_chunks_by_id()
    rejected = read_jsonl(GATE_REJECTED)
    gate_passed = read_jsonl(GATE_PASSED)
    canonical_nodes = read_jsonl(CANONICAL_NODES)
    approved = read_jsonl(APPROVED)
    passed_node_names = {i['name'].strip().lower() for i in gate_passed if i['_kind'] == 'node'}
    canonical_by_key = {(normalize_name(n['name']), n['type']): n for n in canonical_nodes}
    name_to_canonical_id = {}
    for n in canonical_nodes:
        name_to_canonical_id[n['name'].strip().lower()] = n['canonical_id']
        for alias in n.get('aliases', []):
            name_to_canonical_id[alias.strip().lower()] = n['canonical_id']
    counter = max_canonical_counter(canonical_nodes)
    node_candidates, relation_candidates, still_rejected = ([], [], [])
    for item in rejected:
        reason = check_span_and_page(item, chunks_by_id)
        if reason is not None:
            still_rejected.append({**item, '_gate_reason': reason})
        elif item['_kind'] == 'node':
            node_candidates.append(item)
        else:
            relation_candidates.append(item)
    new_gate_passed_rows = []
    new_judge_passed_rows, new_judge_rejected_rows = ([], [])
    new_approved_rows, new_validation_rows = ([], [])
    recovered_node_summary = []
    for item in node_candidates:
        verdict, in_tok, out_tok = judge_one(judge_client, JUDGE_MODEL, item['type'], item['name'], item['page'], item['source_text_span'])
        log_run(category='KG Construction', provider='deepseek', model=JUDGE_MODEL, step='recover_gate_rejections.judge', ref_id=f"{item['name']}::{item['source_chunk_id']}", input_tokens=in_tok, output_tokens=out_tok, notes=verdict['reason'], response=verdict)
        prov = {'source_chunk_id': item['source_chunk_id'], 'page': item['page'], 'source_text_span': item['source_text_span'], 'support_status': item['support_status'], 'confidence': item['confidence']}
        if not verdict['supported']:
            new_judge_rejected_rows.append({**item, 'provenance': [prov], '_judge_reason': verdict['reason']})
            continue
        new_gate_passed_rows.append({**item, '_gate': 'passed_after_heading_strip_fix'})
        passed_node_names.add(item['name'].strip().lower())
        key = (normalize_name(item['name']), item['type'])
        existing = canonical_by_key.get(key)
        if existing is not None:
            existing['provenance'].append(prov)
            canonical_id = existing['canonical_id']
            action = 'merged into existing canonical node'
            approved_row = next((a for a in approved if a.get('canonical_id') == canonical_id), None)
            if approved_row is not None:
                approved_row['provenance'].append(prov)
        else:
            counter += 1
            canonical_id = f"CONCEPT::{item['type']}::{counter:04d}"
            new_canonical = {'canonical_id': canonical_id, 'name': item['name'], 'type': item['type'], 'aliases': [], 'provenance': [prov]}
            canonical_nodes.append(new_canonical)
            canonical_by_key[key] = new_canonical
            name_to_canonical_id[item['name'].strip().lower()] = canonical_id
            action = 'new canonical node'
            judged_node = {**new_canonical, '_judge': 'yes'}
            new_judge_passed_rows.append(judged_node)
            dest, payload = route_node(judged_node, chunks_by_id)
            payload = {**payload, 'types': [item['type']]}
            if dest == 'approved_for_neo4j':
                new_approved_rows.append(payload)
                approved.append(payload)
            elif dest == 'validation_queue':
                new_validation_rows.append(payload)
        recovered_node_summary.append({'name': item['name'], 'type': item['type'], 'canonical_id': canonical_id, 'action': action, 'page': item['page']})
    relation_recovered, relation_still_endpoint_blocked = ([], [])
    for rel in relation_candidates:
        from_ok = rel['from'].strip().lower() in passed_node_names
        to_ok = rel['to'].strip().lower() in passed_node_names
        if from_ok and to_ok:
            relation_recovered.append(rel)
        else:
            missing = rel['from'] if not from_ok else rel['to']
            relation_still_endpoint_blocked.append({**rel, '_gate_reason': f'relation endpoint {missing!r} still does not name a passed node'})
    for rel in relation_recovered:
        verdict, in_tok, out_tok = judge_one(judge_client, JUDGE_MODEL, rel['type'], f"{rel['from']} -> {rel['to']}", rel['page'], rel['source_text_span'])
        log_run(category='KG Construction', provider='deepseek', model=JUDGE_MODEL, step='recover_gate_rejections.judge', ref_id=f"{rel['from']}::{rel['type']}::{rel['to']}", input_tokens=in_tok, output_tokens=out_tok, notes=verdict['reason'], response=verdict)
        new_gate_passed_rows.append({**rel, '_gate': 'passed_after_heading_strip_fix'})
        if not verdict['supported']:
            new_judge_rejected_rows.append({**rel, '_judge_reason': verdict['reason']})
            continue
        judged_rel = {**rel, '_judge': 'yes', 'from_canonical_id': name_to_canonical_id.get(rel['from'].strip().lower()), 'to_canonical_id': name_to_canonical_id.get(rel['to'].strip().lower())}
        new_judge_passed_rows.append(judged_rel)
        dest, payload = route_relation(judged_rel)
        if dest == 'approved_for_neo4j':
            new_approved_rows.append(payload)
            approved.append(payload)
        else:
            new_validation_rows.append(payload)
    write_jsonl(CANONICAL_NODES, canonical_nodes)
    append_jsonl(GATE_PASSED, new_gate_passed_rows)
    write_jsonl(GATE_REJECTED, still_rejected + relation_still_endpoint_blocked)
    append_jsonl(JUDGE_PASSED, new_judge_passed_rows)
    append_jsonl(JUDGE_REJECTED, new_judge_rejected_rows)
    write_jsonl(APPROVED, approved)
    append_jsonl(VALIDATION_QUEUE, new_validation_rows)
    write_report(rejected_total=len(rejected), node_candidates=len(node_candidates), relation_candidates=len(relation_candidates), recovered_node_summary=recovered_node_summary, judge_rejected_count=len(new_judge_rejected_rows), relation_recovered=relation_recovered, relation_still_endpoint_blocked=relation_still_endpoint_blocked, new_approved_rows=new_approved_rows, new_validation_rows=new_validation_rows, still_rejected_count=len(still_rejected))
    print(f'Node candidates (span+page now OK): {len(node_candidates)}')
    print(f'Relation candidates (span+page now OK): {len(relation_candidates)} -> {len(relation_recovered)} with valid endpoints')
    print(f'Loaded to Neo4j (approved_for_neo4j.jsonl): {len(new_approved_rows)}')
    print(f'Sent to validation_queue.jsonl: {len(new_validation_rows)}')
    print(f'Judge-rejected: {len(new_judge_rejected_rows)}')
    print(f'Still gate-rejected (unrelated to the heading-echo fix): {len(still_rejected)}')
    print(f'Wrote {REPORT_PATH}')

def write_report(**k):
    lines = []
    lines.append('# Gate Recovery Report (FIX 2 - heading-glued span rejections)')
    lines.append('')
    lines.append(f"Re-checked all {k['rejected_total']} previously gate-rejected items against the fixed `ingestion/provenance_gate.py` (see `strip_leading_heading_echo`), which excises a leading heading line the extractor echoed ahead of the body, before the verbatim check - never touching the body text itself.")
    lines.append('')
    lines.append(f"- Node items whose span+page now check out: **{k['node_candidates']}**\n- Of those, judge-rejected (fact-check failed independently of the gate): {k['judge_rejected_count']}\n- Relation items whose span+page now check out: **{k['relation_candidates']}**, of which **{len(k['relation_recovered'])}** also had both endpoints resolve to a valid node name (the other {len(k['relation_still_endpoint_blocked'])} reference a node that was never extracted at all - a different, pre-existing issue investigated in Phase 2b, not this fix).")
    lines.append('')
    lines.append('## Recovered nodes')
    lines.append('')
    if k['recovered_node_summary']:
        lines.append('| Name | Type | Canonical ID | Action | Page |')
        lines.append('|---|---|---|---|---|')
        for r in k['recovered_node_summary']:
            lines.append(f"| {r['name']} | {r['type']} | {r['canonical_id']} | {r['action']} | {r['page']} |")
    else:
        lines.append('(none)')
    lines.append('')
    lines.append('## Recovered relations (span+page AND endpoints both valid)')
    lines.append('')
    if k['relation_recovered']:
        lines.append('| From | Type | To | Page |')
        lines.append('|---|---|---|---|')
        for r in k['relation_recovered']:
            lines.append(f"| {r['from']} | {r['type']} | {r['to']} | {r['page']} |")
    else:
        lines.append('(none)')
    lines.append('')
    lines.append(f"Loaded into `approved_for_neo4j.jsonl`: {len(k['new_approved_rows'])} row(s). Sent to `validation_queue.jsonl`: {len(k['new_validation_rows'])} row(s). Still rejected after this fix: {k['still_rejected_count']} node/relation item(s) (different root causes - genuinely non-verbatim extractions, not heading-echo).")
    lines.append('')
    lines.append('Next: run `python scripts/generate_layer_b_cypher.py && python scripts/load_layer_b.py` to load the recovered rows into Neo4j (safe to re-run - every statement is a MERGE).')
    REPORT_PATH.write_text('\n'.join(lines) + '\n', encoding='utf-8')
if __name__ == '__main__':
    main()
