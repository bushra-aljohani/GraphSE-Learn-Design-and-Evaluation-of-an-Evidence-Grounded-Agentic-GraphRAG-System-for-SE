"""Injected providers and append-only, crash-visible research receipts."""
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
import json
import math
import os
import time
import uuid
from .core import VERSION, canonical, digest

class Journal:

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, event, **fields):
        row = dict(schema_version=VERSION, event=event, utc=datetime.now(timezone.utc).isoformat(), **fields)
        with self.path.open('a', encoding='utf-8') as f:
            f.write(canonical(row) + '\n')
            f.flush()
            os.fsync(f.fileno())
        return row

    def records(self):
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding='utf-8').splitlines()]

    def incomplete_calls(self):
        records = self.records()
        ended = {r['call_id'] for r in records if r['event'] in ('call_finished', 'call_failed')}
        return [r for r in records if r['event'] == 'call_started' and r['call_id'] not in ended]

@dataclass(frozen=True)
class Model:
    provider: str
    family: str
    model_id: str
    input_per_million: float | None
    output_per_million: float | None
    approved: bool = False
    base_url: str | None = None
    serving_provider: str | None = None

    def price(self, input_tokens, output_tokens):
        if None in (input_tokens, output_tokens, self.input_per_million, self.output_per_million):
            return None
        return (input_tokens * self.input_per_million + output_tokens * self.output_per_million) / 1000000
MODELS = {'generator': Model('OpenAI', 'OpenAI', 'gpt-4o-2024-08-06', 2.5, 10.0), 'deepseek': Model('DeepSeek', 'DeepSeek', 'deepseek-flash', 0.3, 1.2, approved=True, base_url='https://api.deepseek.com'), 'qwen': Model('OpenRouter', 'Qwen', 'qwen/qwen3-235b-a22b-2507', 0.0875, 0.35, base_url='https://openrouter.ai/api/v1', serving_provider='GMICloud'), 'kimi': Model('OpenRouter', 'Kimi', 'moonshotai/kimi-k2-0905', 0.6, 2.5, base_url='https://openrouter.ai/api/v1', serving_provider='Novita'), 'llama': Model('OpenRouter', 'Llama', 'meta-llama/llama-3.3-70b-instruct', 0.1, 0.32, base_url='https://openrouter.ai/api/v1')}
PROPOSED_FLASH = Model('DeepSeek', 'DeepSeek', 'deepseek-flash', 0.3, 1.2, base_url='https://api.deepseek.com')
CAPS = {'OpenAI': 0.8, 'DeepSeek': 0.5, 'OpenRouter': 0.6}
NETWORK_BACKOFF_SECONDS = (5, 20, 60)
HTTP_BACKOFF_SECONDS = (10, 30, 90)

def retry_after_seconds(response):
    """Read a Retry-After delta or HTTP date; preserve unknown values as null."""
    raw = response.headers.get('retry-after') if response is not None else None
    if raw is None:
        return (None, None)
    try:
        return (raw, max(0, math.ceil(float(raw))))
    except (TypeError, ValueError):
        try:
            when = parsedate_to_datetime(raw)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            return (raw, max(0, math.ceil((when - datetime.now(timezone.utc)).total_seconds())))
        except (TypeError, ValueError, OverflowError):
            return (raw, None)

def retry_classification(exc):
    """Only no-response transport failures and verdict-free 429/5xx are retried."""
    from openai import APIConnectionError, APITimeoutError, APIStatusError
    if isinstance(exc, APIStatusError):
        status = exc.status_code
        if status == 429 or 500 <= status <= 599:
            raw, seconds = retry_after_seconds(exc.response)
            return dict(kind='http_status', status_code=status, retry_after_raw=raw, retry_after_seconds=seconds)
        return None
    if getattr(exc, 'response', None) is None and isinstance(exc, (APIConnectionError, APITimeoutError, ConnectionError, TimeoutError)):
        return dict(kind='network_no_response', status_code=None, retry_after_raw=None, retry_after_seconds=None)
    return None

class Budget:
    """Conservative reservation; unknown usage retains its entire reservation.

    Single-process only. Rebuild from the same durable journal on restart.
    Bounds must include every charged token (including any reasoning tokens).
    Verified tariffs/provider-side output limits remain a live preflight check.
    """

    def __init__(self, journal, caps=None):
        self.journal = journal
        self.caps = caps or CAPS
        if sum(self.caps.values()) >= 2 or any((v <= 0 for v in self.caps.values())):
            raise ValueError('Provider caps must be positive and total less than $2')

    def reserve(self, model, input_bound, output_bound, call_id):
        amount = model.price(input_bound, output_bound)
        if amount is None:
            raise ValueError('Unknown tariff: cannot authorize a paid call')
        rows = self.journal.records()
        reserved = sum((r['reserved_usd'] for r in rows if r['event'] == 'budget_reserved' and r['provider'] == model.provider))
        if reserved + amount > self.caps[model.provider] + 1e-12:
            raise ValueError('Provider hard cap would be exceeded')
        self.journal.append('budget_reserved', call_id=call_id, provider=model.provider, reserved_usd=amount)

class TracedClient:

    def __init__(self, model, provider, journal, *, mock=True, budget=None, paid_stage_a=False, paid_stage_b=False, paid_stage_c=False, input_bound=None):
        self.model, self.provider, self.journal = (model, provider, journal)
        self.mock, self.budget = (mock, budget)
        if not mock:
            stage_a_ok = paid_stage_a and (not paid_stage_b) and (not paid_stage_c) and (model == MODELS['generator']) and (budget is not None) and (input_bound is not None) and (budget.caps == {'OpenAI': 0.5})
            stage_b_ok = paid_stage_b and (not paid_stage_a) and (not paid_stage_c) and (model in (MODELS['deepseek'], MODELS['kimi'], MODELS['llama'])) and (budget is not None) and (input_bound is not None) and (budget.caps == {'OpenAI': 0.01, 'DeepSeek': 0.16, 'OpenRouter': 0.18})
            stage_c_ok = paid_stage_c and (not paid_stage_a) and (not paid_stage_b) and (model in (MODELS['deepseek'], MODELS['kimi'], MODELS['llama'])) and (budget is not None) and (input_bound is not None) and (budget.caps == {'OpenAI': 0.02, 'DeepSeek': 0.28, 'OpenRouter': 0.4})
            if not (stage_a_ok or stage_b_ok or stage_c_ok):
                raise PermissionError('Paid client lacks a matching approved stage and exact caps')
        self.paid_stage_b = paid_stage_b or paid_stage_c
        self.input_bound = input_bound

    def call(self, messages, *, purpose, parent_id, prompt_version, max_tokens=2048, retry_previous_call_id=None, retry_previous_kind=None, retry_previous_status_code=None, retry_previous_retry_after=None):
        if not self.mock and (purpose != 'query_generation' or max_tokens != 192):
            if not (self.paid_stage_b and purpose == 'relevance_judgment' and (max_tokens == 2048)):
                raise PermissionError('Paid calls must match the approved stage purpose and bound')
        settings = dict(temperature=0, max_tokens=max_tokens, response_format={'type': 'json_object'})
        if self.model.family == 'DeepSeek':
            settings['extra_body'] = {'thinking': {'type': 'disabled'}}
        if self.model.provider == 'OpenRouter':
            routing = {'allow_fallbacks': False, 'max_price': {'prompt': self.model.input_per_million, 'completion': self.model.output_per_million}}
            if self.model.serving_provider:
                routing['only'] = [self.model.serving_provider]
            settings['extra_body'] = {'provider': routing}
        prior_call_id = retry_previous_call_id
        first_retry_number = 1 if prior_call_id else 0
        previous = dict(kind=retry_previous_kind or 'network_no_response', status_code=retry_previous_status_code, retry_after_seconds=retry_previous_retry_after) if prior_call_id else None
        for retry_number in range(first_retry_number, 4):
            if retry_number:
                if previous['kind'] == 'http_status':
                    delay = previous['retry_after_seconds'] if previous['retry_after_seconds'] is not None else HTTP_BACKOFF_SECONDS[retry_number - 1]
                    event = 'http_retry'
                else:
                    delay = NETWORK_BACKOFF_SECONDS[retry_number - 1]
                    event = 'network_retry'
                self.journal.append(event, parent_id=parent_id, model_id=self.model.model_id, previous_call_id=prior_call_id, retry_number=retry_number, delay_seconds=delay, status_code=previous['status_code'], delay_source='retry_after' if event == 'http_retry' and previous['retry_after_seconds'] is not None else 'fixed_backoff', reason=previous['kind'])
                time.sleep(delay)
            call_id = str(uuid.uuid4())
            if not self.mock:
                self.budget.reserve(self.model, self.input_bound(messages), max_tokens, call_id)
            self.journal.append('call_started', call_id=call_id, parent_id=parent_id, purpose=purpose, provider=self.model.provider, family=self.model.family, model_id=self.model.model_id, base_url=self.model.base_url, mock=self.mock, prompt_version=prompt_version, prompt_sha256=digest(messages), messages=messages, settings=settings, retry_number=retry_number, retry_of_call_id=prior_call_id)
            started = time.perf_counter()
            try:
                response = self.provider(model=self.model.model_id, messages=messages, **settings)
            except Exception as exc:
                classification = retry_classification(exc)
                self.journal.append('call_failed', call_id=call_id, parent_id=parent_id, provider=self.model.provider, model_id=self.model.model_id, error_type=type(exc).__name__, cost_usd=None, input_tokens=None, output_tokens=None, no_response=getattr(exc, 'response', None) is None, retryable=classification is not None, retry_kind=classification['kind'] if classification else None, status_code=classification['status_code'] if classification else getattr(exc, 'status_code', None), retry_after_raw=classification['retry_after_raw'] if classification else None, retry_after_seconds=classification['retry_after_seconds'] if classification else None, latency_ms=1000 * (time.perf_counter() - started))
                if classification is None or retry_number == 3:
                    raise
                prior_call_id = call_id
                previous = classification
                continue
            break
        usage = response.get('usage') or {}
        cost = response.get('cost_usd')
        basis = response.get('cost_basis') or ('provider_reported' if cost is not None else 'unknown')
        if cost is None and (not self.mock):
            cost = self.model.price(usage.get('prompt_tokens'), usage.get('completion_tokens'))
            basis = 'tariff_estimate' if cost is not None else 'unknown'
        details = usage.get('completion_tokens_details') or {}
        counts = [v for v in (usage.get('reasoning_tokens'), details.get('reasoning_tokens'), response.get('reasoning_tokens')) if v is not None]
        reasoning_tokens = max(counts) if counts else None
        served_by = response.get('provider') if self.model.provider == 'OpenRouter' else None
        self.journal.append('call_finished', call_id=call_id, parent_id=parent_id, provider=self.model.provider, model_id=self.model.model_id, raw_output=response['content'], resolved_model=response.get('model'), input_tokens=usage.get('prompt_tokens'), output_tokens=usage.get('completion_tokens'), cost_usd=cost, cost_basis=basis, latency_ms=1000 * (time.perf_counter() - started), response_id=response.get('id'), served_by_provider=served_by, reasoning_tokens=reasoning_tokens, reasoning_content_present=bool(response.get('reasoning_content')))
        if self.paid_stage_b and (cost is None or usage.get('prompt_tokens') is None or usage.get('completion_tokens') is None):
            self.journal.append('cost_record_incomplete', call_id=call_id, parent_id=parent_id, model_id=self.model.model_id)
            raise RuntimeError('Stage B judge cost or token record incomplete; stop run')
        if self.paid_stage_b and response.get('model') != self.model.model_id:
            self.journal.append('model_mismatch', call_id=call_id, parent_id=parent_id, expected=self.model.model_id, actual=response.get('model'))
            raise RuntimeError('Judge response model differs from frozen model; stop run')
        if self.model.provider == 'OpenRouter' and (not served_by):
            self.journal.append('provider_unverified', call_id=call_id, parent_id=parent_id, response_id=response.get('id'))
            raise ValueError('OpenRouter completion omitted provider; stop run')
        if self.model.family == 'DeepSeek' and (reasoning_tokens is not None and reasoning_tokens != 0 or response.get('reasoning_content')):
            self.journal.append('reasoning_mode_violation', call_id=call_id, parent_id=parent_id, reasoning_tokens=reasoning_tokens)
            raise RuntimeError('DeepSeek returned reasoning despite disabled thinking; stop run')
        if self.model.family == 'DeepSeek':
            completion_tokens = usage.get('completion_tokens')
            if settings.get('extra_body', {}).get('thinking') != {'type': 'disabled'} or (reasoning_tokens is None and (completion_tokens is None or completion_tokens > 1000)):
                self.journal.append('reasoning_mode_violation', call_id=call_id, parent_id=parent_id, reasoning_tokens=reasoning_tokens, completion_tokens=completion_tokens, reason='missing_count_nonthinking_controls_failed')
                raise RuntimeError('DeepSeek missing reasoning count failed non-thinking gate')
            self.journal.append('deepseek_nonthinking_verified', call_id=call_id, parent_id=parent_id, reasoning_tokens=reasoning_tokens, completion_tokens=completion_tokens, basis='explicit_zero' if reasoning_tokens == 0 else 'disabled_no_content_at_most_1000_tokens')
        if self.model.family == 'Kimi' and response.get('reasoning_content'):
            self.journal.append('reasoning_mode_violation', call_id=call_id, parent_id=parent_id, model_id=self.model.model_id)
            raise RuntimeError('Kimi returned reasoning content; stop run')
        if self.model.serving_provider and served_by != self.model.serving_provider:
            self.journal.append('provider_mismatch', call_id=call_id, parent_id=parent_id, expected=self.model.serving_provider, actual=served_by)
            raise RuntimeError('OpenRouter served a different provider; stop run')
        return (response['content'], call_id)
