"""
STEP 1 - Parse the pilot KAs (KA03 Design, KA04 Construction, KA05 Testing)
ONCE with whichever parser PARSER_CHOICE (.env) names, and preserve the raw
output for reproducibility.

Layer-A (data/swebok_structure.json) stays authoritative for the hierarchy -
this step only produces clean text/figures/grounding for those already-known
page ranges. It never invents or overrides KA/Topic/Subtopic structure.

Writes:
    data/parsed/swebok_<parser>_raw.json   - full ParseResult (all pages)
    data/parsed/swebok_<parser>_raw.md     - human-readable concatenation
    data/parser_manifest.json              - reproducibility record (PDF
                                              checksum, parser+model, config,
                                              date, pages requested, reported
                                              cost, output checksum)

Usage:
    python ingestion/parse_pilot.py
"""
import hashlib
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
STRUCTURE_JSON = REPO_ROOT / 'data' / 'swebok_structure.json'
PDF_PATH = REPO_ROOT / 'data' / 'swebok-v4.pdf'
PARSED_DIR = REPO_ROOT / 'data' / 'parsed'
MANIFEST_JSON = REPO_ROOT / 'data' / 'parser_manifest.json'
PILOT_KAS = ['KA03', 'KA04', 'KA05']

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()

def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()

def pilot_pages() -> list[int]:
    data = json.loads(STRUCTURE_JSON.read_text(encoding='utf-8'))
    kas = {ka['id']: ka for ka in data['knowledge_areas']}
    lo = min((kas[k]['page_span'][0] for k in PILOT_KAS))
    hi = max((kas[k]['page_span'][1] for k in PILOT_KAS))
    return list(range(lo, hi + 1))

def main():
    parser_name = os.environ.get('PARSER_CHOICE', 'pymupdf').strip()
    if parser_name not in REGISTRY:
        raise SystemExit(f'PARSER_CHOICE={parser_name!r} in .env is not one of {list(REGISTRY)}')
    pages = pilot_pages()
    print(f"Parsing {len(pages)} pages (pages {pages[0]}-{pages[-1]}) for {PILOT_KAS} with '{parser_name}'...")
    mod = REGISTRY[parser_name]
    result = mod.parse_pages(PDF_PATH, pages)
    log_run(category='KG Construction', provider=parser_name, model=result['parser_model'], step='parse_pilot', ref_id='KA03+KA04+KA05', input_tokens=0, output_tokens=0, notes=f"pages={pages[0]}-{pages[-1]} ({len(pages)} pages); runtime_s={result['runtime_seconds']:.2f}")
    if result['reported_cost'] is not None:
        log_reported_cost(category='KG Construction', provider=parser_name, model=result['parser_model'], step='parse_pilot_reported_cost', ref_id='KA03+KA04+KA05', cost_usd=result['reported_cost'], notes='parser-reported/estimated $ for the full pilot parse, not token-based')
    PARSED_DIR.mkdir(parents=True, exist_ok=True)
    raw_json_path = PARSED_DIR / f'swebok_{parser_name}_raw.json'
    raw_md_path = PARSED_DIR / f'swebok_{parser_name}_raw.md'
    raw_json_text = json.dumps(result, indent=2, default=str)
    raw_json_path.write_text(raw_json_text, encoding='utf-8')
    md_parts = []
    for p in result['pages']:
        md_parts.append(f"\n\n<!-- page {p['page']} -->\n\n{p['text']}")
    raw_md_path.write_text(''.join(md_parts), encoding='utf-8')
    manifest = {'pdf_path': str(PDF_PATH.relative_to(REPO_ROOT)), 'pdf_sha256': sha256_file(PDF_PATH), 'parser': result['parser'], 'parser_model': result['parser_model'], 'generated_at': result['generated_at'], 'runtime_seconds': result['runtime_seconds'], 'reported_cost': result['reported_cost'], 'pages_requested': pages, 'pilot_kas': PILOT_KAS, 'output_json_sha256': sha256_text(raw_json_text), 'output_json_path': str(raw_json_path.relative_to(REPO_ROOT))}
    MANIFEST_JSON.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print(f'Wrote {raw_json_path}')
    print(f'Wrote {raw_md_path}')
    print(f'Wrote {MANIFEST_JSON}')
if __name__ == '__main__':
    main()
