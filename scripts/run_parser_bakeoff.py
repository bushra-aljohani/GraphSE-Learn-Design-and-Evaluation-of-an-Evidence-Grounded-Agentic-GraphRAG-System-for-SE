"""
STEP 0 - Parser bake-off. Runs PyMuPDF (always, $0) and, if their API keys
are set in .env, LlamaParse and LandingAI ADE, over the ~18 hard cases in
data/parser_bakeoff_pages.json (built by scripts/select_bakeoff_pages.py).

For each (parser, case) pair, saves the parser's ParseResult verbatim to
    data/bakeoff/<parser>/<case_id>.json
and writes/refreshes data/parser_bakeoff.md with:
  - an auto-filled section (runtime, reported cost, text length, table/box
    counts pulled straight from each ParseResult - no judgment involved)
  - a manual scoring table (1-5 per the rubric in the Phase 2 plan:
    heading-boundary accuracy, text completeness, contamination from
    neighbors, reading order, table fidelity, figure/UML/code fidelity,
    provenance) left BLANK for a human (or a follow-up LLM-judge pass) to
    fill in by reading the saved JSON outputs side by side - scoring parser
    quality is a judgment call this script deliberately does not automate.

Every arm whose key is present in .env runs. Idempotent - safe to re-run
per parser (e.g. after adding a key that was missing before).

Every parser call (including PyMuPDF's $0 ones) is logged to
data/cost_ledger.csv via eval/cost_ledger.py, category "Parser Bake-off".

Usage:
    python scripts/run_parser_bakeoff.py
"""
import json
import os
import sys
from pathlib import Path
from dotenv import load_dotenv
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
load_dotenv(REPO_ROOT / '.env')
from ingestion.parsers import REGISTRY
from eval.cost_ledger import log_run, log_reported_cost
CASES_JSON = REPO_ROOT / 'data' / 'parser_bakeoff_pages.json'
PDF_PATH = REPO_ROOT / 'data' / 'swebok-v4.pdf'
BAKEOFF_DIR = REPO_ROOT / 'data' / 'bakeoff'
OUT_MD = REPO_ROOT / 'data' / 'parser_bakeoff.md'
RUBRIC = ['heading_boundary_accuracy', 'text_completeness', 'contamination_from_neighbors', 'reading_order', 'table_fidelity', 'figure_uml_code_fidelity', 'provenance_page_box_correctness']
AVAILABLE = {'pymupdf': True, 'llamaparse': bool(os.environ.get('LLAMA_CLOUD_API_KEY', '').strip()), 'landingai': bool(os.environ.get('LANDINGAI_API_KEY2', '').strip() or os.environ.get('LANDINGAI_API_KEY', '').strip())}

def run_one(parser_name: str, case: dict) -> dict | None:
    out_dir = BAKEOFF_DIR / parser_name
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{case['case_id']}.json"
    mod = REGISTRY[parser_name]
    try:
        result = mod.parse_pages(PDF_PATH, case['pages'])
    except Exception as e:
        print(f"  [{parser_name}] {case['case_id']} FAILED: {e}")
        return None
    out_path.write_text(json.dumps(result, indent=2, default=str), encoding='utf-8')
    log_run(category='Parser Bake-off', provider=parser_name, model=result['parser_model'], step='bakeoff_parse', ref_id=case['case_id'], input_tokens=0, output_tokens=0, notes=f"pages={case['pages']}; runtime_s={result['runtime_seconds']:.2f}; reported_cost={result['reported_cost']}")
    if result['reported_cost'] is not None:
        log_reported_cost(category='Parser Bake-off', provider=parser_name, model=result['parser_model'], step='bakeoff_parse_reported_cost', ref_id=case['case_id'], cost_usd=result['reported_cost'], notes='parser-reported/estimated $ per page, not token-based')
    return result

def summarize(result: dict) -> dict:
    pages = result['pages']
    n_tables = sum((1 for p in pages for b in p['blocks'] if b['type'] == 'table'))
    n_figures = sum((1 for p in pages for b in p['blocks'] if b['type'] == 'figure'))
    text_len = sum((len(p['text']) for p in pages))
    return {'runtime_seconds': round(result['runtime_seconds'], 2), 'reported_cost': result['reported_cost'], 'text_chars': text_len, 'table_blocks': n_tables, 'figure_blocks': n_figures}

def main():
    cases = json.loads(CASES_JSON.read_text(encoding='utf-8'))['cases']
    print('Parser availability (needs API key in .env):')
    for name, ok in AVAILABLE.items():
        print(f"  {name}: {('RUN' if ok else 'SKIPPED (no key set)')}")
    print()
    summaries = {name: {} for name in REGISTRY}
    for case in cases:
        print(f"{case['case_id']} ({case['ka_id']}, pages {case['pages']}) - {', '.join(case['reasons'])}")
        for parser_name in REGISTRY:
            if not AVAILABLE[parser_name]:
                continue
            result = run_one(parser_name, case)
            if result:
                summaries[parser_name][case['case_id']] = summarize(result)
    write_report(cases, summaries)
    print(f'\nWrote {OUT_MD}')

def write_report(cases, summaries):
    lines = ['# SWEBOK v4 Parser Bake-off (Step 0)', '', f'Compares PyMuPDF (existing, $0) vs LlamaParse vs LandingAI ADE on {len(cases)} hard cases from the pilot KAs (KA03 Design, KA04 Construction, KA05 Testing) - see data/parser_bakeoff_pages.json for why each case was picked.', '', 'This is a defensibility note, not a research question: pick ONE parser and move on. Set PARSER_CHOICE in .env once decided.', '', '## Auto-filled (no judgment - straight from each ParseResult)', '']
    for parser_name in REGISTRY:
        avail = AVAILABLE[parser_name]
        lines.append(f"### {parser_name} {('' if avail else '(SKIPPED - no API key set)')}")
        if not avail:
            lines.append('')
            continue
        lines.append('')
        lines.append('| Case | Runtime (s) | Reported cost | Text chars | Table blocks | Figure blocks |')
        lines.append('|---|---|---|---|---|---|')
        for case in cases:
            s = summaries[parser_name].get(case['case_id'])
            if s is None:
                lines.append(f"| {case['case_id']} | FAILED | - | - | - | - |")
                continue
            cost = 'n/a' if s['reported_cost'] is None else f"${s['reported_cost']:.4f}"
            lines.append(f"| {case['case_id']} | {s['runtime_seconds']} | {cost} | {s['text_chars']} | {s['table_blocks']} | {s['figure_blocks']} |")
        lines.append('')
    lines += ['## Manual scoring (fill in after reading data/bakeoff/<parser>/<case>.json side by side)', '', "Score 1 (bad) - 5 (excellent) per the rubric below, per parser, averaged across cases (or per-case if you want that granularity - add rows as needed). Leave a parser's block blank if it was skipped above.", '', '| Rubric dimension | pymupdf | llamaparse | landingai |', '|---|---|---|---|']
    rubric_labels = {'heading_boundary_accuracy': 'Heading-boundary accuracy', 'text_completeness': 'Text completeness', 'contamination_from_neighbors': 'Contamination from neighbors', 'reading_order': 'Reading order', 'table_fidelity': 'Table fidelity', 'figure_uml_code_fidelity': 'Figure/UML/code fidelity', 'provenance_page_box_correctness': 'Provenance (page/box points to real source)'}
    for key in RUBRIC:
        lines.append(f'| {rubric_labels[key]} | | | |')
    lines += ['', '## Decision', '', '_Chosen parser: **TBD**. Set `PARSER_CHOICE=<pymupdf|llamaparse|landingai>` in `.env`, then update this line and re-run `python scripts/run_parser_bakeoff.py` is not required after deciding - proceed to `ingestion/parse_pilot.py` (Step 1)._', '']
    OUT_MD.write_text('\n'.join(lines), encoding='utf-8')
if __name__ == '__main__':
    main()
