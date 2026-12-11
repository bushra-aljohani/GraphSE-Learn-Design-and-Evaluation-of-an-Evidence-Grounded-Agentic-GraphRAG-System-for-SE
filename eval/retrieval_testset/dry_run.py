"""Read-only inventory and transparent estimates; no clients/network calls."""
from collections import Counter
from dataclasses import asdict, replace
from importlib.metadata import version
from pathlib import Path
import os
from .core import sample_plan, validate_plan
from .providers import MODELS, CAPS
from .sources import load_g2, load_oos, mcq_exclusions
PRICE_SOURCES = {'OpenAI': 'https://developers.openai.com/api/docs/models/gpt-4o', 'embedding': 'https://developers.openai.com/api/docs/models/text-embedding-3-small', 'DeepSeek': 'https://api-docs.deepseek.com/quick_start/pricing/', 'Qwen': 'https://openrouter.ai/qwen/qwen3-235b-a22b-2507/providers', 'Llama': 'https://openrouter.ai/meta-llama/llama-3.3-70b-instruct/pricing', 'OpenRouter_route': 'https://openrouter.ai/docs/guides/routing/provider-selection', 'OpenRouter_generation_metadata': 'https://openrouter.ai/docs/api/api-reference/generations/get-generation'}

def generator_model(root):
    from dotenv import dotenv_values
    configured = os.environ.get('EXTRACTOR_MODEL') or dotenv_values(Path(root) / '.env').get('EXTRACTOR_MODEL') or MODELS['generator'].model_id
    base = MODELS['generator']
    if configured == base.model_id:
        return base
    return replace(base, model_id=configured, input_per_million=None, output_per_million=None)

def cost_report(model):
    models = {**MODELS, 'generator': model}
    rows = []
    for key, m in models.items():
        if key == 'generator':
            n, inp, out = (50, 650, 100)
        else:
            n, inp, out = (50, 6000, 1000)
        rows.append(dict(role=key, **asdict(m), calls=n, assumed_input_per_call=inp, assumed_output_per_call=out, estimated_usd=m.price(n * inp, n * out)))
    embedding = dict(provider='OpenAI', model_id='text-embedding-3-small', calls=100, assumed_tokens_per_call=100, input_per_million=0.02, estimated_usd=0.0002)
    estimates = [r['estimated_usd'] for r in rows] + [embedding['estimated_usd']]
    stages = [dict(stage='A', objective='50 v1.1 queries; gold-name review CSV; no retrieval', estimated_usd=model.price(50 * 650, 50 * 100), cap_usd=0.5, provider_caps_usd={'OpenAI': 0.5}, requires_separate_approval=True), dict(stage='B', objective='17 development queries after complete 50-query collection; retrieval, panel, audit CSV', estimated_usd=sum((MODELS[k].price(17 * 6000, 17 * 1000) for k in ('deepseek', 'qwen', 'llama'))) + 6.8e-05, cap_usd=0.35, provider_caps_usd={'OpenAI': 0.01, 'DeepSeek': 0.16, 'OpenRouter': 0.18}, requires_separate_approval=True), dict(stage='C', objective='seal policy then one 33-query held-out retrieval and panel run', estimated_usd=sum((MODELS[k].price(33 * 6000, 33 * 1000) for k in ('deepseek', 'qwen', 'llama'))) + 0.000132, cap_usd=0.7, provider_caps_usd={'OpenAI': 0.02, 'DeepSeek': 0.28, 'OpenRouter': 0.4}, requires_separate_approval=True)]
    return dict(price_checked_date='2026-10-18', sources=PRICE_SOURCES, rows=rows, embedding=embedding, baseline_total_usd=sum(estimates) if None not in estimates else None, generator_three_attempts_before_resampling_usd=model.price(150 * 650, 150 * 100), generator_calls_note='50 minimum; 150 if every initial candidate uses all three attempts; resampling can exceed 162, constrained by finite source queues and provider caps.', judge_calls_note='Up to 150 = 50 per family; one batch per query; no automatic judge retries.', openrouter_metadata_lookups=0, openrouter_metadata_lookup_cost_usd=0, hard_caps_usd=CAPS, combined_hard_cap_usd=sum(CAPS.values()), proposed_stages=stages, proposed_stage_caps_total_usd=sum((s['cap_usd'] for s in stages)), openrouter_balance_reported_usd=6, openrouter_combined_judge_cap_usd=CAPS['OpenRouter'], estimates_are_not_quotes=True, paid_calls_enabled=False, notes=['DeepSeek substitution approved; non-thinking mode; peak uncached prices used.', 'Qwen is pinned to GMICloud with fallback disabled and a price ceiling; verify serving provider per call.', 'All tariffs, model availability, token accounting and provider output bounds need live preflight.', 'OpenRouter provider must be present in each completion response; no metadata lookups are used. Missing provider stops the run.', 'Unknown cost is null; paid mode remains disabled in this increment.', 'No implicit retries, embedding reindexing or corpus generation is included in this budget.'])

def inventory(root, seed=20261018):
    candidates, documents, snapshot = load_g2(root)
    excluded, exclusion_files = mcq_exclusions(root)
    oos, oos_report = load_oos(root, documents)
    pilot_names = [n for d in documents.values() for n in [d['name'], *d.get('aliases', [])]]
    frozen_path = Path(root) / 'eval/retrieval_testset/artifacts/v11_approved_50/source_plan.json'
    plan = validate_plan(json.loads(frozen_path.read_text(encoding='utf-8'))) if frozen_path.exists() else sample_plan(candidates + oos, seed, excluded, pilot_names)
    counts = Counter(((c.ka, len(c.concept_ids)) for c in candidates if not excluded.intersection(c.concept_ids)))
    return (dict(mode='offline_source_inventory_only', generated_queries=0, paid_calls=0, document_count=len(documents), exclusion_count=len(excluded), exclusion_inputs=exclusion_files, source_snapshot=snapshot, oos_extraction=oos_report, oos_selected_kas=plan['oos_kas'], available_oos_sentences=dict(Counter((c.ka for c in oos))), g2_candidate_counts=[dict(ka=k, targets=n, candidates=v) for (k, n), v in sorted(counts.items())], allocation_table=plan['allocation_table'], seed=seed, plan_sha256=plan['plan_sha256'], empty_slots=[s['query_id'] for s in plan['slots'] if not s['candidate_queue']], packages={p: version(p) for p in ('ranx', 'rank-bm25', 'numpy', 'pymupdf', 'pytest')}, costs=cost_report(generator_model(root)), open_checks=['No real query quality or T3 answerability has been established by an offline inventory.', 'G2 semantic sufficiency remains unassessed; lineage is known-item gold, not exhaustive relevance.', 'Read-only live Neo4j corpus/embedding snapshot parity, paid trace/budget adapter and accounting unverified.', 'No human labels yet; panel-human agreement awaits blinded audit.', '50 total queries include six OOS; 29 heldout queries measure in-scope ranking. KA04 T3 is a 0/4 structural shortfall.', 'Small bootstrap strata may have degenerate intervals; source/concept overlap must be reported.']), plan)
