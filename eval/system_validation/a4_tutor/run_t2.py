"""Execute the approved frozen T2 three-family Tutor-response panel."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
import uuid
from typing import Any
from dotenv import dotenv_values
from openai import OpenAI
from eval.system_validation.a4_tutor.t2_contracts import MAX_OUTPUT_TOKENS, MODELS, PREFLIGHT, RETRY_POLICY, TOTAL_CAP_USD, aggregate_category, canonical, digest, estimate_tokens, openrouter_settings, parse_verdict, sha256_file
HERE = Path(__file__).resolve().parent
OUT = HERE / 'artifacts' / 't2_run_20261027'
TRACE = OUT / 'trace.jsonl'
JUDGMENTS = OUT / 'judgments.jsonl'
STATUS = OUT / 'status.json'
EXPECTED_CONTRACT_SHA = 'fc27fac8918532a1c576d7d29f001108f9ed1913931afca47b065964c7bdf170'
EXPECTED_ITEMS_SHA = 'c32763534ba0c02dfa63eb2315b0a8c28a6a9b8069700ba40cbfeb1da7b7c514'

class GateError(RuntimeError):
    pass

class FormatError(RuntimeError):
    pass

def utc() -> str:
    return datetime.now(timezone.utc).isoformat()

def append(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(record, ensure_ascii=False, separators=(',', ':')) + '\n')

def event(name: str, **fields: Any) -> None:
    append(TRACE, {'utc': utc(), 'event': name, **fields})

def save(path: Path, value: Any, *, exclusive: bool=False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = 'x' if exclusive else 'w'
    with path.open(mode, encoding='utf-8') as handle:
        json.dump(value, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write('\n')

def load_items() -> list[dict[str, Any]]:
    contract = PREFLIGHT / 'contract.json'
    items_path = PREFLIGHT / 'judge_items.blinded.json'
    if sha256_file(contract) != EXPECTED_CONTRACT_SHA:
        raise GateError('Frozen T2 contract hash mismatch')
    if sha256_file(items_path) != EXPECTED_ITEMS_SHA:
        raise GateError('Frozen blinded item hash mismatch')
    items = json.loads(items_path.read_text(encoding='utf-8'))
    if len(items) != 96 or len({row['blind_id'] for row in items}) != 96:
        raise GateError('Frozen T2 item boundary changed')
    return items

def load_keys() -> dict[str, str]:
    env = {**dotenv_values(HERE.parents[2] / '.env'), **os.environ}
    result = {'deepseek': env.get('DEEPSEEK_API_KEY'), 'openrouter': env.get('OPENROUTER_API_KEY')}
    if not all(result.values()):
        raise GateError('Required judge credential missing')
    return result

def load_judgments() -> list[dict[str, Any]]:
    if not JUDGMENTS.exists():
        return []
    return [json.loads(line) for line in JUDGMENTS.read_text(encoding='utf-8').splitlines() if line.strip()]

def transient(exc: BaseException) -> bool:
    status = getattr(exc, 'status_code', None)
    return status == 429 or (isinstance(status, int) and 500 <= status <= 599) or type(exc).__name__ in {'APIConnectionError', 'APITimeoutError', 'ConnectError', 'ReadTimeout'}

def retry_delay(exc: BaseException, index: int) -> float:
    response = getattr(exc, 'response', None)
    header = None if response is None else response.headers.get('retry-after')
    try:
        return max(0.0, float(header)) if header is not None else RETRY_POLICY['transport']['backoff_seconds'][index]
    except (TypeError, ValueError):
        return RETRY_POLICY['transport']['backoff_seconds'][index]

def cost_of(judge: str, data: dict[str, Any]) -> tuple[float, str]:
    usage = data.get('usage') or {}
    if any((type(usage.get(name)) is not int or usage[name] < 0 for name in ('prompt_tokens', 'completion_tokens'))):
        raise GateError('Missing token accounting')
    if MODELS[judge]['route'] == 'openrouter':
        cost = usage.get('cost')
        if not isinstance(cost, (int, float)) or cost < 0:
            raise GateError('OpenRouter cost accounting missing')
        return (float(cost), 'provider_reported')
    model = MODELS[judge]
    value = (usage['prompt_tokens'] * model['input_per_m'] + usage['completion_tokens'] * model['output_per_m']) / 1000000
    return (value, 'frozen_peak_tariff_estimate')

def reasoning_tokens(data: dict[str, Any]) -> int | None:
    usage = data.get('usage') or {}
    details = usage.get('completion_tokens_details') or {}
    values = [usage.get('reasoning_tokens'), details.get('reasoning_tokens'), data.get('reasoning_tokens')]
    present = [value for value in values if value is not None]
    if any((type(value) is not int or value < 0 for value in present)):
        raise GateError('Invalid reasoning token accounting')
    return max(present) if present else None

def validate_response(judge: str, item_id: str, data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    model = MODELS[judge]
    if data.get('model') != model['model']:
        raise GateError(f'Serving model mismatch for {judge}')
    if model['route'] == 'openrouter' and data.get('provider') != model['provider']:
        raise GateError(f'Serving provider mismatch for {judge}')
    choices = data.get('choices') or []
    if len(choices) != 1 or choices[0].get('finish_reason') != 'stop':
        raise FormatError('Incomplete verdict')
    message = choices[0].get('message') or {}
    count = reasoning_tokens(data)
    has_reasoning = bool(message.get('reasoning') or message.get('reasoning_content') or message.get('reasoning_details'))
    if has_reasoning or count not in (None, 0):
        raise GateError(f'Reasoning was present for {judge}')
    content = message.get('content') or ''
    try:
        raw = json.loads(content)
        verdict = parse_verdict(raw, item_id)
    except (json.JSONDecodeError, ValueError) as exc:
        raise FormatError(str(exc)) from exc
    usage = data.get('usage') or {}
    if usage['completion_tokens'] > MAX_OUTPUT_TOKENS:
        raise GateError('Completion exceeded frozen maximum')
    return (verdict, {'prompt_tokens': usage['prompt_tokens'], 'completion_tokens': usage['completion_tokens'], 'reasoning_tokens': count, 'served_model': data.get('model'), 'served_provider': data.get('provider') or model['provider']})

def request_settings(judge: str, messages: list[dict[str, str]]) -> dict[str, Any]:
    model = MODELS[judge]
    settings: dict[str, Any] = {'model': model['model'], 'messages': messages, 'max_tokens': MAX_OUTPUT_TOKENS, 'response_format': {'type': 'json_object'}}
    if model['temperature'] is not None:
        settings['temperature'] = model['temperature']
    if judge == 'deepseek':
        settings['extra_body'] = {'thinking': model['thinking']}
    else:
        settings['extra_body'] = openrouter_settings(model)
    return settings

def reserve(judge: str, messages: list[dict[str, str]], spent: dict[str, float]) -> float:
    model = MODELS[judge]
    _, input_tokens = estimate_tokens(messages)
    amount = (input_tokens * model['input_per_m'] + MAX_OUTPUT_TOKENS * model['output_per_m']) / 1000000
    if spent[judge] + amount > model['cap_usd']:
        raise GateError(f'{judge} provider cap would be exceeded')
    if sum(spent.values()) + amount > TOTAL_CAP_USD:
        raise GateError('Total T2 cap would be exceeded')
    return amount

def provider_call(client: OpenAI, judge: str, item: dict[str, Any], messages: list[dict[str, str]], spent: dict[str, float], *, repair: bool) -> tuple[dict[str, Any], float, str, float]:
    reservation = reserve(judge, messages, spent)
    call_id = str(uuid.uuid4())
    settings = request_settings(judge, messages)
    event('call_reserved', call_id=call_id, blind_id=item['blind_id'], judge=judge, repair=repair, reserved_usd=reservation, known_spend_usd=spent.copy())
    event('call_started', call_id=call_id, blind_id=item['blind_id'], judge=judge, repair=repair, model=MODELS[judge]['model'], expected_provider=MODELS[judge]['provider'], settings={key: value for key, value in settings.items() if key != 'messages'}, messages=messages)
    started = time.perf_counter()
    maximum_retries = RETRY_POLICY['transport']['maximum_retries']
    for attempt in range(maximum_retries + 1):
        try:
            data = client.chat.completions.create(**settings).model_dump()
            latency = (time.perf_counter() - started) * 1000
            cost, basis = cost_of(judge, data)
            spent[judge] += cost
            event('response_received', call_id=call_id, blind_id=item['blind_id'], judge=judge, repair=repair, raw_response=data, latency_ms=latency, cost_usd=cost, cost_basis=basis, known_spend_usd=spent.copy())
            return (data, cost, call_id, latency)
        except BaseException as exc:
            if attempt >= maximum_retries or not transient(exc):
                event('call_failed', call_id=call_id, blind_id=item['blind_id'], judge=judge, repair=repair, attempt=attempt + 1, error_type=type(exc).__name__, status_code=getattr(exc, 'status_code', None), cost_usd=None)
                raise
            delay = retry_delay(exc, attempt)
            event('transport_retry', call_id=call_id, blind_id=item['blind_id'], judge=judge, repair=repair, attempt=attempt + 1, error_type=type(exc).__name__, status_code=getattr(exc, 'status_code', None), delay_seconds=delay, cost_usd=None)
            time.sleep(delay)
    raise AssertionError('unreachable')

def judge_item(client: OpenAI, judge: str, item: dict[str, Any], spent: dict[str, float]) -> dict[str, Any]:
    messages = item['messages']
    data, cost, call_id, latency = provider_call(client, judge, item, messages, spent, repair=False)
    repaired = False
    try:
        verdict, meta = validate_response(judge, item['blind_id'], data)
    except FormatError as exc:
        event('format_repair_started', blind_id=item['blind_id'], judge=judge, failed_call_id=call_id, validation_error=str(exc))
        repair_messages = [*messages, {'role': 'user', 'content': 'FORMAT_REPAIR_ONLY: Your prior response failed this schema check: ' + str(exc) + '. Re-evaluate the identical record and return only the required JSON object.'}]
        data, repair_cost, call_id, repair_latency = provider_call(client, judge, item, repair_messages, spent, repair=True)
        try:
            verdict, meta = validate_response(judge, item['blind_id'], data)
        except FormatError as repair_exc:
            raise GateError(f'Failed format repair for {judge}: {repair_exc}') from repair_exc
        cost += repair_cost
        latency += repair_latency
        repaired = True
    row = {'blind_id': item['blind_id'], 'judge': judge, 'verdict': verdict, 'model': meta['served_model'], 'provider': meta['served_provider'], 'prompt_tokens': meta['prompt_tokens'], 'completion_tokens': meta['completion_tokens'], 'reasoning_tokens': meta['reasoning_tokens'], 'cost_usd': cost, 'latency_ms': latency, 'format_repaired': repaired, 'final_call_id': call_id}
    append(JUDGMENTS, row)
    event('verdict_accepted', **row)
    return row

def clients(keys: dict[str, str]) -> dict[str, OpenAI]:
    return {'deepseek': OpenAI(api_key=keys['deepseek'], base_url='https://api.deepseek.com', max_retries=0, timeout=90), 'openrouter': OpenAI(api_key=keys['openrouter'], base_url='https://openrouter.ai/api/v1', max_retries=0, timeout=90)}

def current_spend(rows: list[dict[str, Any]]) -> dict[str, float]:
    return {judge: sum((float(row['cost_usd']) for row in rows if row['judge'] == judge)) for judge in MODELS}

def operational_status(rows: list[dict[str, Any]], phase: str) -> dict[str, Any]:
    spent = current_spend(rows)
    return {'phase': phase, 'valid_judgments': len(rows), 'completed_items': len({row['blind_id'] for row in rows if sum((x['blind_id'] == row['blind_id'] for x in rows)) == 3}), 'cost_by_judge_usd': spent, 'total_cost_usd': sum(spent.values()), 'format_repairs': sum((bool(row['format_repaired']) for row in rows)), 'updated_utc': utc()}

def smoke() -> None:
    if TRACE.exists() or JUDGMENTS.exists():
        raise GateError('T2 run folder is not empty; paid smoke cannot be repeated')
    items = load_items()
    keys = load_keys()
    OUT.mkdir(parents=True, exist_ok=True)
    save(OUT / 'run_manifest.json', {'started_utc': utc(), 'phase': 'smoke', 'contract_sha256': EXPECTED_CONTRACT_SHA, 'items_sha256': EXPECTED_ITEMS_SHA, 'runner_sha256': sha256_file(Path(__file__)), 'models': MODELS, 'total_cap_usd': TOTAL_CAP_USD}, exclusive=True)
    event('t2_started', phase='smoke', blind_id=items[0]['blind_id'])
    rows: list[dict[str, Any]] = []
    spent = current_spend(rows)
    pool = clients(keys)
    try:
        for judge in MODELS:
            client = pool['deepseek'] if judge == 'deepseek' else pool['openrouter']
            rows.append(judge_item(client, judge, items[0], spent))
        event('smoke_complete', blind_id=items[0]['blind_id'], valid_judgments=3, known_spend_usd=spent.copy())
        save(STATUS, operational_status(rows, 'smoke_passed'))
        print(json.dumps(operational_status(rows, 'smoke_passed'), indent=2))
    except BaseException as exc:
        event('t2_stopped', phase='smoke', error_type=type(exc).__name__, known_spend_usd=spent.copy())
        save(STATUS, {**operational_status(rows, 'smoke_failed'), 'error_type': type(exc).__name__})
        raise
    finally:
        for client in pool.values():
            client.close()

def continue_run() -> None:
    items = load_items()
    keys = load_keys()
    rows = load_judgments()
    if len(rows) != 3 or len({row['judge'] for row in rows}) != 3 or rows[0]['blind_id'] != items[0]['blind_id']:
        raise GateError('Valid three-judge smoke boundary is missing')
    trace = [json.loads(line) for line in TRACE.read_text(encoding='utf-8').splitlines() if line.strip()]
    if not trace or trace[-1].get('event') != 'smoke_complete':
        raise GateError('Smoke trace did not finish at the approved gate')
    spent = current_spend(rows)
    pool = clients(keys)
    event('full_run_started', remaining_items=95, prior_valid_judgments=3, known_spend_usd=spent.copy())
    try:
        for index, item in enumerate(items[1:], 2):
            for judge in MODELS:
                client = pool['deepseek'] if judge == 'deepseek' else pool['openrouter']
                rows.append(judge_item(client, judge, item, spent))
            event('item_complete', blind_id=item['blind_id'], item_index=index, valid_judgments=len(rows), known_spend_usd=spent.copy())
            print(f'T2 item {index}/96 complete; cost ${sum(spent.values()):.6f}', flush=True)
        if len(rows) != 288 or len({(row['blind_id'], row['judge']) for row in rows}) != 288:
            raise GateError('Final judgment boundary is incomplete or duplicated')
        sealed = sorted(rows, key=lambda row: (row['blind_id'], row['judge']))
        save(OUT / 'judgments.sealed.json', sealed, exclusive=True)
        aggregates = []
        for item in items:
            verdicts = [row['verdict'] for row in rows if row['blind_id'] == item['blind_id']]
            aggregates.append({'blind_id': item['blind_id'], **{field: aggregate_category((v[field] for v in verdicts)) for field in ('evidence_support', 'correctness', 'request_suitability', 'evidence_handling')}})
        save(OUT / 'panel_aggregate.sealed.json', aggregates, exclusive=True)
        event('full_run_complete', judgments_sha256=sha256_file(OUT / 'judgments.sealed.json'), aggregate_sha256=sha256_file(OUT / 'panel_aggregate.sealed.json'), known_spend_usd=spent.copy())
        save(STATUS, operational_status(rows, 'panel_sealed_waiting_for_human_ratings'))
        print(json.dumps(operational_status(rows, 'panel_sealed_waiting_for_human_ratings'), indent=2))
    except BaseException as exc:
        event('t2_stopped', phase='full', error_type=type(exc).__name__, valid_judgments=len(rows), known_spend_usd=spent.copy())
        save(STATUS, {**operational_status(rows, 'full_run_failed'), 'error_type': type(exc).__name__})
        raise
    finally:
        for client in pool.values():
            client.close()
if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--smoke', action='store_true')
    group.add_argument('--continue-run', action='store_true')
    args = parser.parse_args()
    smoke() if args.smoke else continue_run()
