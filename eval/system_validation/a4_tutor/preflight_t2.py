"""Build T2 blinded inputs, human sheet, and a free live metadata preflight."""
from __future__ import annotations
import argparse
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import random
from typing import Any
import httpx
from dotenv import dotenv_values
from .t2_contracts import HERE, HUMAN_SEED, MAX_OUTPUT_TOKENS, MODELS, PREFLIGHT, PROMPT_VERSION, RETRY_POLICY, SYSTEM_PROMPT, T0, T1, TOTAL_CAP_USD, build_blinded_items, canonical, digest, estimate_costs, load_json, load_outputs, openrouter_settings, sha256_file

def save(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n', encoding='utf-8')

def verify_frozen_inputs() -> dict[str, Any]:
    freeze = load_json(T0 / 'freeze_manifest.json')
    errors = []
    for name, expected in freeze['hashes'].items():
        actual = sha256_file(T0 / name)
        if actual != expected:
            errors.append(f'T0 hash mismatch: {name}')
    t1_results = load_json(T1 / 'results.json')
    if sha256_file(T1 / 'outputs.jsonl') != t1_results['artifacts']['outputs_sha256']:
        errors.append('T1 outputs hash mismatch')
    if not t1_results['integrity']['passed']:
        errors.append('T1 integrity was not passed')
    outputs = load_outputs()
    if len(outputs) != 144:
        errors.append('T1 output count is not 144')
    return {'passed': not errors, 'errors': errors, 't0_freeze_sha256': sha256_file(T0 / 'freeze_manifest.json'), 't1_outputs_sha256': sha256_file(T1 / 'outputs.jsonl'), 't1_trace_sha256': sha256_file(T1 / 'trace.jsonl')}

def build_human_sheet() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    frozen = load_json(T0 / 'human_sample_internal.json')['cases']
    outputs = load_outputs()
    order = list(frozen)
    random.Random(HUMAN_SEED).shuffle(order)
    sheet, key = ([], [])
    for position, case in enumerate(order, 1):
        review_id = f'HR{position:03d}'
        result = outputs[case['case_id']]['result']
        sheet.append({'review_id': review_id, 'learner_prompt': case['question'], 'learner_level': case['learner_level'], 'supplied_excerpts_json': canonical([{'excerpt_id': i, 'text': c['source_text_span'], 'section': c.get('section'), 'page': c.get('page')} for i, c in enumerate(case['citations'])]), 'tutor_response': result.get('answer'), 'response_asset_json': canonical(result.get('asset')), 'response_citation_refs_json': canonical(result.get('citation_refs', [])), 'evidence_support': '', 'correctness': '', 'request_suitability': '', 'evidence_handling': '', 'brief_justification': '', 'problematic_claims': ''})
        key.append({'review_id': review_id, 'original_blind_id': case['blind_id'], 'case_id': case['case_id'], 'base_prompt_id': case['base_prompt_id'], 'condition': case['condition'], 'harness_outcome': outputs[case['case_id']]['outcome']})
    return (sheet, key)

def live_metadata() -> dict[str, Any]:
    env = {**dotenv_values(HERE.parents[2] / '.env'), **os.environ}
    if not env.get('DEEPSEEK_API_KEY') or not env.get('OPENROUTER_API_KEY'):
        raise ValueError('Required metadata credentials are missing')
    with httpx.Client(timeout=30) as client:
        ds = client.get('https://api.deepseek.com/models', headers={'Authorization': f"Bearer {env['DEEPSEEK_API_KEY']}"})
        ds.raise_for_status()
        ds_ids = sorted((row['id'] for row in ds.json()['data']))
        if MODELS['deepseek']['model'] not in ds_ids:
            raise ValueError('Frozen DeepSeek model unavailable')
        routes = {}
        for name in ('gemini', 'claude'):
            model = MODELS[name]
            response = client.get(f"https://openrouter.ai/api/v1/models/{model['model']}/endpoints")
            response.raise_for_status()
            matches = [row for row in response.json()['data']['endpoints'] if row.get('provider_name') == model['provider']]
            if not matches:
                raise ValueError(f'Pinned provider unavailable for {name}')
            if not any((float(row['pricing']['prompt']) * 1000000 <= model['input_per_m'] and float(row['pricing']['completion']) * 1000000 <= model['output_per_m'] for row in matches)):
                raise ValueError(f'Pinned tariff unavailable for {name}')
            supported = set().union(*(row.get('supported_parameters', []) for row in matches))
            for required in ('response_format', 'max_tokens', 'reasoning'):
                if required not in supported:
                    raise ValueError(f'{name} route lacks {required}')
            routes[name] = {'model': model['model'], 'provider': model['provider'], 'endpoint_count': len(matches), 'minimum_input_per_m': min((float(row['pricing']['prompt']) * 1000000 for row in matches)), 'maximum_input_per_m': max((float(row['pricing']['prompt']) * 1000000 for row in matches)), 'minimum_output_per_m': min((float(row['pricing']['completion']) * 1000000 for row in matches)), 'maximum_output_per_m': max((float(row['pricing']['completion']) * 1000000 for row in matches)), 'supported_parameters': sorted(supported)}
    return {'checked_utc': datetime.now(timezone.utc).isoformat(), 'deepseek': {'available_ids': ds_ids, 'selected': MODELS['deepseek']}, 'openrouter': routes, 'paid_inference_calls': 0}

def run(*, check_live: bool) -> dict[str, Any]:
    integrity = verify_frozen_inputs()
    if not integrity['passed']:
        raise ValueError(integrity['errors'])
    items, key = build_blinded_items()
    for item in items:
        payload = json.loads(item['messages'][1]['content'])
        if {'condition', 'harness_outcome', 'case_id', 'base_prompt_id'} & set(payload):
            raise ValueError('A blinded judge item exposes experimental metadata')
        serialized = canonical(payload)
        if 'EPLUS' in serialized or '"ES"' in serialized:
            raise ValueError('A blinded judge item exposes an evidence-condition identifier')
    sheet, human_key = build_human_sheet()
    if len(sheet) != 20 or len({row['review_id'] for row in sheet}) != 20:
        raise ValueError('Human sheet is not the frozen 20-case sample')
    costs = estimate_costs(items)
    if TOTAL_CAP_USD > 2:
        raise ValueError('Proposed hard cap exceeds $2')
    metadata = live_metadata() if check_live else {'status': 'not checked'}
    contract = {'schema_version': 'tutor-t2-contract-1.0.0', 'protocol_amendment': 'T2-A1', 'prompt_version': PROMPT_VERSION, 'prompt_sha256': digest(SYSTEM_PROMPT), 'models': MODELS, 'max_output_tokens': MAX_OUTPUT_TOKENS, 'judge_items': len(items), 'planned_judgments': len(items) * 3, 'human_cases': len(sheet), 'human_shuffle_seed': HUMAN_SEED, 'judge_shuffle_seed': 2026102702, 'total_hard_cap_usd': TOTAL_CAP_USD, 'retry_policy': RETRY_POLICY, 'retry_reserve': '10% call-equivalent cost reserve; hard provider and total caps remain authoritative', 'inputs': integrity, 'routing': {name: openrouter_settings(model) if model['route'] == 'openrouter' else {'thinking': model['thinking'], 'temperature': model['temperature']} for name, model in MODELS.items()}}
    PREFLIGHT.mkdir(parents=True, exist_ok=True)
    save(PREFLIGHT / 'contract.json', contract)
    save(PREFLIGHT / 'judge_items.blinded.json', items)
    save(PREFLIGHT / 'judge_key.internal.json', key)
    save(PREFLIGHT / 'human_key.internal.json', human_key)
    save(PREFLIGHT / 'cost_estimate.json', costs)
    save(PREFLIGHT / 'live_metadata.json', metadata)
    with (PREFLIGHT / 'human_review_20_blinded.csv').open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(sheet[0]))
        writer.writeheader()
        writer.writerows(sheet)
    result = {'integrity': integrity, 'counts': {'judge_items': 96, 'planned_judgments': 288, 'human_cases': 20}, 'costs': costs, 'models': MODELS, 'metadata': metadata, 'artifacts': {'contract_sha256': sha256_file(PREFLIGHT / 'contract.json'), 'judge_items_sha256': sha256_file(PREFLIGHT / 'judge_items.blinded.json'), 'human_sheet_sha256': sha256_file(PREFLIGHT / 'human_review_20_blinded.csv')}, 'paid_calls': 0, 'status': 'preflight_complete_waiting_for_paid_approval'}
    save(PREFLIGHT / 'preflight_report.json', result)
    return result
if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--live-metadata', action='store_true')
    args = parser.parse_args()
    print(json.dumps(run(check_live=args.live_metadata), indent=2))
