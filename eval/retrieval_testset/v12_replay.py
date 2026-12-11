"""Replay saved v1/v1.1 outputs through v1.2 query gates without providers."""
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
from .core import digest
from .v11 import source_reasons
from .v12 import GATE_VERSION, amend_plan, query_reasons
FLAGGED_V1_IDS = ('Q-KA04-T2-2', 'Q-KA04-T2-3', 'Q-KA04-T3-2', 'Q-KA04-T4-3', 'Q-KA05-T2-3', 'Q-KA05-T4-4')

def _read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))

def _read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]

def _score(query, qid, kind, source_id, plan):
    candidate = plan['candidates'][source_id]
    reasons = query_reasons(query, candidate, plan['v11_graph_names'], kind)
    return dict(query_id=qid, type=kind, source_id=source_id, query=query, pass_query_gate=not reasons, reasons=reasons)

def replay_v11(trace_path, plan):
    current_attempt = {}
    decisions = []
    for row in _read_jsonl(trace_path):
        if row['event'] == 'generation_attempt':
            current_attempt[row['query_id']] = row
        elif row['event'] == 'call_finished' and row.get('parent_id') in current_attempt:
            attempt = current_attempt[row['parent_id']]
            source_id = attempt['source_id']
            kind = next((s['type'] for s in plan['slots'] if s['query_id'] == row['parent_id']))
            try:
                raw = json.loads(row['raw_output'])
                query = raw['query']
                if not isinstance(query, str) or not query.strip():
                    raise ValueError('empty_or_nonstring_query')
                scored = _score(query, row['parent_id'], kind, source_id, plan)
            except (ValueError, KeyError, TypeError, json.JSONDecodeError):
                scored = dict(query_id=row['parent_id'], type=kind, source_id=source_id, query=None, pass_query_gate=False, reasons=['invalid_or_missing_query'])
            decisions.append(dict(**scored, call_id=row['call_id']))
    return decisions

def replay_v1(queries_path, plan):
    decisions = []
    for row in _read_json(queries_path):
        scored = _score(row['query'], row['query_id'], row['type'], row['source_id'], plan)
        scored['source_gate_reasons'] = source_reasons(plan['candidates'][row['source_id']], plan['v11_graph_names'])
        decisions.append(scored)
    return decisions

def summarize(rows):
    return dict(total=len(rows), passed=sum((r['pass_query_gate'] for r in rows)), rejected=sum((not r['pass_query_gate'] for r in rows)), rejection_rules=dict(Counter((reason for r in rows for reason in r['reasons']))))

def run_replay(root, output_dir):
    root, output_dir = (Path(root), Path(output_dir))
    if output_dir.exists():
        raise FileExistsError(f'Output already exists: {output_dir}')
    if not output_dir.resolve().is_relative_to((root / 'eval/retrieval_testset').resolve()):
        raise ValueError('Replay output must stay inside the retrieval-testset folder')
    artifacts = root / 'eval/retrieval_testset/artifacts'
    v11_plan_path = artifacts / 'v11_approved_50/source_plan.json'
    v11_plan = _read_json(v11_plan_path)
    v12_plan = amend_plan(v11_plan)
    v11_trace = artifacts / 'stage_a_v11_50_live/stage_a_trace.jsonl'
    v1_queries = artifacts / 'stage_a_20261018_live2/queries_internal.json'
    v11 = replay_v11(v11_trace, v12_plan)
    v1 = replay_v1(v1_queries, v12_plan)
    if len(v11) != 59 or len(v1) != 53:
        raise ValueError('Saved replay inputs do not have the expected 59/53 outputs')
    flagged = {q['query_id']: q for q in v1 if q['query_id'] in FLAGGED_V1_IDS}
    if set(flagged) != set(FLAGGED_V1_IDS) or any((q['pass_query_gate'] for q in flagged.values())):
        raise ValueError('A researcher-flagged v1 leak passed the v1.2 gate')
    report = dict(gate_version=GATE_VERSION, source_plan_sha256=v11_plan['plan_sha256'], proposed_v12_plan_sha256=v12_plan['plan_sha256'], input_sha256=dict(v11_trace=digest(_read_jsonl(v11_trace)), v1_queries=digest(_read_json(v1_queries))), v11=summarize(v11), v1=summarize(v1), flagged_v1={qid: dict(pass_query_gate=flagged[qid]['pass_query_gate'], reasons=flagged[qid]['reasons']) for qid in FLAGGED_V1_IDS}, v1_source_gate_failures=sum((bool(q['source_gate_reasons']) for q in v1)), note='Query-gate replay only; passing does not validate source/gold or answerability.', generated_utc=datetime.now(timezone.utc).isoformat())
    output_dir.mkdir(parents=True, exist_ok=False)
    (output_dir / 'replay_report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    (output_dir / 'v11_decisions.json').write_text(json.dumps(v11, indent=2) + '\n', encoding='utf-8')
    (output_dir / 'v1_decisions.json').write_text(json.dumps(v1, indent=2) + '\n', encoding='utf-8')
    (output_dir / 'proposed_v12_plan.json').write_text(json.dumps(v12_plan, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    return report
